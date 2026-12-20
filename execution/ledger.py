"""SQLite trade ledger, idempotency store, audit log, and persistent kill switch."""

import json
import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from .models import OrderRequest, OrderResult, Position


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
    return datetime.now(UTC).date().isoformat()


class TradeLedger:
    def __init__(self, db_path: str | Path = "data/strata_ledger.sqlite3"):
        self.db_path = Path(db_path)
        if str(db_path) != ":memory:":
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._mem_conn = sqlite3.connect(":memory:") if str(db_path) == ":memory:" else None
        if self._mem_conn is not None:
            self._mem_conn.row_factory = sqlite3.Row
            self._mem_conn.executescript(SCHEMA)
        else:
            with self._connect() as conn:
                conn.execute("PRAGMA journal_mode=WAL;")
                conn.executescript(SCHEMA)

    @contextmanager
    def _connect(self):
        if self._mem_conn is not None:
            yield self._mem_conn
            self._mem_conn.commit()
            return
        conn = sqlite3.connect(self.db_path, timeout=15.0)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def close(self):
        if self._mem_conn is not None:
            self._mem_conn.close()
            self._mem_conn = None

    def has_idempotency_key(self, key: str) -> bool:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM orders WHERE idempotency_key = ?", (key,)
            ).fetchone()
            return row is not None

    def record_order(
        self,
        req: OrderRequest,
        res: OrderResult,
        mode: str,
        trade_date: str | None = None,
    ) -> int:
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO orders (
                    idempotency_key, mode, broker, symbol, side, quantity,
                    order_type, req_price, sl_price, tp_price, strategy_id,
                    status, broker_order_id, fill_price, filled_qty, fees,
                    message, raw_json, trade_date, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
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
                    res.status,
                    res.order_id,
                    res.fill_price,
                    res.filled_qty,
                    res.fees,
                    res.message,
                    json.dumps(res.raw, default=str),
                    trade_date or _today(),
                    _now(),
                ),
            )
            return int(cur.lastrowid)

    def open_position(
        self,
        position_id: str,
        mode: str,
        req: OrderRequest,
        entry_price: float,
        quantity: float,
        trade_date: str | None = None,
    ) -> Position:
        opened = _now()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO positions (
                    position_id, mode, broker, symbol, side, quantity,
                    entry_price, strategy_id, sl_price, tp_price,
                    exit_time_ist, status, trade_date, opened_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'OPEN', ?, ?)
                """,
                (
                    position_id,
                    mode,
                    req.broker,
                    req.symbol,
                    req.side,
                    quantity,
                    entry_price,
                    req.strategy_id,
                    req.sl_price,
                    req.tp_price,
                    req.exit_time_ist,
                    trade_date or _today(),
                    opened,
                ),
            )
        return Position(
            position_id=position_id,
            broker=req.broker,
            symbol=req.symbol,
            side=req.side,
            quantity=quantity,
            entry_price=entry_price,
            strategy_id=req.strategy_id,
            opened_at=opened,
            sl_price=req.sl_price,
            tp_price=req.tp_price,
            exit_time_ist=req.exit_time_ist,
        )

    def close_position(
        self,
        position_id: str,
        exit_price: float,
        realized_pnl: float,
        reason: str,
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE positions
                SET status='CLOSED', exit_price=?, realized_pnl=?, exit_reason=?, closed_at=?
                WHERE position_id=? AND status='OPEN'
                """,
                (exit_price, round(realized_pnl, 2), reason, _now(), position_id),
            )

    def list_open_positions(self, broker: str | None = None) -> list[Position]:
        with self._connect() as conn:
            if broker:
                rows = conn.execute(
                    "SELECT * FROM positions WHERE status='OPEN' AND broker=? ORDER BY opened_at",
                    (broker,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM positions WHERE status='OPEN' ORDER BY opened_at"
                ).fetchall()
        return [
            Position(
                position_id=r["position_id"],
                broker=r["broker"],
                symbol=r["symbol"],
                side=r["side"],
                quantity=r["quantity"],
                entry_price=r["entry_price"],
                strategy_id=r["strategy_id"],
                opened_at=r["opened_at"],
                sl_price=r["sl_price"],
                tp_price=r["tp_price"],
                exit_time_ist=r["exit_time_ist"],
                status=r["status"],
            )
            for r in rows
        ]

    def daily_order_count(self, broker: str, trade_date: str | None = None) -> int:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS n FROM orders WHERE broker=? AND trade_date=? AND status!='REJECTED'",
                (broker, trade_date or _today()),
            ).fetchone()
            return int(row["n"])

    def daily_realized_pnl(self, broker: str, trade_date: str | None = None) -> float:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COALESCE(SUM(realized_pnl), 0) AS pnl FROM positions WHERE broker=? AND trade_date=? AND status='CLOSED'",
                (broker, trade_date or _today()),
            ).fetchone()
            return round(float(row["pnl"]), 2)

    def trigger_kill_switch(self, reason: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO state (key, value, updated_at) VALUES ('kill_switch', ?, ?)",
                (reason, _now()),
            )
        self.log_event("CRITICAL", "kill_switch", reason)

    def reset_kill_switch(self) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM state WHERE key='kill_switch'")
        self.log_event("INFO", "kill_switch_reset", "Kill switch cleared manually.")

    def kill_switch_reason(self) -> str | None:
        with self._connect() as conn:
            row = conn.execute("SELECT value FROM state WHERE key='kill_switch'").fetchone()
            return row["value"] if row else None

    def log_event(self, level: str, kind: str, message: str, details: dict | None = None) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO events (level, kind, message, details_json, created_at) VALUES (?, ?, ?, ?, ?)",
                (level, kind, message, json.dumps(details or {}, default=str), _now()),
            )

    def recent_orders(self, limit: int = 20) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, mode, broker, symbol, side, quantity, order_type, status, broker_order_id, fill_price, fees, strategy_id, trade_date, message FROM orders ORDER BY id DESC LIMIT ?",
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
                SELECT broker,
                       COUNT(*) AS closed,
                       COALESCE(SUM(realized_pnl), 0) AS pnl
                FROM positions
                WHERE status='CLOSED'
                GROUP BY broker
                """
            ).fetchall():
                by_broker[row["broker"]] = {
                    "closed": int(row["closed"]),
                    "realized_pnl": round(float(row["pnl"]), 2),
                }
        return {
            "db_path": str(self.db_path),
            "trade_date": day,
            "kill_switch": self.kill_switch_reason(),
            "total_orders": int(total_orders),
            "rejected_orders": int(rejected),
            "open_positions": int(open_pos),
            "closed_positions": int(closed_pos),
            "by_broker": by_broker,
        }
