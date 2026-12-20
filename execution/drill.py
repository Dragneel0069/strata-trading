"""Deterministic end-to-end recovery rehearsal using a disposable paper ledger."""

from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from .dashboard import dashboard
from .engine import ExecutionEngine
from .ledger import IST, TradeLedger
from .models import OrderRequest, RiskLimits
from .monitor import Monitor


def recovery_drill():
    # No path, prices, accounts, broker clients or trade commands come from a request.
    with TemporaryDirectory(prefix="strata-drill-") as directory:
        path = Path(directory) / "example.sqlite3"
        now = datetime(2026, 12, 17, 10, 20, tzinfo=IST)
        broker = "zerodha"
        db = TradeLedger(path)
        results = []

        def setup(quote):
            engine = ExecutionEngine(
                db, limits=RiskLimits(max_daily_loss=1000, max_order_qty=65), now=lambda: now
            )
            return Monitor(engine, broker, paper_quotes=lambda symbol: quote)

        def capture(title, explanation):
            data = dashboard(path, broker, now=now)
            results.append(
                dict(
                    title=title, explanation=explanation, at=now.strftime("%H:%M:%S"), snapshot=data
                )
            )

        try:
            runner = setup(181.60)
            entry = runner.engine.submit_entry(
                OrderRequest(
                    broker,
                    "NIFTY26D2225550CE",
                    "BUY",
                    65,
                    "ema",
                    "drill-entry",
                    price=181.60,
                    sl_pct=20,
                )
            )
            if not entry.accepted:
                raise ValueError("Could not create the demonstration position.")
            runner.publish(runner.cycle(), now)
            capture(
                "Paper entry",
                "The paper engine bought 65 units at ₹181.60. The position is marked at its entry price.",
            )
            now += timedelta(seconds=5)
            runner = setup(float("nan"))
            runner.publish(runner.cycle(), now)
            capture(
                "Quote lost",
                "The quote failed validation. Check the feed and the broker position. The missing mark is deliberately blank.",
            )
            now += timedelta(seconds=35)
            capture(
                "Heartbeat expired",
                "There has been no poll for 35 seconds. Confirm open exposure directly before restarting the monitor.",
            )
            db.close()
            db = TradeLedger(path)
            now += timedelta(seconds=1)
            runner = setup(168.50)
            runner.publish(runner.cycle(), now)
            capture(
                "Monitor restarted",
                "The same database recovered the original position. The restored mark puts the daily loss above 80% of its limit.",
            )
            now += timedelta(seconds=5)
            runner = setup(163.00)
            runner.publish(runner.cycle(), now)
            capture(
                "Loss limit reached",
                "The lower mark breached the ₹1,000 limit. The monitor halted entries and closed the paper position.",
            )
            now += timedelta(seconds=5)
            runner.publish(runner.cycle(), now)
            blocked = runner.engine.submit_entry(
                OrderRequest(
                    broker,
                    "NIFTY26D2225550PE",
                    "BUY",
                    65,
                    "ema",
                    "drill-retry",
                    price=163,
                    sl_pct=20,
                )
            )
            if (
                blocked.accepted
                or db.list_open_positions()
                or db.pending(broker, "dry_run")
                or not db.kill_switch_reason("dry_run")
                or len(db.recent_orders()) != 2
            ):
                raise ValueError("Recovery drill failed to confirm a flat, halted account.")
            capture(
                "Flat and halted",
                "A second entry was blocked. Two fills, zero positions and zero pending orders are confirmed. Leave the halt in place and review the loss.",
            )
            return dict(paper_only=True, steps=results)
        finally:
            db.close()
