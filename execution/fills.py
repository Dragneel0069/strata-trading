"""Apply cumulative broker reports exactly once inside a SQLite transaction."""

import json
from math import isfinite

from core.quant import option_cost

from .ledger import PENDING, _now
from .models import OrderRequest


def compute_sl_tp(req, entry_price, digits=None):
    sign = 1 if req.side == "BUY" else -1

    def level(price, pct, bps, direction):
        if price is not None:
            return price
        if not (pct or bps):
            return None
        distance = pct / 100 if pct else bps / 10000
        return round(
            entry_price * (1 + direction * sign * distance),
            digits if digits is not None else (2 if pct and req.broker == "zerodha" else 8),
        )

    return level(req.sl_price, req.sl_pct, req.sl_bps, -1), level(
        req.tp_price, req.tp_pct, req.tp_bps, 1
    )


def apply_report(ledger, row, result, max_loss):
    """A stale poll cannot overwrite another worker's more recent snapshot."""
    req = OrderRequest(**json.loads(row["request_json"]))
    with ledger.atomic() as c:
        current = ledger.order(req.idempotency_key)
        if current["revision"] != row["revision"] or current["status"] not in PENDING:
            return False
        oid = result.order_id or row["broker_order_id"]
        if row["broker_order_id"] and oid != row["broker_order_id"]:
            raise ValueError("Order ID changed.")
        status = result.status
        if status in ("ERROR", "UNKNOWN"):
            status = "UNKNOWN"
        elif status not in ("SUBMITTED", "PARTIAL", "FILLED", "CANCELLED", "REJECTED"):
            raise ValueError("Unexpected order status.")
        qty = float(result.filled_qty)
        price = result.fill_price
        if status == "SUBMITTED":
            # A submission acknowledgement never supplies evidence of a trade.
            qty, price = 0, None
        if not isfinite(qty) or not row["filled_qty"] <= qty <= req.quantity + 1e-8:
            raise ValueError("Inconsistent cumulative fill.")
        if status == "FILLED" and abs(qty - req.quantity) > 1e-8:
            raise ValueError("Missing full-fill evidence.")
        if qty and (not price or not isfinite(price) or price <= 0 or status == "REJECTED"):
            raise ValueError("Invalid broker fill price or status.")
        if status == "PARTIAL" and not qty:
            raise ValueError("Partial fill must include actual quantity.")
        fees = result.fees
        if qty and req.broker == "zerodha":
            fees = option_cost(qty * price, req.side == "BUY", row["trade_date"])
        size = 1 if req.broker == "zerodha" else (result.contract_size or req.contract_size)
        if not isfinite(size) or size <= 0 or not isfinite(fees):
            raise ValueError("Invalid contract size or fees.")
        gross = 0.0
        now = _now()
        sl, tp = (None, None)
        if qty and row["exit_id"] is None:
            sl, tp = compute_sl_tp(req, price)
            pid = "POS-" + str(row["id"])
            if row["mode"] == "live" and req.broker == "vantage_mt5" and not result.position_ticket:
                raise ValueError("Unidentified MT5 position.")
            c.execute(
                """INSERT INTO positions(position_id,mode,broker,symbol,side,quantity,entry_price,
                strategy_id,sl_price,tp_price,exit_time_ist,status,trade_date,opened_at,
                position_ticket,contract_size,account,realized_pnl)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,'OPEN',?,?,?,?,?,?)
                ON CONFLICT(position_id) DO UPDATE SET quantity=excluded.quantity,
                entry_price=excluded.entry_price,sl_price=excluded.sl_price,tp_price=excluded.tp_price,
                position_ticket=excluded.position_ticket,contract_size=excluded.contract_size,
                realized_pnl=excluded.realized_pnl WHERE positions.status='OPEN'""",
                (
                    pid,
                    row["mode"],
                    req.broker,
                    req.symbol,
                    req.side,
                    qty,
                    price,
                    req.strategy_id,
                    sl,
                    tp,
                    req.exit_time_ist,
                    row["trade_date"],
                    now,
                    result.position_ticket,
                    size,
                    row["account"],
                    -fees,
                ),
            )
        elif qty:
            pos = ledger.position(row["exit_id"])
            if (
                not pos
                or pos.mode != row["mode"]
                or pos.account != row["account"]
                or pos.status != "OPEN"
            ):
                raise ValueError("Exit does not match open position.")
            if pos.position_ticket and result.position_ticket != pos.position_ticket:
                raise ValueError("Wrong exit ticket.")
            delta = qty - row["filled_qty"]
            remaining = round(pos.quantity - delta, 8)
            if remaining < 0:
                raise ValueError("Over-close.")
            if req.broker == "vantage_mt5" and row["mode"] == "live" and result.profit is None:
                raise ValueError("Missing MT5 account-currency profit")
            gross = (
                result.profit
                if result.profit is not None
                else (1 if pos.side == "BUY" else -1)
                * (price - pos.entry_price)
                * qty
                * pos.contract_size
            )
            if (
                row["mode"] == "dry_run"
                and req.broker == "vantage_mt5"
                and req.symbol.startswith("USD")
            ):
                gross /= price
            if not isfinite(gross):
                raise ValueError("Invalid realized profit.")
            pnl = pos.realized_pnl + (gross - row["gross"]) - (fees - row["fees"])
            c.execute(
                """UPDATE positions SET status=?,quantity=?,exit_price=?,realized_pnl=?,
                     exit_reason=?,closed_at=? WHERE position_id=?""",
                (
                    "OPEN" if remaining else "CLOSED",
                    remaining,
                    price,
                    round(pnl, 8),
                    row["reason"],
                    None if remaining else now,
                    pos.position_id,
                ),
            )
        c.execute(
            """UPDATE orders SET status=?,broker_order_id=?,fill_price=?,filled_qty=?,fees=?,
                gross=?,sl_price=?,tp_price=?,message=?,raw_json=?,updated_at=?,revision=revision+1 WHERE id=?""",
            (
                status,
                oid,
                price,
                qty,
                fees,
                gross,
                sl,
                tp,
                result.message,
                json.dumps(result.raw, default=str),
                now,
                row["id"],
            ),
        )
        if status != row["status"] or qty != row["filled_qty"]:
            ledger.log_event(
                "INFO", "order_update", status, {"order": row["id"], "qty": qty, "price": price}
            )
        if qty and ledger.daily_realized_pnl(req.broker, row["trade_date"], row["mode"]) <= -abs(
            max_loss
        ):
            ledger.trigger_kill_switch(f"{req.broker} loss limit reached", row["mode"])
        return True
