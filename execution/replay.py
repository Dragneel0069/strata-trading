"""Isolated paper rehearsal. Only the new open and completed M5 bars are observable."""

from datetime import date, datetime
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator

from core.plans import Plan
from core.quant import Market, history, premiums
from core.walkforward import (
    option_archive,
    resolve_sl_tp_directional,
    resolve_sl_tp_long,
    spot_gold_sessions,
)

from .engine import ExecutionEngine, signal_from_bars
from .ledger import TradeLedger
from .models import OrderRequest, RiskLimits


def sessions(market):
    if market == "XAUUSD":
        return spot_gold_sessions()
    return history()[market]


class Rehearsal(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    plan: Plan
    day: date
    loss_limit: float = Field(gt=0, le=1e9)
    spread_pct: float = Field(default=0, ge=0, lt=100)
    contract_size: float | None = Field(default=None, gt=0, le=1e8)

    @model_validator(mode="after")
    def validate_plan(self):
        from typing import get_args

        p = self.plan
        if not p.paper_only or p.market not in get_args(Market):
            raise ValueError("Use a paper-only plan for a Quant Lab market.")
        if p.strike_offset or p.expiry != "nearest" or p.skip_zero_dte:
            raise ValueError("The archive supports nearest-expiry ATM options only.")
        if p.max_spread_pct is not None and not self.spread_pct:
            raise ValueError("Enter an assumed spread to test the plan's spread cap.")
        if p.market != "NIFTY" and not self.contract_size:
            raise ValueError("Specify underlying units per MT5 lot.")
        if p.size > (3 if p.market == "NIFTY" else 195):
            raise ValueError("Rehearsal size exceeds the supported lot limit.")
        return self


class Advance(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: str
    cursor: int = Field(ge=0, le=72)
    action: Literal["step", "event", "finish", "flatten"]


class PaperReplay:
    def __init__(self, config):
        self.config = config
        self.plan = p = config.plan
        self.day = d = str(config.day)
        series = sessions(p.market)
        if d not in series:
            raise ValueError("No complete historical session on that date.")
        self.bars = series[d] if p.market == "XAUUSD" else series[d][0]
        self.option = p.market == "NIFTY"
        self.token = uuid4().hex
        self.cursor = 0
        self.events = []
        self.curve = []
        self.seen = False
        self.contract = None
        self.pos = None
        self.mark = None
        self.state = "Waiting"
        self.db = TradeLedger(":memory:")
        self.engine = ExecutionEngine(
            self.db,
            limits=RiskLimits(
                max_daily_loss=config.loss_limit, max_order_qty=225 if self.option else 195
            ),
            now=lambda: datetime.fromisoformat(self.bars[self.cursor].t),
        )
        self.log("Ready", p.market + " · opening observation")
        self.point()

    def log(self, event, detail, price=None, qty=None, at=None):
        self.events.append(
            dict(time=at or self.hm, event=event, detail=detail, price=price, quantity=qty)
        )

    @property
    def hm(self):
        return self.bars[self.cursor].t[11:16]

    def skip(self, reason):
        self.state = "Skipped"
        self.log("Skipped", reason)

    def enter(self, sign, votes):
        p = self.plan
        self.seen = True
        self.log(
            "Signal",
            ("Bullish" if sign > 0 else "Bearish")
            + " · "
            + ", ".join(f"{k} {v:+d}" for k, v in zip(p.rules, votes)),
        )
        if p.max_spread_pct and self.config.spread_pct > p.max_spread_pct:
            return self.skip("Assumed spread exceeds cap")
        size = p.size
        self.sign = 1 if self.option else sign
        raw = self.bars[self.cursor].open
        symbol = p.market
        if self.option:
            side = "CE" if sign > 0 else "PE"
            q = premiums().get((self.day, self.hm, side, False))
            if not q or not q["in_open"]:
                return self.skip("No archived entry premium")
            strike = int(q["strike"])
            if strike != 50 * int((self.bars[self.cursor - 1].close + 25) / 50):
                return self.skip("Strike mismatch")
            key = (self.day, q["expiry"], strike, side)
            book, ids = option_archive()
            self.contract = book.get(key)
            if (
                not self.contract
                or ids.get(key) != (q["token"], int(q["lot"]))
                or self.hm not in self.contract
            ):
                return self.skip("Missing or mismatched option candles")
            raw = float(q["in_open"])
            if self.contract[self.hm][0] != raw:
                return self.skip("Inconsistent premium")
            symbol = "NIFTY" + q["expiry"].replace("-", "") + str(strike) + side
            self.log("Contract", f"{strike} {side} · expires {q['expiry']}", raw, int(q["lot"]))
            size *= int(q["lot"])
        ref = raw * (1 + self.sign * self.config.spread_pct / 200)
        if p.max_premium and ref > p.max_premium:
            return self.skip("Premium exceeds cap")
        limit = bool(p.max_premium)
        req = OrderRequest(
            "zerodha" if self.option else "vantage_mt5",
            symbol,
            "BUY" if self.sign > 0 else "SELL",
            size,
            "+".join(p.rules),
            self.token,
            order_type="LIMIT" if limit else "MARKET",
            price=ref if limit else None,
            reference_price=ref,
            market_protection_pct=1 if self.option else None,
            sl_pct=p.stop_pct,
            tp_pct=p.target_pct,
            exchange="NFO" if self.option else "MT5",
            contract_size=1 if self.option else self.config.contract_size,
        )
        result = self.engine.submit_entry(req)
        if not result.accepted:
            return self.skip(result.message)
        self.pos = self.db.list_open_positions()[0]
        self.entry_qty = size
        self.state = "Open"
        self.mark = self.executable(raw)
        self.log("Entry", req.side + " · " + symbol, result.fill_price, size)

    def executable(self, price):
        return price * (1 - self.sign * self.config.spread_pct / 200)

    def net(self):
        pos = self.pos
        if self.state in {"Incomplete", "Skipped", "No signal"}:
            return None
        if not pos:
            return 0
        if pos.status == "CLOSED":
            return round(pos.realized_pnl, 2)
        conversion = self.mark if self.plan.market.startswith("USD") else 1
        return round(
            pos.realized_pnl
            + self.sign
            * (self.mark - pos.entry_price)
            * pos.quantity
            * pos.contract_size
            / conversion,
            2,
        )

    def close(self, reason, price, at):
        result = self.engine.close_position(self.pos, price, reason)
        if not result.accepted:
            raise ValueError("Paper exit failed. Restart this isolated replay.")
        self.state = "Closed"
        self.pos = self.db.position(self.pos.position_id)
        self.mark = result.fill_price
        self.log("Exit", reason, result.fill_price, result.filled_qty, at=at)

    def manage(self):
        prev = self.bars[self.cursor - 1]
        at = prev.t[11:16]
        p = self.plan
        if self.option:
            if at not in self.contract or self.hm not in self.contract:
                self.state = "Incomplete"
                self.mark = None
                self.log("Data gap", "No price for this contract. Outcome excluded.")
                return
            row = self.contract[at]
            current = self.contract[self.hm][0]
        else:
            row = (prev.open, prev.high, prev.low, prev.close)
            current = self.bars[self.cursor].open
        self.mark = self.executable(current)
        candle = (at, *[self.executable(v) for v in row])
        end = (self.hm, self.mark, self.mark, self.mark, self.mark)
        if self.option:
            when, price, reason = resolve_sl_tp_long(
                [candle, end], self.pos.entry_price, p.stop_pct, p.target_pct, exit_time=self.hm
            )
        else:
            when, price, reason = resolve_sl_tp_directional(
                [candle[:4], end[:4]],
                self.sign,
                self.pos.entry_price,
                p.stop_pct * 100,
                (p.target_pct or 0) * 100,
                exit_time=self.hm,
            )
        if reason != "time" or self.cursor == 72:
            return self.close(
                {"sl": "Stop loss", "tp": "Target", "time": "15:15 exit"}[reason], price, when
            )
        if self.sign * (self.mark - self.pos.sl_price) <= 0:
            self.close("Stop loss", self.mark, self.hm)
        elif self.pos.tp_price and self.sign * (self.mark - self.pos.tp_price) >= 0:
            self.close("Target", self.mark, self.hm)

    def point(self):
        self.curve.append(dict(time=self.hm, open=self.bars[self.cursor].open, net=self.net()))

    def tick(self):
        self.cursor += 1
        p = self.plan
        if self.state == "Open":
            self.manage()
        elif not self.seen and p.first_entry <= self.hm <= p.last_entry:
            hit = signal_from_bars(
                self.bars[: self.cursor],
                p.market,
                p.rules,
                p.required,
                p.first_entry,
                p.last_entry,
                parameters=p.parameters,
            )
            if hit:
                self.enter(hit[1], hit[2])
        if self.state == "Open" and self.net() <= -self.config.loss_limit:
            self.close("Loss limit", self.mark, self.hm)
        if self.cursor == 72 and not self.seen:
            self.state = "No signal"
            self.log("End", "15:15 · no qualifying signal")
        self.point()

    def advance(self, request):
        if request.token != self.token or request.cursor != self.cursor:
            raise ValueError("The replay has moved. Reload for the current state.")
        if request.action == "flatten":
            if self.state != "Open":
                raise ValueError("No open paper position.")
            self.close("Manual exit", self.mark, self.hm)
            self.curve[-1]["net"] = self.net()
            self.token = uuid4().hex
        else:
            before = len(self.events)
            while self.cursor < 72 and self.state != "Incomplete":
                self.tick()
                if request.action == "step" or (
                    request.action == "event" and before < len(self.events)
                ):
                    break
        return self.snapshot()

    def snapshot(self):
        return dict(
            token=self.token,
            cursor=self.cursor,
            config=self.config.model_dump(mode="json"),
            state=self.state,
            done=self.cursor == 72 or self.state == "Incomplete",
            events=list(self.events),
            curve=[point.copy() for point in self.curve],
            position=None
            if not self.pos
            else dict(
                symbol=self.pos.symbol,
                side=self.pos.side,
                size=self.entry_qty,
                entry=self.pos.entry_price,
                stop=self.pos.sl_price,
                target=self.pos.tp_price,
                mark=self.mark,
                exit=self.pos.exit_price,
                fees=round(sum(o["fees"] for o in self.db.recent_orders()), 2),
            ),
        )
