"""Managed execution. Journal before submission and reconcile before taking risk."""

import json
import os
from dataclasses import replace
from datetime import date, datetime, timedelta
from uuid import uuid4

from core.quant import LabConfig, decisions
from core.strategies import PRICE_STRATEGIES

from .brokers import DryRunAdapter
from .fills import apply_report
from .fills import compute_sl_tp as compute_sl_tp
from .ledger import IST
from .models import ExecutionMode, OrderRequest, OrderResult
from .risk import RiskGuard


def evaluate_exit(pos, current_price, current_hm):
    if current_hm >= pos.exit_time_ist:
        return "time"
    sign = 1 if pos.side == "BUY" else -1
    if pos.sl_price is not None and sign * (current_price - pos.sl_price) <= 0:
        return "sl"
    if pos.tp_price is not None and sign * (current_price - pos.tp_price) >= 0:
        return "tp"
    return None


class SignalConfig(LabConfig):
    # Archive bounds belong to the historical API, never the streaming engine.
    start: date
    end: date


def signal_from_bars(
    bars,
    market,
    rules,
    required,
    first_entry="09:20",
    last_entry="15:10",
    day=None,
    *,
    replay=False,
    parameters=None,
):
    """Only completed bars. For streaming, emit the first signal on its closing bar only."""
    if not bars:
        return None
    ts = [datetime.fromisoformat(b.t) for b in bars]
    d = day or ts[0].date()
    start = datetime.combine(d, datetime.min.time(), IST) + timedelta(hours=9, minutes=15)
    if any(
        t.tzinfo is None
        or t.utcoffset() != start.utcoffset()
        or t != start + timedelta(minutes=5 * i)
        for i, t in enumerate(ts)
    ):
        raise ValueError("Expected consecutive IST session bars from 09:15.")
    cfg = SignalConfig(
        market="EURUSD" if market == "XAUUSD" else market,
        rules=list(rules),
        required=required,
        start=d,
        end=d,
        first_entry=first_entry,
        last_entry=last_entry,
        **(parameters or {}),
    )
    settings = {k: cfg.signal_config(k) for k in cfg.rules if k in PRICE_STRATEGIES}
    hit = decisions(bars, cfg, settings, closed_only=not replay).get(
        "combined" if len(rules) > 1 else rules[0]
    )
    return hit if hit and (replay or hit[0] == len(bars) - 1) else None


def reject(message):
    return OrderResult(False, "REJECTED", message=message)


class ExecutionEngine:
    def __init__(
        self, ledger, adapters=None, limits=None, mode=ExecutionMode.DRY_RUN, clock=None, now=None
    ):
        self.ledger = ledger
        self.mode = ExecutionMode(mode)
        self.risk = RiskGuard(ledger, limits=limits, **({"clock": clock} if clock else {}))
        self.adapters = adapters or {}
        self.now = now or (lambda: datetime.now(IST))

    @property
    def live(self):
        return self.mode == ExecutionMode.LIVE

    def _adapter_for(self, broker):
        if self.live:
            return self.adapters[broker]
        return DryRunAdapter(
            name=broker,
            slip_bps=5 if broker == "zerodha" else 1,
            tick=0.05 if broker == "zerodha" else 0,
        )

    def _account(self, broker):
        if not self.live:
            return "paper"
        legacy = self.ledger.state("legacy_live")
        if legacy:
            raise RuntimeError(legacy)
        account = self._adapter_for(broker).account()
        if (
            broker == "zerodha"
            and self.risk.limits.require_static_ip_env
            and os.getenv("KITE_STATIC_IP_CONFIRMED") != "1"
        ):
            raise RuntimeError("Missing static IP confirmation")
        if not account:
            raise RuntimeError("Unverified broker account.")
        return account

    def _record(self, row, result):
        return apply_report(self.ledger, row, result, self.risk.limits.max_daily_loss)

    def _send(self, req, row):
        try:
            if self.live and self._account(req.broker) != row["account"]:
                result = reject("Account changed before submission.")
            elif (
                not row["exit_id"]
                and self.live
                and (
                    self.now().astimezone(IST).strftime("%H:%M") >= "15:15"
                    or (req.valid_until and self.now() >= datetime.fromisoformat(req.valid_until))
                )
            ):
                result = reject("Entry expired during preflight.")
            elif not row["exit_id"] and self.ledger.kill_switch_reason(self.mode):
                result = reject("Emergency stop before submission.")
            else:
                result = self._adapter_for(req.broker).place_order(req)
            if result.status == "ERROR":
                result = replace(result, status="UNKNOWN", accepted=False)
            if result.status == "SUBMITTED":
                result = replace(result, fill_price=None, filled_qty=0)
            self._record(row, result)
            if result.filled_qty and req.broker == "zerodha":
                result = replace(result, fees=self.ledger.order(req.idempotency_key)["fees"])
            return result
        except Exception as exc:
            # The committed intent remains recoverable even if the reply or DB write was lost.
            message = (
                f"Uncertain order {row['id']} ({type(exc).__name__}). Reconcile before retrying."
            )
            self.ledger.log_event("ERROR", "unconfirmed", message)
            return OrderResult(False, "UNKNOWN", message=message)

    def _rate_ok(self, broker):
        # The monotonic limiter alone cannot protect against independent CLI processes.
        return (
            self.ledger.one(
                """SELECT COUNT(*) FROM orders WHERE mode=? AND broker=? AND
                julianday(created_at)>julianday('now','-1 second')""",
                (self.mode, broker),
            )[0]
            < self.risk.limits.max_orders_per_sec
        )

    def submit_entry(self, req, trade_date=None):
        now = self.now().astimezone(IST)
        day = trade_date or str(now.date())
        if req.position_ticket is not None or req.broker not in ("zerodha", "vantage_mt5"):
            return reject("Invalid entry.")
        if req.broker == "zerodha" and req.contract_size != 1:
            return reject("NIFTY quantity is already expressed in units.")
        if self.live:
            if (
                day != str(now.date())
                or now.weekday() > 4
                or not "09:15" <= now.strftime("%H:%M") < "15:15"
                or req.exit_time_ist != "15:15"
            ):
                return reject("Outside intraday entry session.")
            if not (req.sl_price or req.sl_pct or req.sl_bps):
                return reject("Managed live entries require a stop.")
            if req.broker == "zerodha" and req.quantity > self.risk.limits.max_order_qty:
                return reject("Over size limit.")
        if req.valid_until is not None:
            try:
                stamp = datetime.fromisoformat(req.valid_until)
            except (TypeError, ValueError):
                return reject("Invalid signal deadline.")
            if stamp.tzinfo is None or now >= stamp:
                return reject("Stale signal.")
        if any(
            sum(v is not None for v in levels) > 1
            for levels in (
                (req.sl_price, req.sl_pct, req.sl_bps),
                (req.tp_price, req.tp_pct, req.tp_bps),
            )
        ):
            return reject("Use one unit per protective level.")
        for pct, bps in ((req.sl_pct, req.sl_bps), (req.tp_pct, req.tp_bps)):
            if (pct and pct >= 100) or (bps and bps >= 10000):
                return reject("Invalid risk distance.")
        ref = req.price or req.reference_price
        if ref:
            sl, tp = compute_sl_tp(req, ref)
            sign = 1 if req.side == "BUY" else -1
            if (sl and sign * (sl - ref) >= 0) or (tp and sign * (tp - ref) <= 0):
                return reject("Protective levels are on the wrong side.")
        if not ref and (req.sl_price or req.tp_price):
            return reject("Explicit protective prices require a reference.")
        try:
            account = self._account(req.broker)
            if self.live:
                if req.broker == "zerodha":
                    self._adapter_for(req.broker).validate_contract(req, day)
                if self.reconcile(req.broker):
                    return reject("Unresolved broker state. Check the monitor.")
        except Exception as exc:
            return reject(f"Broker preflight failed: {type(exc).__name__}")
        req = replace(req, tag="st" + uuid4().hex[:18])
        with self.ledger.atomic():
            decision = self.risk.check_entry(req, self.mode, trade_date=day)
            if not decision.allowed:
                self.ledger.log_event("WARNING", "risk_reject", decision.reason)
                return reject(decision.reason)
            if self.live and (
                not self._rate_ok(req.broker)
                or self.now().astimezone(IST).strftime("%H:%M") >= "15:15"
            ):
                return reject("Rate or entry window exceeded.")
            row = self.ledger.reserve(req, self.mode, day, account)
        return self._send(req, row)

    def _exit_request(self, pos, price, key):
        return OrderRequest(
            broker=pos.broker,
            symbol=pos.symbol,
            side="SELL" if pos.side == "BUY" else "BUY",
            quantity=pos.quantity,
            strategy_id=pos.strategy_id,
            idempotency_key=key,
            order_type="MARKET",
            reference_price=price,
            market_protection_pct=1.0 if pos.broker == "zerodha" else None,
            exchange="NFO" if pos.broker == "zerodha" else "MT5",
            position_ticket=pos.position_ticket,
            contract_size=pos.contract_size,
            tag="st" + uuid4().hex[:18],
        )

    def close_position(self, pos, exit_price, reason, idempotency_key=None, trade_date=None):
        if pos.mode != self.mode or pos.status != "OPEN":
            return reject("Position mode or status mismatch.")
        broker = pos.broker
        try:
            account = self._account(broker)
            if account != pos.account:
                return reject("Wrong account.")
            if self.live:
                if broker == "vantage_mt5" and not pos.position_ticket:
                    return reject("Missing MT5 ticket.")
                issues = self.reconcile(broker)
                if pos.symbol in issues or "*" in issues:
                    return reject("Cannot confirm broker exposure.")
        except Exception as exc:
            return reject(f"Exit verification failed: {type(exc).__name__}")
        req = self._exit_request(
            pos, exit_price, idempotency_key or f"exit:{pos.position_id}:{uuid4().hex}"
        )
        with self.ledger.atomic():
            if self.ledger.position(pos.position_id) != pos:
                return reject("Position has changed.")
            if any(r["symbol"] == pos.symbol for r in self.ledger.pending(broker, self.mode)):
                return reject("Resolve outstanding orders first.")
            decision = self.risk.check_exit(req)
            if not decision.allowed:
                return reject(decision.reason)
            if self.live and self.ledger.one(
                """SELECT 1 FROM orders WHERE exit_id=? AND
                    status IN ('REJECTED','CANCELLED') AND julianday(updated_at)>julianday('now','-15 seconds')""",
                (pos.position_id,),
            ):
                return reject("Recent exit declined. Verify at the broker before retry.")
            if self.live and not self._rate_ok(broker):
                return reject("Exit rate limit. Monitor will retry.")
            row = self.ledger.reserve(
                req, self.mode, trade_date or pos.trade_date, account, pos.position_id, reason
            )
        return self._send(req, row)

    def reconcile(self, broker):
        """Return blocked symbols. Never infer a fill just because a position disappeared."""
        if not self.live:
            return {}
        account = self._account(broker)
        adapter = self._adapter_for(broker)
        issues = {}
        for row in self.ledger.pending(broker, self.mode):
            if row["account"] != account:
                raise RuntimeError("Pending order belongs to another account")
            req = OrderRequest(**json.loads(row["request_json"]))
            try:
                update = adapter.order_status(req, row["broker_order_id"])
                if update is None:
                    issues[req.symbol] = "No unambiguous broker confirmation"
                else:
                    self._record(row, update)
            except Exception as exc:
                issues[req.symbol] = f"Order poll failed ({type(exc).__name__})"
        positions = self.ledger.list_open_positions(broker, self.mode)
        pending = self.ledger.pending(broker, self.mode)
        actual = adapter.get_positions()
        working = adapter.working_orders()
        if working - {r["broker_order_id"] for r in pending}:
            issues["*"] = "Unmanaged working orders"
        for row in pending:
            issues[row["symbol"]] = issues.get(row["symbol"], "Order awaiting settlement")
        for pos in positions:
            if pos.account != account:
                raise RuntimeError("Position belongs to another account")
            signed = pos.quantity if pos.side == "BUY" else -pos.quantity
            same = [p for p in actual if p["symbol"] == pos.symbol]
            if (
                len(same) == 1
                and same[0]["ticket"] == pos.position_ticket
                and abs(same[0]["qty"] - signed) < 1e-8
            ):
                continue
            if broker == "vantage_mt5" and not same and pos.symbol not in issues:
                result = adapter.native_exit(pos)
                if result:
                    with self.ledger.atomic():
                        if self.ledger.position(pos.position_id) == pos and not any(
                            r["symbol"] == pos.symbol
                            for r in self.ledger.pending(broker, self.mode)
                        ):
                            req = self._exit_request(
                                pos, result.fill_price, "native:" + pos.position_id
                            )
                            row = self.ledger.reserve(
                                req,
                                self.mode,
                                pos.trade_date,
                                account,
                                pos.position_id,
                                "broker_stop_or_target",
                            )
                            self._record(row, result)
                    continue
            issues[pos.symbol] = "Position quantity or ticket differs at broker"
        for item in actual:
            if item["symbol"] not in {p.symbol for p in positions}:
                issues[item["symbol"]] = "Unmanaged broker position"
        return issues
