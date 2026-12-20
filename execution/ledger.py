"""SQLite trade ledger, idempotency store, audit log, and persistent kill switch."""

import json
import sqlite3
import threading
from contextlib import contextmanager
from dataclasses import asdict, fields
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

from .models import Position

IST = timezone(timedelta(hours=5, minutes=30))
PENDING = ("INTENT", "UNKNOWN", "SUBMITTED", "PARTIAL")
OPEN_SQL = "status IN ('INTENT','UNKNOWN','SUBMITTED','PARTIAL')"


SCHEMA = """
CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    idempotency_key TEXT UNIQUE NOT NULL,
    mode TEXT NOT NULL,
    broker TEXT NOT NULL,
    symbol TEXT NOT NULL,
    side TEXT NOT NULL,
    quantity REAL NOT NULL,
    order_type TEXT NOT NULL,
    req_price REAL,
    sl_price REAL,
    tp_price REAL,
    strategy_id TEXT NOT NULL,
    status TEXT NOT NULL,
    broker_order_id TEXT,
    fill_price REAL,
    filled_qty REAL DEFAULT 0,
    fees REAL DEFAULT 0,
    message TEXT,
    raw_json TEXT,
    trade_date TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS positions (
    position_id TEXT PRIMARY KEY,
    mode TEXT NOT NULL,
    broker TEXT NOT NULL,
    symbol TEXT NOT NULL,
    side TEXT NOT NULL,
    quantity REAL NOT NULL,
    entry_price REAL NOT NULL,
    strategy_id TEXT NOT NULL,
    sl_price REAL,
    tp_price REAL,
    exit_time_ist TEXT NOT NULL,
    status TEXT NOT NULL,
    exit_price REAL,
    realized_pnl REAL DEFAULT 0,
    exit_reason TEXT,
    trade_date TEXT NOT NULL,
    opened_at TEXT NOT NULL,
    closed_at TEXT
);

CREATE TABLE IF NOT EXISTS state (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    level TEXT NOT NULL,
    kind TEXT NOT NULL,
    message TEXT NOT NULL,
    details_json TEXT,
    created_at TEXT NOT NULL
);
"""


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _today() -> str:
    return datetime.now(IST).date().isoformat()


class TradeLedger:
    def __init__(self, db_path: str | Path = "data/strata_ledger.sqlite3"):
        self.db_path = Path(db_path)
        self._local = threading.local()
        self._lock = threading.RLock()
        if str(db_path) != ":memory:":
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._mem_conn = (
            sqlite3.connect(":memory:", check_same_thread=False)
            if str(db_path) == ":memory:"
            else None
        )
        with self._connect() as c:
            c.execute("PRAGMA journal_mode=WAL")
            c.executescript(SCHEMA)
        with self.atomic() as c:
            for table, additions in {
                "orders": {
                    "request_json": "TEXT",
                    "exit_id": "TEXT",
                    "reason": "TEXT",
                    "account": "TEXT DEFAULT ''",
                    "gross": "REAL DEFAULT 0",
                    "updated_at": "TEXT",
                    "cancel_requested": "INTEGER DEFAULT 0",
                    "revision": "INTEGER DEFAULT 0",
                },
                "positions": {
                    "position_ticket": "INTEGER",
                    "contract_size": "REAL DEFAULT 1",
                    "account": "TEXT DEFAULT ''",
                },
            }.items():
                existing = {r[1] for r in c.execute(f"PRAGMA table_info({table})")}
                for name, kind in additions.items():
                    if name not in existing:
                        c.execute(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")
            c.execute("CREATE INDEX IF NOT EXISTS by_status ON orders(mode,broker,status)")
            # Fail closed on pre-migration live history. Old code invented fills
            # from acknowledgements. An operator must audit those ledgers.
            c.execute(
                """INSERT OR IGNORE INTO state SELECT 'legacy_live',
                      'Audit legacy live trades and start with a verified flat account and a new ledger', ?
                      WHERE EXISTS(SELECT 1 FROM orders WHERE mode='live' AND request_json IS NULL)
                      OR EXISTS(SELECT 1 FROM positions WHERE mode='live' AND account='')""",
                (_now(),),
            )

    @contextmanager
    def _connect(self):
        with self._lock:
            if getattr(self._local, "conn", None) is not None:
                yield self._local.conn
                return
            c = self._mem_conn or sqlite3.connect(self.db_path, timeout=15.0)
            c.row_factory = sqlite3.Row
            try:
                with c:
                    yield c
            finally:
                if c is not self._mem_conn:
                    c.close()

    @contextmanager
    def atomic(self):
        """Serialize risk decisions, claims and fill transitions across processes.
        Never keep a write lock open during a broker call.
        """
        with self._connect() as c:
            if getattr(self._local, "conn", None) is not None:
                yield c
                return
            c.execute("BEGIN IMMEDIATE")
            self._local.conn = c
            try:
                yield c
            finally:
                del self._local.conn

    def close(self):
        if self._mem_conn is not None:
            self._mem_conn.close()
            self._mem_conn = None

    def one(self, sql, values=()):
        with self._connect() as c:
            return c.execute(sql, values).fetchone()

    def has_idempotency_key(self, key):
        return self.one("SELECT 1 FROM orders WHERE idempotency_key=?", (key,)) is not None

    def order(self, key):
        return self.one("SELECT * FROM orders WHERE idempotency_key=?", (key,))

    def pending(self, broker, mode):
        with self._connect() as c:
            return c.execute(
                f"SELECT * FROM orders WHERE broker=? AND mode=? AND {OPEN_SQL} ORDER BY id",
                (broker, mode),
            ).fetchall()

    def reserve(self, req, mode, day, account, exit_id=None, reason=None):
        with self._connect() as c:
            c.execute(
                """INSERT INTO orders (idempotency_key,mode,broker,symbol,side,quantity,order_type,
                      req_price,sl_price,tp_price,strategy_id,status,trade_date,created_at,
                      request_json,exit_id,reason,account,updated_at)
                      VALUES(?,?,?,?,?,?,?,?,?,?,?,'INTENT',?,?,?,?,?,?,?)""",
                (
                    req.idempotency_key,
                    mode,
                    req.broker,
                    req.symbol,
                    req.side,
                    req.quantity,
                    req.order_type,
                    req.price or req.reference_price,
                    req.sl_price,
                    req.tp_price,
                    req.strategy_id,
                    day,
                    _now(),
                    json.dumps(asdict(req), allow_nan=False),
                    exit_id,
                    reason,
                    account,
                    _now(),
                ),
            )
            return self.order(req.idempotency_key)

    def _position(self, row):
        return Position(**{f.name: row[f.name] for f in fields(Position)})

    def position(self, pid):
        row = self.one("SELECT * FROM positions WHERE position_id=?", (pid,))
        return self._position(row) if row else None

    def list_open_positions(self, broker=None, mode=None):
        with self._connect() as c:
            rows = c.execute(
                """SELECT * FROM positions WHERE status='OPEN' AND (? IS NULL OR broker=?)
                AND (? IS NULL OR mode=?) ORDER BY opened_at""",
                (broker, broker, mode, mode),
            ).fetchall()
            return [self._position(r) for r in rows]

    def daily_order_count(self, broker, trade_date=None, mode=None):
        return self.one(
            """SELECT COUNT(*) FROM orders WHERE broker=? AND trade_date=?
              AND status!='REJECTED' AND (? IS NULL OR mode=?)""",
            (broker, trade_date or _today(), mode, mode),
        )[0]

    def daily_realized_pnl(self, broker, trade_date=None, mode=None):
        return round(
            self.one(
                """SELECT COALESCE(SUM(realized_pnl),0) FROM positions WHERE broker=?
              AND trade_date=? AND (? IS NULL OR mode=?)""",
                (broker, trade_date or _today(), mode, mode),
            )[0],
            2,
        )

    def state(self, key):
        row = self.one("SELECT value FROM state WHERE key=?", (key,))
        return row[0] if row else None

    def trigger_kill_switch(self, reason: str, mode=None) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO state (key, value, updated_at) VALUES (?, ?, ?)",
                (
                    "kill_switch" if mode is None else "kill_" + str(mode),
                    reason or "Emergency stop",
                    _now(),
                ),
            )
        self.log_event("CRITICAL", "kill_switch", reason)

    def reset_kill_switch(self):
        # Hold the same write lock across the exposure checks and the reset.
        with self.atomic() as c:
            if (
                c.execute("SELECT 1 FROM positions WHERE status='OPEN'").fetchone()
                or c.execute(f"SELECT 1 FROM orders WHERE {OPEN_SQL}").fetchone()
            ):
                raise ValueError("Resolve all open positions and pending orders before reset.")
            c.execute("DELETE FROM state WHERE key IN ('kill_switch','kill_live','kill_dry_run')")
        self.log_event("INFO", "kill_switch_reset", "Kill switch cleared manually.")

    def kill_switch_reason(self, mode=None):
        return self.state("kill_switch") or (
            self.state("kill_" + str(mode))
            if mode
            else (self.state("kill_live") or self.state("kill_dry_run"))
        )

    def log_event(self, level: str, kind: str, message: str, details: dict | None = None) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO events (level, kind, message, details_json, created_at) VALUES (?, ?, ?, ?, ?)",
                (level, kind, message, json.dumps(details or {}, default=str), _now()),
            )

    def recent_orders(self, limit: int = 20) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, mode, broker, symbol, side, quantity, order_type, status, broker_order_id, fill_price, filled_qty, fees, strategy_id, trade_date, message FROM orders ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    def summary(self, trade_date: str | None = None) -> dict:
        day = trade_date or _today()
        with self._connect() as conn:
            total_orders = conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
            rejected = conn.execute(
                "SELECT COUNT(*) FROM orders WHERE status='REJECTED'"
            ).fetchone()[0]
            open_pos = conn.execute(
                "SELECT COUNT(*) FROM positions WHERE status='OPEN'"
            ).fetchone()[0]
            closed_pos = conn.execute(
                "SELECT COUNT(*) FROM positions WHERE status='CLOSED'"
            ).fetchone()[0]
            by_broker = {}
            for row in conn.execute(
                """
                SELECT broker, mode,
                       COUNT(*) AS closed,
                       COALESCE(SUM(realized_pnl), 0) AS pnl
                FROM positions
                WHERE status='CLOSED'
                GROUP BY broker, mode
                """
            ).fetchall():
                by_broker.setdefault(row["broker"], {})[row["mode"]] = {
                    "closed": int(row["closed"]),
                    "realized_pnl": round(float(row["pnl"]), 2),
                }
        return {
            "db_path": str(self.db_path),
            "trade_date": day,
            "kill_switch": self.kill_switch_reason(),
            "legacy_warning": self.state("legacy_live"),
            "pending_orders": self.one(f"SELECT COUNT(*) FROM orders WHERE {OPEN_SQL}")[0],
            "total_orders": int(total_orders),
            "rejected_orders": int(rejected),
            "open_positions": int(open_pos),
            "closed_positions": int(closed_pos),
            "by_broker": by_broker,
        }
