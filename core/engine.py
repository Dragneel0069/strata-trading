"""One deterministic long/flat simulator for historical observations."""

from collections import Counter, deque
from dataclasses import dataclass
from datetime import date
from math import floor, isfinite
from typing import Literal

from nautilus_trader.indicators import ExponentialMovingAverage, RelativeStrengthIndex
from pydantic import ConfigDict, Field, model_validator

from .strategies import PRICE_STRATEGIES, PriceStrategy, QuantParameters, QuantSignal

MAX_ROWS = 50000


class Settings(QuantParameters):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    market: Literal["NSE", "Crypto", "Forex", "NIFTY"] = "NSE"
    symbol: str = Field("RELIANCE", pattern=r"^[A-Za-z0-9_&./#+-]{1,30}$")
    source: Literal["public", "csv", "kite", "mt5", "sample", "nse_chart"] = "public"
    interval: Literal["1d", "1h", "15m", "5m", "1m", "tick"] = "1d"
    start: date = date(2025, 1, 1)
    end: date = date(2025, 12, 31)
    strategy: PriceStrategy | Literal["delta", "book"] = "ema"
    fast: int = Field(9, ge=2, le=499)
    slow: int = Field(21, ge=3, le=500)
    period: int = Field(14, ge=2, le=500)
    lower: float = Field(30, ge=1, le=99)
    upper: float = Field(65, ge=1, le=99)
    window: int = Field(5, ge=1, le=500)
    threshold: float = Field(5, gt=0, le=100)
    capital: float = Field(100000, ge=1, le=1e10)
    allocation: float = Field(95, gt=0, le=100)
    fee: float = Field(5, ge=0, le=500)
    slip: float = Field(2, ge=0, le=500)
    stop: float = Field(0, ge=0, le=100)
    loss_limit: float = Field(20, gt=0, le=100)

    expiry: date | None = None
    strike: int = Field(25650, ge=1, le=1000000)
    selection: Literal["atm", "fixed"] = "fixed"
    direction: Literal["both", "CE", "PE"] = "both"
    lots: int = Field(1, ge=1, le=1000)
    lot_size: int = Field(65, ge=1, le=10000)
    tick_size: float = Field(0.05, gt=0, le=1)
    square_off: str = Field("15:15", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    target: float = Field(0, ge=0, le=10000)
    cost_model: Literal["zerodha", "bps"] = "zerodha"

    @model_validator(mode="after")
    def check(self):
        if self.start > self.end:
            raise ValueError("Choose an end date on or after the start date.")
        if not date(1970, 1, 1) <= self.start <= self.end <= date(2100, 1, 1):
            raise ValueError("Use dates between 1970 and 2100.")
        if self.strategy == "ema" and self.fast >= self.slow:
            raise ValueError("Fast EMA must be shorter than slow EMA.")
        if self.strategy == "macd" and self.macd_fast >= self.macd_slow:
            raise ValueError("MACD fast period must be shorter than its slow period.")
        if self.strategy == "orb":
            if self.market != "NIFTY":
                raise ValueError("Opening range is available for intraday NIFTY options.")
            minutes = int(self.square_off[:2]) * 60 + int(self.square_off[3:]) - 555
            step = 0 if self.interval == "tick" else int(self.interval[:-1])
            if self.opening_minutes + step >= minutes:
                raise ValueError("Allow time for a breakout and a fill before the intraday exit.")
        if self.strategy == "rsi" and self.lower >= self.upper:
            raise ValueError("RSI entry must be below RSI exit.")
        if self.market == "NIFTY":
            if self.symbol != "NIFTY" or self.expiry is None:
                raise ValueError("Select a NIFTY 50 option expiry.")
            if self.end > self.expiry:
                raise ValueError("Set the last session on or before the contract expiry.")
            if self.interval not in ("1m", "5m", "15m", "tick"):
                raise ValueError("Use intraday observations for NIFTY options.")
            if self.strategy not in PRICE_STRATEGIES:
                raise ValueError(
                    "Select a price strategy. NIFTY 50 is an index without a traded order book."
                )
            if not "09:16" <= self.square_off <= "15:29":
                raise ValueError("Set the exit between 09:16 and 15:29 IST.")
            if self.source == "kite" and self.selection != "fixed":
                raise ValueError("Choose an explicit strike for the Kite call and put pair.")
            if self.source not in ("nse_chart", "sample", "csv", "kite"):
                raise ValueError("Select an option data source.")
        return self

    @property
    def warmup(self):
        if self.strategy in ("ema", "rsi", "delta", "book"):
            return {"ema": self.slow, "rsi": self.period}.get(self.strategy, self.window)
        return self.quant_warmup


@dataclass(frozen=True, slots=True)
class Bar:
    # t is ISO-8601. Prices and sizes refer to the start of a bar or one book snapshot.
    t: str
    open: float
    high: float
    low: float
    close: float
    volume: float = 0
    buy: float | None = None
    bid: float | None = None
    ask: float | None = None
    bid_size: float | None = None
    ask_size: float | None = None

    def __post_init__(self):
        if not all(
            isfinite(x) and 1e-9 <= x <= 1e12 for x in (self.open, self.high, self.low, self.close)
        ):
            raise ValueError("Prices must be positive and finite.")
        if not self.low <= min(self.open, self.close) <= max(self.open, self.close) <= self.high:
            raise ValueError("High or low is inconsistent with open and close.")
        if not 0 <= self.volume <= 1e20 or (
            self.buy is not None and not 0 <= self.buy <= self.volume
        ):
            raise ValueError("Check volume and taker buy volume.")
        depth = (self.bid, self.ask, self.bid_size, self.ask_size)
        if any(x is not None for x in depth):
            if self.bid is None or self.ask is None or not (1e-9 <= self.bid <= self.ask <= 1e12):
                raise ValueError("Provide valid bid and ask prices.")
            if depth[2:] != (None, None) and (
                None in depth or not (0 < self.bid_size <= 1e20 and 0 < self.ask_size <= 1e20)
            ):
                raise ValueError("Provide valid bid, ask and positive sizes on both sides.")

    @classmethod
    def quote(cls, t, bid, ask, bid_size, ask_size):
        mid = (bid + ask) / 2
        return cls(t, mid, mid, mid, mid, bid=bid, ask=ask, bid_size=bid_size, ask_size=ask_size)


class Signals:
    def __init__(self, cfg):
        self.cfg = cfg
        self.quant = (
            QuantSignal(cfg) if cfg.strategy not in ("ema", "rsi", "delta", "book") else None
        )
        self.value = None
        if self.quant:
            return
        self.fast = ExponentialMovingAverage(cfg.fast)
        self.slow = ExponentialMovingAverage(cfg.slow)
        self.rsi = RelativeStrengthIndex(cfg.period)
        self.flow = deque(maxlen=cfg.window)

    def exit_reason(self, side):
        return self.quant.exit_reason(side) if self.quant else None

    def update(self, bar):
        """Return a bullish, bearish or neutral vote. A neutral vote may carry a flat exit."""
        if self.quant:
            vote = self.quant.update(bar)
            self.value = self.quant.value
            return vote
        c = self.cfg
        if c.strategy == "ema":
            self.fast.update_raw(bar.close)
            self.slow.update_raw(bar.close)
            if not self.slow.initialized:
                return 0
            self.value = (self.fast.value / self.slow.value - 1) * 100
            return 1 if self.value > 0 else -1
        if c.strategy == "rsi":
            self.rsi.update_raw(bar.close)
            if not self.rsi.initialized:
                return 0
            self.value = self.rsi.value * 100
            return 1 if self.value <= c.lower else -1 if self.value >= c.upper else 0
        if c.strategy == "delta":
            if bar.buy is None:
                raise ValueError(
                    "Volume delta requires taker buy volume. Choose Binance crypto bars or a CSV with buy_volume and volume."
                )
            self.flow.append((2 * bar.buy - bar.volume, bar.volume))
        else:
            if bar.bid_size is None:
                raise ValueError(
                    "Book imbalance needs snapshots with bid, ask, bid_size and ask_size."
                )
            self.flow.append((bar.bid_size - bar.ask_size, bar.bid_size + bar.ask_size))
        if len(self.flow) < c.window:
            return 0
        total = sum(v for _, v in self.flow)
        self.value = 100 * sum(d for d, _ in self.flow) / total if total else 0
        return 1 if self.value >= c.threshold else -1 if self.value <= -c.threshold else 0


class Simulation:
    def __init__(self, cfg):
        self.cfg = cfg
        self.signals = Signals(cfg)
        self.cash = self.peak = self.equity = cfg.capital
        self.drawdown = self.fees = self.gains = self.losses = 0.0
        self.wins = self.exposed = 0
        self.position = self.pending = None
        self.halted = False
        self.trades, self.events, self.curve = [], [], []
        self.first_price = None

    def _fill(self, bar, action, reason):
        c = self.cfg
        price = (bar.ask or bar.open) if action == "Buy" else (bar.bid or bar.open)
        price *= (1 + c.slip / 10000) if action == "Buy" else (1 - c.slip / 10000)
        rate = c.fee / 10000
        if action == "Buy":
            scale = 1e8 if c.market == "Crypto" else 1
            qty = floor((self.cash * c.allocation / 100) / (price * (1 + rate)) * scale) / scale
            if qty <= 0:
                self.events.append(
                    dict(
                        t=bar.t,
                        side="Skip",
                        price=price,
                        qty=0,
                        fee=0,
                        reason="Insufficient capital",
                    )
                )
                return
            fee = price * qty * rate
            self.cash -= price * qty + fee
            self.position = dict(entry=bar.t, buy=price, qty=qty, entry_fee=fee)
        else:
            p = self.position
            qty = p["qty"]
            fee = price * qty * rate
            self.cash += price * qty - fee
            cost = p["buy"] * qty + p["entry_fee"]
            net = price * qty - fee - cost
            self.trades.append(
                dict(
                    **p,
                    exit=bar.t,
                    sell=price,
                    fee=p["entry_fee"] + fee,
                    pnl=net,
                    pct=100 * net / cost,
                    reason=reason,
                )
            )
            self.wins += int(net > 0)
            self.gains += max(net, 0)
            self.losses += max(-net, 0)
            self.position = None
        self.fees += fee
        self.events.append(dict(t=bar.t, side=action, price=price, qty=qty, fee=fee, reason=reason))

    def advance(self, bar: Bar, *, final=False):
        # No current close or current signal is used for an opening fill.
        c = self.cfg
        if self.first_price is None:
            self.first_price = bar.open
        if self.pending:
            self._fill(bar, *self.pending)
            self.pending = None
        vote = self.signals.update(bar)
        self.exposed += int(bool(self.position))
        if final and self.position:
            # Pre-scheduled end-of-test liquidation at the final close.
            exit_bar = bar if bar.bid else Bar(bar.t, bar.close, bar.close, bar.close, bar.close)
            self._fill(exit_bar, "Sell", "End of replay")
        self.equity = self.cash + (
            self.position["qty"] * (bar.bid or bar.close) if self.position else 0
        )
        self.peak = max(self.peak, self.equity)
        dd = (self.equity / self.peak - 1) * 100
        self.drawdown = min(self.drawdown, dd)
        if dd <= -c.loss_limit + 1e-10:
            self.halted = True
        if not final:
            if self.position:
                if self.halted:
                    self.pending = ("Sell", "Drawdown limit")
                elif c.stop and bar.close <= self.position["buy"] * (1 - c.stop / 100):
                    self.pending = ("Sell", "Stop loss")
                elif vote < 0:
                    self.pending = ("Sell", "Strategy")
                elif vote == 0 and (reason := self.signals.exit_reason(1)):
                    self.pending = ("Sell", reason)
            elif vote > 0 and not self.halted:
                self.pending = ("Buy", "Strategy")
        self.curve.append(
            [
                bar.t,
                self.equity,
                c.capital * bar.close / self.first_price,
                dd,
                bar.open,
                bar.high,
                bar.low,
                bar.close,
                self.signals.value,
            ]
        )

    def result(self):
        n = len(self.trades)
        return dict(
            config=self.cfg.model_dump(mode="json"),
            signal_ready=self.signals.value is not None,
            warmup=self.cfg.warmup,
            curve=self.curve,
            trades=self.trades,
            events=self.events,
            position=self.position,
            pending=self.pending,
            halted=self.halted,
            stats=dict(
                equity=self.equity,
                cash=self.cash,
                pnl=self.equity - self.cfg.capital,
                pct=(self.equity / self.cfg.capital - 1) * 100,
                wins=self.wins,
                drawdown=self.drawdown,
                win_rate=100 * self.wins / n if n else None,
                fees=self.fees,
                factor=self.gains / self.losses if self.losses else None,
                exposure=100 * self.exposed / len(self.curve) if self.curve else 0,
            ),
        )


def make_simulation(cfg):
    if cfg.market == "NIFTY":
        from .nifty import NiftySimulation

        return NiftySimulation(cfg)
    return Simulation(cfg)


def validate_replay(cfg, bars):
    if cfg.market == "NIFTY":
        counts = Counter(r.t[:10] for r in bars)
        if max(counts.values(), default=0) <= cfg.warmup:
            raise ValueError(
                f"Need at least {cfg.warmup + 1} observations in a session. Reduce the lookback or choose a shorter timeframe."
            )
        if cfg.strategy == "orb":
            first = {}
            for row in bars:
                first.setdefault(row.t[:10], row.t[11:16])
            if any(t != "09:15" for t in first.values()):
                raise ValueError("Opening range requires each session to start at 09:15 IST.")
    if len(bars) < cfg.warmup + 1:
        raise ValueError(
            f"Need at least {cfg.warmup + 1} observations for this strategy. Found {len(bars)}."
        )


def simulate(cfg, bars):
    validate_replay(cfg, bars)
    sim = make_simulation(cfg)
    for idx, bar in enumerate(bars):
        sim.advance(bar, final=idx == len(bars) - 1)
    return sim.result()
