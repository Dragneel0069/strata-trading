"""Opt-in, one first-signal trade per IST session, using completed M5 data."""

from datetime import datetime, timedelta
from math import isfinite
from urllib.parse import urlencode

from core.engine import Bar
from core.feeds import kite_get, kite_quote
from core.plans import Plan as Plan

from .brokers import contracts, entry_spread
from .engine import signal_from_bars
from .ledger import IST
from .models import OrderRequest


def select_option(rows, day, close, sign, plan):
    """Choose expiry first, then the listed ATM strike. Positive offsets move OTM."""
    if sign not in (-1, 1) or not isfinite(close) or close <= 0:
        raise ValueError("Invalid option signal.")
    kind = "CE" if sign > 0 else "PE"
    valid = [
        r
        for r in rows
        if r["name"] == "NIFTY"
        and r.get("exchange", "NFO") == "NFO"
        and r["instrument_type"] in ("CE", "PE")
        and r["expiry"] >= day
        and not (plan.skip_zero_dte and r["expiry"] == day)
    ]
    expiries = sorted({r["expiry"] for r in valid})
    rank = 1 if plan.expiry == "next" else 0
    if len(expiries) <= rank:
        raise ValueError("Requested NIFTY expiry unavailable.")
    chain = [r for r in valid if r["expiry"] == expiries[rank]]
    # Match the archive's 50-point grid and round half up. A gap in the chain
    # must not silently move an order one extra strike or change the ATM tie.
    atm = 50 * int((close + 25) / 50)
    if not any(float(r["strike"]) == atm for r in chain):
        raise ValueError("Missing at-the-money NIFTY strike.")
    target = atm + sign * plan.strike_offset * 50
    matches = [r for r in chain if r["instrument_type"] == kind and float(r["strike"]) == target]
    if (
        len(matches) != 1
        or int(matches[0]["lot_size"]) <= 0
        or not matches[0]["tradingsymbol"].startswith("NIFTY")
        or not matches[0]["tradingsymbol"].endswith(kind)
    ):
        raise ValueError("Missing or ambiguous NIFTY option.")
    return matches[0]


class Strategy:
    def __init__(self, plan, broker):
        self.plan = plan
        self.broker = broker
        self.last = None
        self.decision = None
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
        self.decision = None
        if plan.paper_only and engine.live:
            raise ValueError("Paper plans cannot submit live orders.")
        boundary = now.replace(minute=now.minute // 5 * 5, second=0, microsecond=0)
        if (
            now.weekday() > 4
            or not "09:20" <= boundary.strftime("%H:%M") <= "15:10"
            or (now - boundary).total_seconds() >= 60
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
        hit = signal_from_bars(
            bars,
            market,
            plan.rules,
            plan.required,
            plan.first_entry,
            plan.last_entry,
            parameters=plan.parameters,
        )
        self.last = boundary
        if hit is None:
            return None
        _, sign, votes = hit
        self.decision = {
            "market": plan.market,
            "signal": bars[-1].t,
            "boundary": boundary.isoformat(),
            "votes": votes,
            "rules": plan.rules,
            "direction": sign,
            "close": bars[-1].close,
            "mode": engine.mode.value,
            "key": key,
        }
        engine.ledger.log_event("INFO", "signal", "Completed candle", self.decision)
        size = plan.size
        multiplier = 1
        if self.broker == "zerodha":
            contract = select_option(contracts(day), day, bars[-1].close, sign, plan)
            symbol = contract["tradingsymbol"]
            size *= int(contract["lot_size"])
            side = "BUY"
            self.decision.update(
                expiry=contract["expiry"],
                strike=contract["strike"],
                option=contract["instrument_type"],
                symbol=symbol,
                quantity=size,
            )
            bid, ask = adapter.book(symbol)
            ref = ask
            if plan.max_premium is not None and ref > plan.max_premium:
                raise ValueError("Premium exceeds the per-unit cap.")
        else:
            symbol = plan.market
            side = "BUY" if sign > 0 else "SELL"
            bid, ask = adapter.book(symbol)
            ref = ask if sign > 0 else bid
            info = adapter._client().symbol_info(symbol)
            multiplier = info.trade_contract_size
            if not engine.live and info.currency_profit != "USD" and not symbol.startswith("USD"):
                raise ValueError("Paper P&L requires a USD pair.")
        self.decision.update(bid=bid, ask=ask)
        spread = entry_spread(bid, ask, plan.max_spread_pct)
        self.decision.update(spread_pct=round(spread, 6))
        if not 0 <= (engine.now() - boundary).total_seconds() < 60:
            raise ValueError("Entry quote or signal is stale")
        req = OrderRequest(
            self.broker,
            symbol,
            side,
            size,
            "+".join(plan.rules),
            key,
            order_type="LIMIT" if plan.max_premium else "MARKET",
            price=ask if plan.max_premium else None,
            reference_price=ref,
            max_spread_pct=plan.max_spread_pct,
            sl_pct=plan.stop_pct,
            tp_pct=plan.target_pct,
            market_protection_pct=1.0 if self.broker == "zerodha" else None,
            exchange="NFO" if self.broker == "zerodha" else "MT5",
            contract_size=multiplier,
            valid_until=(boundary + timedelta(minutes=1)).isoformat(),
        )
        engine.ledger.log_event("INFO", "selection", "Eligible instrument", self.decision)
        return engine.submit_entry(req)
