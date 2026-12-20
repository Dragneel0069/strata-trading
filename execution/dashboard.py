"""Local, read-only reporting. Never construct a TradeLedger or a broker adapter here."""

import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from .ledger import IST, OPEN_SQL


def dashboard(path, broker="zerodha", mode="dry_run", now=None):
    if broker not in ("zerodha", "vantage_mt5") or mode not in ("dry_run", "live"):
        raise ValueError("Choose a broker and a ledger mode.")
    now = now or datetime.now(UTC)
    day = str(now.astimezone(IST).date())
    if not path:
        return dict(connected=False)
    uri = Path(path).resolve().as_uri() + "?mode=ro"
    try:
        with closing(sqlite3.connect(uri, uri=True, timeout=1)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")

            def state(key):
                row = db.execute("SELECT value FROM state WHERE key=?", (key,)).fetchone()
                return row[0] if row else None

            def rows(sql):
                return [dict(r) for r in db.execute(sql, (broker, mode))]

            hb = json.loads(state(f"watch:{mode}:{broker}") or "{}")
            age = (now - datetime.fromisoformat(hb["stamp"])).total_seconds() if hb else None
            halted = bool(state("kill_switch") or state("kill_" + mode))
            fresh = age is not None and 0 <= age <= 30
            health = (
                "Stopped"
                if not hb
                else "Stale"
                if not fresh
                else "Healthy"
                if hb.get("ok")
                else "Check monitor"
            )
            positions = rows("""SELECT symbol,side,quantity,entry_price,sl_price,tp_price,
                 exit_time_ist,trade_date,strategy_id FROM positions
                 WHERE broker=? AND mode=? AND status='OPEN' ORDER BY opened_at DESC""")
            orders = rows("""SELECT trade_date,created_at,symbol,side,quantity,filled_qty,
                fill_price,status,fees,strategy_id,reason FROM orders
                WHERE broker=? AND mode=? ORDER BY id DESC LIMIT 100""")
            pending = rows(f"""SELECT symbol,side,quantity,filled_qty,status,cancel_requested
                     FROM orders WHERE broker=? AND mode=? AND {OPEN_SQL} ORDER BY id""")
            days = rows("""SELECT trade_date, sum(status='CLOSED') closed,
                sum(status='CLOSED' AND realized_pnl>0) wins,
                round(sum(realized_pnl),2) net
                FROM positions WHERE broker=? AND mode=?
                GROUP BY trade_date ORDER BY trade_date DESC""")
            today = next((d["net"] for d in days if d["trade_date"] == day), 0)
            return dict(
                connected=True,
                broker=broker,
                mode=mode,
                day=day,
                health=health,
                halted=halted,
                age=None if age is None else round(age, 1),
                heartbeat=hb.get("stamp"),
                issue_count=hb.get("issues"),
                max_loss=hb.get("max_loss"),
                max_qty=hb.get("max_qty"),
                floating=hb.get("floating") if fresh and hb.get("ok") else None,
                plan=hb.get("strategy"),
                positions=positions,
                pending=pending,
                orders=orders,
                daily=days,
                realized=today,
                currency="INR" if broker == "zerodha" else "USD",
            )
    except (sqlite3.Error, OSError, TypeError, ValueError, KeyError, AttributeError):
        raise ValueError(
            "Ledger unavailable. Check the monitor path and database version."
        ) from None
