"""Execution engine wiring Strata signals, risk guardrails, broker adapters, and SQLite ledger."""

from dataclasses import replace
from datetime import date
from uuid import uuid4

from core.quant import LabConfig, decisions, option_cost
from core.strategies import PRICE_STRATEGIES

from .brokers import BrokerAdapter, DryRunAdapter
from .ledger import TradeLedger
from .models import ExecutionMode, OrderRequest, OrderResult, Position, RiskLimits
from .risk import RiskGuard


def compute_sl_tp(req: OrderRequest, entry_price: float) -> tuple[float | None, float | None]:
    """Derive hard SL/TP prices from explicit levels, % (options), or bps (FX/gold)."""
    is_buy = req.side.upper() == "BUY"
    sl = req.sl_price
    tp = req.tp_price
    if sl is None:
        if req.sl_pct:
            sl = round(entry_price * (1.0 - req.sl_pct / 100.0), 2)
        elif req.sl_bps:
            sl = round(entry_price * (1.0 - (1 if is_buy else -1) * req.sl_bps / 10000.0), 5)
    if tp is None:
        if req.tp_pct:
            tp = round(entry_price * (1.0 + req.tp_pct / 100.0), 2)
        elif req.tp_bps:
            tp = round(entry_price * (1.0 + (1 if is_buy else -1) * req.tp_bps / 10000.0), 5)
    return sl, tp


def evaluate_exit(pos: Position, current_price: float, current_hm: str) -> str | None:
    """Return exit reason ('sl', 'tp', 'time') or None if position should stay open."""
    is_buy = pos.side.upper() == "BUY"
    if pos.sl_price is not None:
        if (is_buy and current_price <= pos.sl_price) or (
            not is_buy and current_price >= pos.sl_price
        ):
            return "sl"
    if pos.tp_price is not None:
        if (is_buy and current_price >= pos.tp_price) or (
            not is_buy and current_price <= pos.tp_price
        ):
            return "tp"
    if current_hm >= pos.exit_time_ist:
        return "time"
    return None


def signal_from_bars(
    bars,
    market: str,
    rules: list[str],
    required: int,
    first_entry: str = "09:20",
    last_entry: str = "15:10",
    day: date | None = None,
) -> tuple[int, int, list[int]] | None:
    """Reuse Strata's exact quant.decisions signal engine (zero look-ahead)."""
    d = day or date.fromisoformat(bars[0].t[:10])
    cfg_market = "EURUSD" if market == "XAUUSD" else market
    cfg = LabConfig(
        market=cfg_market,
        rules=list(rules),
        required=required,
        start=d,
        end=d,
        first_entry=first_entry,
        last_entry=last_entry,
    )
    settings = {k: cfg.signal_config(k) for k in cfg.rules if k in PRICE_STRATEGIES}
    key = "combined" if len(rules) > 1 else rules[0]
    return decisions(bars, cfg, settings).get(key)


class ExecutionEngine:
    def __init__(
        self,
        ledger: TradeLedger,
        adapters: dict[str, BrokerAdapter] | None = None,
        limits: RiskLimits | None = None,
        mode: ExecutionMode = ExecutionMode.DRY_RUN,
        clock=None,
    ):
        self.ledger = ledger
        self.mode = mode
        self.risk = RiskGuard(ledger, limits=limits, **({"clock": clock} if clock else {}))
        self.adapters = adapters or {}

    def _adapter_for(self, broker: str) -> BrokerAdapter:
        if self.mode == ExecutionMode.DRY_RUN:
            slip = 5.0 if broker == "zerodha" else 1.0
            tick = 0.05 if broker == "zerodha" else 0.0
            return DryRunAdapter(name=broker, slip_bps=slip, tick=tick)
        if broker not in self.adapters:
            raise ValueError(f"No live adapter configured for broker '{broker}'.")
        return self.adapters[broker]

    def submit_entry(self, req: OrderRequest, trade_date: str | None = None) -> OrderResult:
        decision = self.risk.check_entry(req, self.mode, trade_date=trade_date)
        if not decision.allowed:
            res = OrderResult(False, "REJECTED", message=decision.reason)
            if not self.ledger.has_idempotency_key(req.idempotency_key):
                self.ledger.record_order(req, res, self.mode.value, trade_date=trade_date)
            self.ledger.log_event("WARNING", "risk_reject", decision.reason, {"symbol": req.symbol, "broker": req.broker})
            return res

        adapter = self._adapter_for(req.broker)
        res = adapter.place_order(req)
        fill_px = res.fill_price or req.price or req.reference_price
        if res.accepted and fill_px is not None:
            sl, tp = compute_sl_tp(req, fill_px)
            req = replace(req, sl_price=sl, tp_price=tp)
            if req.broker == "zerodha" and res.fees == 0.0 and self.mode == ExecutionMode.DRY_RUN:
                res = replace(
                    res,
                    fees=option_cost(res.filled_qty * fill_px, req.side.upper() == "BUY", trade_date or "2026-12-20"),
                )
        self.ledger.record_order(req, res, self.mode.value, trade_date=trade_date)

        if res.accepted and fill_px is not None:
            pid = f"POS-{uuid4().hex[:10]}"
            self.ledger.open_position(
                pid, self.mode.value, req, fill_px, res.filled_qty, trade_date=trade_date
            )
            self.ledger.log_event(
                "INFO",
                "entry_filled",
                f"{req.side} {res.filled_qty} {req.symbol} @ {fill_px}",
                {"position_id": pid, "mode": self.mode.value, "sl": req.sl_price, "tp": req.tp_price},
            )
        else:
            self.ledger.log_event("ERROR", "entry_failed", res.message, {"symbol": req.symbol, "broker": req.broker})
        return res

    def close_position(
        self,
        pos: Position,
        exit_price: float,
        reason: str,
        idempotency_key: str | None = None,
        trade_date: str | None = None,
    ) -> OrderResult:
        close_side = "SELL" if pos.side.upper() == "BUY" else "BUY"
        idem = idempotency_key or f"exit:{pos.position_id}:{reason}"
        req = OrderRequest(
            broker=pos.broker,
            symbol=pos.symbol,
            side=close_side,
            quantity=pos.quantity,
            strategy_id=pos.strategy_id,
            idempotency_key=idem,
            order_type="LIMIT",
            price=exit_price,
            reference_price=exit_price,
            exchange="NFO" if pos.broker == "zerodha" else "MT5",
        )
        decision = self.risk.check_exit(req)
        if not decision.allowed:
            return OrderResult(False, "REJECTED", message=decision.reason)

        adapter = self._adapter_for(pos.broker)
        res = adapter.place_order(req)
        fill_px = res.fill_price if res.fill_price is not None else exit_price
        fees = res.fees
        if res.accepted and pos.broker == "zerodha" and fees == 0.0 and self.mode == ExecutionMode.DRY_RUN:
            buy_fee = option_cost(pos.quantity * pos.entry_price, True, trade_date or "2026-12-20")
            sell_fee = option_cost(pos.quantity * fill_px, False, trade_date or "2026-12-20")
            fees = round(buy_fee + sell_fee, 2)
            res = replace(res, fees=sell_fee)
        self.ledger.record_order(req, res, self.mode.value, trade_date=trade_date)

        if res.accepted:
            sign = 1.0 if pos.side.upper() == "BUY" else -1.0
            realized = round(sign * (fill_px - pos.entry_price) * pos.quantity - fees, 2)
            self.ledger.close_position(pos.position_id, fill_px, realized, reason)
            self.ledger.log_event(
                "INFO",
                "position_closed",
                f"Closed {pos.symbol} ({reason}) @ {fill_px}, PnL={realized}",
                {"position_id": pos.position_id, "pnl": realized, "reason": reason},
            )
            # Auto-trip kill switch immediately after a breach of daily max loss.
            day_pnl = self.ledger.daily_realized_pnl(pos.broker, trade_date)
            if day_pnl <= -abs(self.risk.limits.max_daily_loss):
                self.ledger.trigger_kill_switch(
                    f"Auto kill switch: {pos.broker} daily PnL {day_pnl:.2f} <= -{self.risk.limits.max_daily_loss:.2f}"
                )
        return res
