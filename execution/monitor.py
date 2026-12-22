"""Continuous single-broker position supervision and restart recovery."""

import json
import math
import time
from datetime import UTC, datetime

from .engine import evaluate_exit
from .ledger import IST
from .safety import STALE_SECONDS, heartbeat_age


class Monitor:
    def __init__(self, engine, broker, *, paper_quotes=None, plan=None):
        self.engine = engine
        self.broker = broker
        self.db = engine.ledger
        self.paper_quotes = paper_quotes
        self.plan = plan
        if plan and engine.live and plan.plan.paper_only:
            raise ValueError("Quant Lab exports can run only in paper mode.")
        if engine.live and paper_quotes is not None:
            raise ValueError("Paper quotes are forbidden in live mode.")

    def _quote(self, pos):
        if self.paper_quotes is not None:
            px = self.paper_quotes(pos.symbol)
        else:
            adapter = self.engine.adapters[self.broker]
            px = (
                adapter.quote(pos.symbol, pos.side)
                if self.broker == "vantage_mt5"
                else adapter.quote(pos.symbol)
            )
        if not math.isfinite(px) or px <= 0:
            raise ValueError("Invalid quote")
        return px

    def _cancel(self, row):
        if row["cancel_requested"] or not row["broker_order_id"]:
            return
        with self.db.atomic() as conn:
            claimed = conn.execute(
                """UPDATE orders SET cancel_requested=1 WHERE id=? AND
                revision=? AND cancel_requested=0""",
                (row["id"], row["revision"]),
            ).rowcount
        if claimed:
            # A cancellation request is NOT a terminal broker report.
            result = self.engine.adapters[self.broker].cancel_order(row["broker_order_id"])
            self.db.log_event(
                "INFO" if result.accepted else "ERROR",
                "cancel_requested",
                result.status,
                {"order": row["id"]},
            )

    def _cycle(self):
        engine = self.engine
        now = engine.now().astimezone(IST)
        hm = now.strftime("%H:%M")
        day = str(now.date())
        issues = engine.reconcile(self.broker)
        mode = engine.mode
        positions = self.db.list_open_positions(self.broker, mode)
        pending = self.db.pending(self.broker, mode)
        report = {
            "time": now.isoformat(),
            "mode": mode.value,
            "broker": self.broker,
            "issues": issues,
            "orders": [],
            "open_at_poll": len(positions),
        }
        # Multiple paper strategies can hold the same contract with different stops.
        prices = {}
        due = {}
        pnl = self.db.daily_realized_pnl(self.broker, day, mode)
        realized = pnl
        for p in positions:
            if p.trade_date < day or hm >= p.exit_time_ist:
                due[p.position_id] = "time"
            try:
                if engine.live and (p.position_id in due or self.db.kill_switch_reason(mode)):
                    continue  # Emergency and scheduled exits do not depend on a local quote.
                price = prices[p.position_id] = self._quote(p)
                if engine.live and self.broker == "vantage_mt5":
                    pnl += engine.adapters[self.broker].floating_profit(p, price)
                else:
                    conversion = (
                        price if self.broker == "vantage_mt5" and p.symbol.startswith("USD") else 1
                    )
                    pnl += (
                        (price - p.entry_price)
                        / conversion
                        * p.quantity
                        * p.contract_size
                        * (1 if p.side == "BUY" else -1)
                    )
                reason = evaluate_exit(p, price, hm)
                if reason:
                    due[p.position_id] = reason
            except Exception as exc:
                issues[p.symbol] = f"Quote/P&L unavailable ({type(exc).__name__})"
                if engine.live:
                    due[p.position_id] = "quote_failure"
        if pnl <= -abs(engine.risk.limits.max_daily_loss) and not self.db.kill_switch_reason(mode):
            self.db.trigger_kill_switch(f"{self.broker} marked loss limit reached", mode)
        halt = self.db.kill_switch_reason(mode)
        if halt:
            report["halt"] = halt
        due_symbols = {p.symbol for p in positions if p.position_id in due}
        for row in pending:
            if not engine.live:
                continue
            expiry = json.loads(row["request_json"]).get("valid_until")
            if not row["exit_id"] and (
                (expiry and now >= datetime.fromisoformat(expiry))
                or halt
                or row["trade_date"] < day
                or hm >= "15:15"
                or row["symbol"] in due_symbols
                or row["filled_qty"] > 0
            ):
                try:
                    self._cancel(row)
                except Exception as exc:
                    issues[row["symbol"]] = f"Check cancellation ({type(exc).__name__})"
        for p in positions:
            reason = "kill" if halt else due.get(p.position_id)
            if not reason or any(r["symbol"] == p.symbol for r in pending):
                continue
            if not engine.live and p.position_id not in prices:
                continue
            try:
                result = engine.close_position(p, prices.get(p.position_id), reason)
                report["orders"].append([p.symbol, reason, result.status])
                if not result.accepted:
                    issues[p.symbol] = result.message or result.status
            except Exception as exc:
                issues[p.symbol] = f"Exit unresolved ({type(exc).__name__})"
        if self.plan and not (halt or issues or positions or pending):
            try:
                result = self.plan.step(engine, now)
            except ValueError as exc:
                issues["strategy"] = str(exc)
                result = None
            if self.plan.decision:
                report["signal"] = self.plan.decision
            if result:
                report["orders"].append(["signal", "entry", result.status])
                if not result.accepted:
                    issues["entry"] = result.message
        # A fill, missing quote or scheduled exit invalidates this poll's mark.
        report["floating"] = (
            round(pnl - realized, 2)
            if not report["orders"] and not issues and len(prices) == len(positions)
            else None
        )
        return report

    def cycle(self):
        try:
            report = self._cycle()
        except Exception as exc:
            report = {
                "broker": self.broker,
                "issues": {"*": f"Reconciliation unavailable ({type(exc).__name__})"},
            }
        if report["issues"]:
            self.db.log_event("WARNING", "monitor", json.dumps(report["issues"]))
        return report

    @property
    def watch_key(self):
        return f"watch:{self.engine.mode}:{self.broker}"

    def publish(self, report, now=None):
        """Commit the heartbeat and its sanitized transition history in one transaction."""
        now = now or datetime.now(UTC)
        stamp = now.isoformat()
        issues = report["issues"]
        limits = self.engine.risk.limits
        strategy = self.plan.plan if self.plan else None
        with self.db.atomic() as conn:
            try:
                previous = json.loads(self.db.state(self.watch_key) or "{}")
            except ValueError:
                previous = {}
            if not isinstance(previous, dict):
                previous = {}
            halted = bool(self.db.kill_switch_reason(self.engine.mode))
            pending = bool(self.db.pending(self.broker, self.engine.mode))
            state = (
                "halt"
                if halted
                else "pending"
                if pending
                else "quote"
                if any(str(v).startswith("Quote/P&L unavailable") for v in issues.values())
                else "issue"
                if issues
                else "healthy"
            )
            hb = {
                "ok": not issues,
                "issues": len(issues),
                "floating": report.get("floating"),
                "strategy": None
                if not strategy
                else {
                    "market": strategy.market,
                    "rules": strategy.rules,
                    "required": strategy.required,
                },
                "stamp": stamp,
                "max_loss": limits.max_daily_loss,
                "max_qty": limits.max_order_qty,
                "max_positions": limits.max_open_positions,
                "max_orders": limits.max_orders_per_day,
                "state": state,
            }
            age = heartbeat_age(previous, now)
            codes = []
            if not previous:
                codes.append("started")
            elif age is None or not 0 <= age <= STALE_SECONDS:
                codes.append("restarted")
            if state != previous.get("state") and (state != "healthy" or previous.get("state")):
                codes.append(state)
            codes.extend(
                "entry" if reason == "entry" else "exit"
                for _, reason, _ in report.get("orders", [])
            )
            for code in codes:
                self._record(conn, code, stamp)
            conn.execute(
                "INSERT OR REPLACE INTO state VALUES (?,?,?)",
                (self.watch_key, json.dumps(hb, allow_nan=False), stamp),
            )

    def _record(self, conn, code, stamp):
        level = "WARNING" if code in ("quote", "halt", "issue", "pending", "restarted") else "INFO"
        conn.execute(
            "INSERT INTO events(level,kind,message,details_json,created_at) VALUES(?,?,?,'{}',?)",
            (level, self.watch_key, code, stamp),
        )

    def run(self, interval=3.0, once=False):
        if not 1 <= interval <= 10:
            raise ValueError("Use a polling interval of 1 to 10 seconds.")
        try:
            while True:
                report = self.cycle()
                if not once:
                    self.publish(report)
                print(json.dumps(report), flush=True)
                if once:
                    return int(bool(report["issues"]))
                time.sleep(interval)
        finally:
            if not once:
                with self.db.atomic() as conn:
                    conn.execute("DELETE FROM state WHERE key=?", (self.watch_key,))
                    self._record(conn, "stopped", datetime.now(UTC).isoformat())
