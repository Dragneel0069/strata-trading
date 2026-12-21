"""One local, read-only market recording at a time, independent of execution."""

import json
import sqlite3
import threading
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from . import feeds, structure
from . import market_data as md


class Start(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: Literal["kraken", "kite", "mt5"]
    symbol: str = Field(min_length=1, max_length=24)
    suffix: str = Field("", pattern=r"^[a-zA-Z0-9._#+-]{0,10}$")


class Recorder:
    def __init__(self, path: Path):
        self.path = path
        self.lock = threading.Lock()
        self.worker = None
        self.stop = threading.Event()
        self.active = None
        self.message = "Idle"
        self.chain_status = ""

    def db(self):
        return sqlite3.connect(self.path, timeout=8)

    def create(self, source, symbol):
        self.path.parent.mkdir(exist_ok=True, parents=True)
        with closing(self.db()) as db, db:
            db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS recordings(
              id INTEGER PRIMARY KEY, source TEXT, symbol TEXT, started INTEGER, retries INTEGER DEFAULT 0);
            CREATE TABLE IF NOT EXISTS ticks(
              run INTEGER, n INTEGER PRIMARY KEY, t INTEGER, uid TEXT, payload TEXT, UNIQUE(run,uid));
            CREATE INDEX IF NOT EXISTS tape_order ON ticks(run,t,n);
            CREATE TABLE IF NOT EXISTS snapshots(run INTEGER, at TEXT, payload TEXT, PRIMARY KEY(run,at));
            """)
            return db.execute(
                "INSERT INTO recordings(source,symbol,started) VALUES(?,?,?)",
                (source, symbol, md.millis()),
            ).lastrowid

    def append(self, key, rows):
        with closing(self.db()) as db, db:
            db.executemany(
                "INSERT OR IGNORE INTO ticks(run,t,uid,payload) VALUES(?,?,?,?)",
                [(key, r["t"], r.get("id"), json.dumps(r, allow_nan=False)) for r in rows],
            )

    def snapshot(self, key, feed):
        with closing(self.db()) as db, db:
            db.execute(
                "INSERT OR IGNORE INTO snapshots VALUES(?,?,?)",
                (key, feed["live"]["observed"], json.dumps(feed, allow_nan=False)),
            )

    def replay(self, key):
        """Only use observations made in the last minute BEFORE each candle close."""
        if not self.path.exists():
            raise ValueError("No recordings.")
        with closing(self.db()) as db:
            rows = db.execute("SELECT at,payload FROM snapshots WHERE run=? ORDER BY at", (key,))
            by_close = {}
            last = None
            for at, payload in rows:
                last = json.loads(payload)
                dt = datetime.fromisoformat(at).astimezone(feeds.IST)
                if dt.minute % 5 == 4:
                    end = (dt + timedelta(minutes=1)).strftime("%H:%M")
                    by_close[(last["day"], last["expiry"], end)] = last["live"]
            if not last:
                raise ValueError("No option chain has been recorded yet.")
            for b in last["frames"]:
                b.update(by_close.get((last["day"], last["expiry"], b["time"]), {}))
            return {k: last[k] for k in ("day", "expiry", "lot", "frames")}

    def read(self, key=None, offset=None):
        out = dict(
            active=self.active,
            message=self.message,
            chainStatus=self.chain_status,
            sessions=[],
            events=[],
            offset=0,
            total=0,
            chains=0,
        )
        if not self.path.exists():
            return out
        with closing(self.db()) as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN")
            sessions = [
                dict(r) for r in db.execute("SELECT * FROM recordings ORDER BY id DESC LIMIT 200")
            ]
            out["sessions"] = sessions
            if not sessions:
                return out
            key = key or sessions[0]["id"]
            run = db.execute("SELECT * FROM recordings WHERE id=?", (key,)).fetchone()
            if not run:
                raise ValueError("Unknown recording.")
            total = db.execute("SELECT count(*) FROM ticks WHERE run=?", (key,)).fetchone()[0]
            chains = db.execute("SELECT count(*) FROM snapshots WHERE run=?", (key,)).fetchone()[0]
            start = (
                (max(0, total - 1) // 2500) * 2500 if offset is None else max(0, min(total, offset))
            )
            rows = db.execute(
                "SELECT payload FROM ticks WHERE run=? ORDER BY t,n LIMIT 2500 OFFSET ?",
                (key, start),
            )
            out.update(
                run=dict(run),
                total=total,
                chains=chains,
                offset=start,
                events=[json.loads(r[0]) for r in rows],
            )
            return out

    def begin(self, req):
        src = req.source
        if req.symbol not in md.MARKETS[src] or (req.suffix and src != "mt5"):
            raise ValueError("Select a supported instrument.")
        if src != "kraken" and not feeds.availability()[src]:
            raise ValueError(
                "Zerodha is offline. Configure Kite locally."
                if src == "kite"
                else "Vantage is offline. Enable MT5 on your local Windows server."
            )
        now = datetime.now(feeds.IST)
        if src == "kite" and (now.weekday() >= 5 or not "09:15" <= now.strftime("%H:%M") < "15:15"):
            raise ValueError("Start Kite during 09:15–15:15 IST on a trading day.")
        with self.lock:
            if self.worker and self.worker.is_alive():
                raise ValueError("Stop the current recording first.")
            sym = req.symbol + req.suffix
            key = self.create(src, sym)
            self.stop = threading.Event()
            self.active = key
            self.message = "Connecting"
            self.chain_status = ""
            self.worker = threading.Thread(target=self.record, args=(key, src, sym), daemon=True)
            self.worker.start()
            return key

    def halt(self, key):
        with self.lock:
            if key != self.active:
                raise ValueError("Recording already ended or changed. Refresh.")
            self.message = "Stopping"
            self.stop.set()

    def chains(self, key):
        while not self.stop.is_set():
            try:
                self.snapshot(key, structure.kite())
                self.chain_status = "Chain recorded"
            except Exception:
                self.chain_status = "Waiting for fresh option quotes and completed candles"
            self.stop.wait(20)

    def record(self, key, src, sym):
        day = datetime.now(feeds.IST).date()
        state = {}
        chain = None
        if src == "kite":
            chain = threading.Thread(target=self.chains, args=(key,), daemon=True)
            chain.start()

        def emit(rows):
            if not self.stop.is_set() and rows:
                self.append(key, rows)
                self.message = "Receiving"
                state["failures"] = 0

        try:
            while not self.stop.is_set():
                try:
                    if src == "kite":
                        now = datetime.now(feeds.IST)
                        if now.date() != day or now.strftime("%H:%M") >= "15:20":
                            break
                        md.kite_stream(self.stop, emit)
                    else:
                        # Only advance the venue cursor after the write committed.
                        cursor = state.copy()
                        rows = (md.kraken if src == "kraken" else md.mt5)(sym, cursor)
                        if rows:
                            emit(rows)
                        else:
                            self.message = "Waiting for ticks"
                        state.update({k: v for k, v in cursor.items() if k != "failures"})
                        self.stop.wait(6 if src == "kraken" else 2)
                except sqlite3.Error:
                    self.message = "Database write failed. Check local storage."
                    break
                except Exception:
                    if self.stop.is_set():
                        break
                    with closing(self.db()) as db, db:
                        db.execute("UPDATE recordings SET retries=retries+1 WHERE id=?", (key,))
                    state["failures"] = state.get("failures", 0) + 1
                    delay = min(60, 2 ** min(6, state["failures"]))
                    self.message = (
                        f"Feed unavailable · retry in {delay}s. Check connection and data access."
                    )
                    self.stop.wait(delay)
        finally:
            self.stop.set()
            if chain:
                chain.join()
            if not self.message.startswith("Database"):
                self.message = "Stopped"
            self.active = None
