"""Create a disposable paper ledger for the broker dashboard browser checks."""

import argparse
import json
from pathlib import Path

from execution.cli import main
from execution.engine import ExecutionEngine
from execution.ledger import TradeLedger
from execution.models import ExecutionMode, OrderRequest


def fixture(path):
    path.touch(exist_ok=False)
    if main(["--db", str(path), "demo-run"]):
        raise RuntimeError("Failed to fill the paper ledger.")
    db = TradeLedger(path)
    e = ExecutionEngine(db)
    req = OrderRequest(
        "zerodha",
        "NIFTY26D2225550CE",
        "BUY",
        65,
        "ema",
        "test-only",
        price=181.60,
        sl_pct=20,
        tp_pct=40,
    )
    result = e.submit_entry(req, trade_date="2026-12-17")
    if not result.accepted:
        raise RuntimeError(result.message)
    req = OrderRequest(
        "zerodha", "NIFTY26D2225550PE", "BUY", 65, "rsi", "pending-only", price=109, sl_pct=20
    )
    db.reserve(req, ExecutionMode.DRY_RUN, "2026-12-17", "paper")
    stamp = "2026-12-17T04:50:00+00:00"
    with db.atomic() as conn:
        conn.execute("UPDATE orders SET status='SUBMITTED' WHERE idempotency_key='pending-only'")
        conn.execute(
            "INSERT OR REPLACE INTO state VALUES(?,?,?)",
            (
                "watch:dry_run:zerodha",
                json.dumps(
                    dict(stamp=stamp, ok=True, max_loss=3000, max_qty=65, issues=0, floating=42)
                ),
                stamp,
            ),
        )
    db.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path, help="New file only")
    fixture(parser.parse_args().path)
