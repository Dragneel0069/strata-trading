"""Local, read-only reporting. Never construct a TradeLedger or a broker adapter here."""

import json
import math
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from .ledger import IST, OPEN_SQL
from .safety import INCIDENTS, STALE_SECONDS, assess, heartbeat_age, positive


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
            if not isinstance(hb, dict):
                raise ValueError()
            age = heartbeat_age(hb, now)
            ok = hb.get("ok") is True and not hb.get("issues")
            mark = hb.get("floating")
            if type(mark) not in (int, float) or not math.isfinite(mark):
                mark = None
            halted = bool(state("kill_switch") or state("kill_" + mode))
            fresh = age is not None and 0 <= age <= STALE_SECONDS
            health = (
                "Stopped"
                if not hb
                else "Stale"
                if not fresh
                else "Healthy"
                if ok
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
            count = db.execute(
                "SELECT count(*) FROM orders WHERE broker=? AND mode=? AND trade_date=? AND status!='REJECTED'",
                (broker, mode, day),
            ).fetchone()[0]
            history = [
                dict(time=stamp, event=code, detail=INCIDENTS[code])
                for stamp, code in db.execute(
                    "SELECT created_at,message FROM events WHERE kind=? ORDER BY id DESC LIMIT 50",
                    (f"watch:{mode}:{broker}",),
                )
                if code in INCIDENTS
            ]
            strategy = hb.get("strategy")
            plan = None
            if (
                isinstance(strategy, dict)
                and isinstance(strategy.get("market"), str)
                and isinstance(strategy.get("rules"), list)
                and strategy["rules"]
                and all(isinstance(rule, str) for rule in strategy["rules"])
                and type(strategy.get("required")) is int
                and 1 <= strategy["required"] <= len(strategy["rules"])
            ):
                plan = {k: strategy[k] for k in ("rules", "required", "market")}

            def limit(k):
                return hb[k] if positive(hb.get(k)) else None

            data = dict(
                connected=True,
                broker=broker,
                mode=mode,
                day=day,
                health=health,
                halted=halted,
                age=None if age is None else round(age, 1),
                heartbeat=hb.get("stamp"),
                issue_count=hb.get("issues"),
                max_loss=limit("max_loss"),
                max_qty=limit("max_qty"),
                max_orders=limit("max_orders"),
                max_positions=limit("max_positions"),
                order_count=count,
                legacy=bool(mode == "live" and state("legacy_live")),
                incidents=history,
                floating=mark if fresh and ok else None,
                plan=plan,
                positions=positions,
                pending=pending,
                orders=orders,
                daily=days,
                realized=today,
                currency="INR" if broker == "zerodha" else "USD",
            )
            data["safety"] = assess(data, now, age)
            return data
    except (sqlite3.Error, OSError, TypeError, ValueError, KeyError, AttributeError):
        raise ValueError(
            "Ledger unavailable. Check the monitor path and database version."
        ) from None
