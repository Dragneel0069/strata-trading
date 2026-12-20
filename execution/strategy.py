"""Opt-in, one first-signal trade per IST session, using completed M5 data."""

from datetime import datetime, timedelta
from math import isfinite
from urllib.parse import urlencode

from pydantic import BaseModel, ConfigDict, Field

from core.engine import Bar
from core.feeds import kite_get, kite_quote

from .brokers import contracts
from .engine import signal_from_bars
from .ledger import IST
from .models import OrderRequest


class Plan(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, frozen=True)
    market: str = Field(pattern=r"^[A-Za-z0-9_.-]{1,32}$")
    rules: list[str] = Field(min_length=1, max_length=3)
    required: int = Field(ge=1, le=3)
    size: float = Field(gt=0)
    stop_pct: float = Field(gt=0, lt=100)
    target_pct: float | None = Field(default=None, gt=0, lt=100)


class Strategy:
    def __init__(self, plan, broker):
        self.plan = plan
        self.broker = broker
        self.last = None
        if broker == "zerodha" and (plan.market != "NIFTY" or not plan.size.is_integer()):
            raise ValueError("Configure NIFTY and a whole number of lots.")
        if broker == "vantage_mt5" and plan.market == "NIFTY":
            raise ValueError("NIFTY requires Zerodha.")

    def _bars(self, adapter, start, boundary):
        if self.broker == "zerodha":
            token = int(kite_quote("NIFTY 50")["instrument_token"])
            params = urlencode(
                {
                    "from": start.strftime("%Y-%m-%d %H:%M:%S"),
                    "to": boundary.strftime("%Y-%m-%d %H:%M:%S"),
                }
            )
            data = kite_get(f"instruments/historical/{token}/5minute?{params}")["candles"]
            rows = [(datetime.fromisoformat(r[0]), *r[1:5]) for r in data]
        else:
            data = adapter.fetch_bars(self.plan.market, "M5", 85)
            rows = [
                (datetime.fromisoformat(r["timestamp"]), r["open"], r["high"], r["low"], r["close"])
                for r in data
            ]
        return [
            Bar(ts.astimezone(IST).isoformat(), *map(float, ohlc))
            for ts, *ohlc in rows
            if start <= ts < boundary
        ]

    def step(self, engine, now):
        plan = self.plan
        boundary = now.replace(minute=now.minute // 5 * 5, second=0, microsecond=0)
        if (
            now.weekday() > 4
            or not "09:20" <= boundary.strftime("%H:%M") <= "15:10"
            or (now - boundary).total_seconds() > 60
            or boundary == self.last
        ):
            return None
        adapter = engine.adapters[self.broker]
        day = str(now.date())
        key = f"session:{engine.mode}:{self.broker}:{plan.market}:{day}"
        if engine.ledger.has_idempotency_key(key):
            return None
        bars = self._bars(
            adapter, now.replace(hour=9, minute=15, second=0, microsecond=0), boundary
        )
        if not bars or datetime.fromisoformat(bars[-1].t) + timedelta(minutes=5) != boundary:
            raise ValueError("Latest completed candle missing")
        # MT5 symbol suffixes do not affect directional voting.
        market = "NIFTY" if self.broker == "zerodha" else "EURUSD"
        hit = signal_from_bars(bars, market, plan.rules, plan.required)
        self.last = boundary
        if hit is None:
            return None
        _, sign, _ = hit
        size = plan.size
        multiplier = 1
        if self.broker == "zerodha":
            strike = 50 * int((bars[-1].close + 25) / 50)
            kind = "CE" if sign > 0 else "PE"
            matches = [
                r
                for r in contracts(day)
                if r["name"] == "NIFTY"
                and r["expiry"] >= day
                and r["instrument_type"] == kind
                and float(r["strike"]) == strike
            ]
            contract = min(matches, key=lambda r: r["expiry"])
            symbol = contract["tradingsymbol"]
            size *= int(contract["lot_size"])
            side = "BUY"
            ref = adapter.quote(symbol)
        else:
            symbol = plan.market
            side = "BUY" if sign > 0 else "SELL"
            # Long entries pay ask. Short entries receive bid.
            ref = adapter.quote(symbol, "SELL" if sign > 0 else "BUY")
            info = adapter._client().symbol_info(symbol)
            multiplier = info.trade_contract_size
            if not engine.live and info.currency_profit != "USD":
                raise ValueError("Paper P&L requires USD-quoted symbols")
        if (
            not isfinite(ref)
            or ref <= 0
            or not 0 <= (engine.now() - boundary).total_seconds() <= 60
        ):
            raise ValueError("Entry quote or signal is stale")
        req = OrderRequest(
            self.broker,
            symbol,
            side,
            size,
            "+".join(plan.rules),
            key,
            order_type="MARKET",
            reference_price=ref,
            sl_pct=plan.stop_pct,
            tp_pct=plan.target_pct,
            market_protection_pct=1.0 if self.broker == "zerodha" else None,
            exchange="NFO" if self.broker == "zerodha" else "MT5",
            contract_size=multiplier,
            valid_until=(boundary + timedelta(minutes=1)).isoformat(),
        )
        return engine.submit_entry(req)
