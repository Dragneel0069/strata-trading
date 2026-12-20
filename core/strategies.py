"""Streaming rules use completed observations only. All thresholds are symmetric."""

from collections import deque
from math import fsum, log, sqrt
from typing import Literal, get_args

from nautilus_trader.indicators import ExponentialMovingAverage
from pydantic import BaseModel, Field

PriceStrategy = Literal[
    "ema",
    "rsi",
    "orb",
    "channel",
    "macd",
    "supertrend",
    "bollinger",
    "roc",
    "regression",
    "cusum",
    "efficiency",
    "keltner",
]
PRICE_STRATEGIES = get_args(PriceStrategy)


def signed(x):
    return (x > 0) - (x < 0)


def dispersion(values):
    mean = fsum(values) / len(values)
    return mean, sqrt(fsum((x - mean) ** 2 for x in values) / len(values))


class QuantParameters(BaseModel):
    er_period: int = Field(10, ge=2, le=250)
    er_threshold: float = Field(0.45, gt=0, le=1)
    kc_period: int = Field(15, ge=2, le=250)
    kc_width: float = Field(1.5, ge=0.1, le=10)
    opening_minutes: int = Field(15, ge=15, le=120, multiple_of=15)
    opening_buffer: float = Field(0, ge=0, le=500)
    channel_period: int = Field(10, ge=2, le=250)
    channel_buffer: float = Field(0, ge=0, le=500)
    macd_fast: int = Field(6, ge=2, le=249)
    macd_slow: int = Field(13, ge=3, le=250)
    macd_signal: int = Field(5, ge=2, le=100)
    atr_period: int = Field(10, ge=2, le=250)
    atr_factor: float = Field(2, ge=0.1, le=20)
    band_period: int = Field(14, ge=3, le=250)
    band_width: float = Field(1.8, ge=0.1, le=10)
    roc_period: int = Field(5, ge=1, le=250)
    roc_percent: float = Field(0.15, gt=0, le=100)
    regression_period: int = Field(12, ge=3, le=250)
    min_r2: float = Field(0.55, gt=0, le=1)
    vol_period: int = Field(10, ge=3, le=250)
    cusum_limit: float = Field(3, ge=0.1, le=50)
    cusum_drift: float = Field(0.25, ge=0, le=5)

    @property
    def quant_warmup(self):
        # First observation at which the selected rule can produce a decision.
        if self.strategy == "orb":
            if self.interval == "tick":
                return 2
            return self.opening_minutes // int(self.interval[:-1]) + 1
        return {
            "efficiency": self.er_period + 1,
            "keltner": self.kc_period,
            "macd": self.macd_slow + self.macd_signal - 1,
            "supertrend": self.atr_period,
            "channel": self.channel_period + 1,
            "bollinger": self.band_period,
            "roc": self.roc_period + 1,
            "regression": self.regression_period,
            "cusum": self.vol_period + 2,
        }[self.strategy]


class QuantSignal:
    """A positive decision means bullish, a negative one bearish. Zero can hold or exit."""

    def __init__(self, cfg):
        self.cfg = cfg
        self.value = None
        self._rule = getattr(self, cfg.strategy)
        self.previous = None
        if cfg.strategy == "macd":
            self.fast = ExponentialMovingAverage(cfg.macd_fast)
            self.slow = ExponentialMovingAverage(cfg.macd_slow)
            self.signal = ExponentialMovingAverage(cfg.macd_signal)
        elif cfg.strategy == "keltner":
            self.center = ExponentialMovingAverage(cfg.kc_period)
            self.atr = None
            self.seed = []
        elif cfg.strategy == "orb":
            self.range_top = self.range_base = None
            self.opening_bars = 0
        elif cfg.strategy == "supertrend":
            self.atr = None
            self.upper = self.lower = None
            self.trend = 0
            self.seed = []
        else:
            size = {
                "efficiency": cfg.er_period + 1,
                "bollinger": cfg.band_period,
                "channel": cfg.channel_period,
                "roc": cfg.roc_period,
                "regression": cfg.regression_period,
                "cusum": cfg.vol_period,
            }[cfg.strategy]
            self.window = deque(maxlen=size)
            self.up = self.down = 0.0

    def update(self, bar):
        result = self._rule(bar)
        self.previous = bar.close
        return result

    def exit_reason(self, side):
        """Called only without a new directional signal. Side is 1 for long/CE, -1 for PE."""
        if self.value is None:
            return None
        if self.cfg.strategy == "bollinger" and side * self.value >= 0:
            return "Return to mean"
        if self.cfg.strategy in ("channel", "orb") and side * self.value <= 0:
            return "Range midpoint"
        if self.cfg.strategy == "efficiency" and side * self.value <= 0:
            return "Direction reversed"
        if self.cfg.strategy == "keltner" and side * self.value <= 0:
            return "Channel center"
        if self.cfg.strategy == "roc" and side * self.value <= 0:
            return "Momentum faded"
        if self.cfg.strategy == "regression" and side * self.value <= 0:
            return "Slope reversal"
        return None

    def _breakout(self, last, high, low, buffer):
        self.value = (last / ((high + low) / 2) - 1) * 100
        if last > high * (1 + buffer / 10000):
            return 1
        if last < low * (1 - buffer / 10000):
            return -1
        return 0

    def orb(self, bar):
        # NIFTY frame timestamps label start of each bar in IST.
        minute = int(bar.t[11:13]) * 60 + int(bar.t[14:16]) - (9 * 60 + 15)
        if self.range_top is None and minute != 0:
            raise ValueError(
                "Opening range needs observations starting at 09:15 IST. Use a complete session."
            )
        if self.cfg.interval != "tick" and self.value is None:
            width = int(self.cfg.interval[:-1])
            if self.opening_bars * width != min(minute, self.cfg.opening_minutes):
                raise ValueError("Missing NIFTY candles within the opening range.")
        if minute < self.cfg.opening_minutes:
            self.opening_bars += 1
            high, low = bar.high or bar.close, bar.low or bar.close
            self.range_top = max(high, self.range_top or high)
            self.range_base = min(low, self.range_base or low)
            return 0
        return self._breakout(bar.close, self.range_top, self.range_base, self.cfg.opening_buffer)

    def channel(self, bar):
        # Exclude the decision bar from both bounds.
        result = 0
        if len(self.window) == self.window.maxlen:
            result = self._breakout(
                bar.close,
                max(v[0] for v in self.window),
                min(v[1] for v in self.window),
                self.cfg.channel_buffer,
            )
        self.window.append((bar.high or bar.close, bar.low or bar.close))
        return result

    def macd(self, bar):
        self.fast.update_raw(bar.close)
        self.slow.update_raw(bar.close)
        if not self.slow.initialized:
            return 0
        line = self.fast.value - self.slow.value
        self.signal.update_raw(line)
        if not self.signal.initialized:
            return 0
        self.value = line - self.signal.value
        return signed(self.value) if abs(self.value) > 1e-14 * bar.close else 0

    def efficiency(self, bar):
        # Signed Kaufman efficiency ratio. Flat or choppy paths receive low scores.
        self.window.append(bar.close)
        if len(self.window) < self.window.maxlen:
            return 0
        closes = list(self.window)
        path = fsum(abs(b - a) for a, b in zip(closes, closes[1:]))
        self.value = (closes[-1] - closes[0]) / path if path else 0.0
        return signed(self.value) if abs(self.value) >= self.cfg.er_threshold else 0

    def keltner(self, bar):
        # Distance to the EMA expressed in units of Wilder ATR.
        self.center.update_raw(bar.close)
        h, l = bar.high or bar.close, bar.low or bar.close
        prev = self.previous or bar.close
        tr = max(h - l, abs(h - prev), abs(l - prev))
        n = self.cfg.kc_period
        if self.atr is None:
            self.seed.append(tr)
            if len(self.seed) < n:
                return 0
            self.atr = fsum(self.seed) / n
        else:
            self.atr += (tr - self.atr) / n
        self.value = (bar.close - self.center.value) / self.atr if self.atr else 0.0
        return signed(self.value) if abs(self.value) > self.cfg.kc_width else 0

    def supertrend(self, bar):
        # Wilder smoothing, seeded with the mean of the first N true ranges.
        h, l = bar.high or bar.close, bar.low or bar.close
        prev = self.previous or bar.close
        tr = max(h - l, abs(h - prev), abs(l - prev))
        n = self.cfg.atr_period
        if self.atr is None:
            self.seed.append(tr)
            if len(self.seed) < n:
                return 0
            self.atr = fsum(self.seed) / n
        else:
            self.atr += (tr - self.atr) / n
        mid = (h + l) * 0.5
        top = mid + self.cfg.atr_factor * self.atr
        bottom = mid - self.cfg.atr_factor * self.atr
        if self.upper is None:
            self.upper, self.lower = top, bottom
            self.trend = signed(bar.close - mid) or signed(bar.close - prev)
        else:
            if top < self.upper or prev > self.upper:
                self.upper = top
            if bottom > self.lower or prev < self.lower:
                self.lower = bottom
            if self.trend <= 0 and bar.close > self.upper:
                self.trend = 1
            elif self.trend >= 0 and bar.close < self.lower:
                self.trend = -1
        self.value = self.lower if self.trend > 0 else self.upper
        return self.trend

    def bollinger(self, bar):
        self.window.append(bar.close)
        if len(self.window) < self.window.maxlen:
            return 0
        mean, std = dispersion(self.window)
        self.value = (bar.close - mean) / std if std > 1e-14 * mean else 0.0
        return -signed(self.value) if abs(self.value) >= self.cfg.band_width else 0

    def roc(self, bar):
        if len(self.window) == self.window.maxlen:
            self.value = (bar.close / self.window[0] - 1) * 100
        self.window.append(bar.close)
        if self.value is None or abs(self.value) < self.cfg.roc_percent:
            return 0
        return signed(self.value)

    def regression(self, bar):
        self.window.append(bar.close)
        n = self.window.maxlen
        if len(self.window) < n:
            return 0
        # Least-squares trend on log closes. Signed R² records slope direction.
        y = [log(p) for p in self.window]
        mean = fsum(y) / n
        cross = fsum((i - (n - 1) / 2) * (v - mean) for i, v in enumerate(y))
        denominator = (n * (n * n - 1) / 12) * fsum((v - mean) ** 2 for v in y)
        self.value = (
            signed(cross) * min(1.0, cross * cross / denominator) if denominator > 0 else 0.0
        )
        return signed(self.value) if abs(self.value) >= self.cfg.min_r2 else 0

    def cusum(self, bar):
        # Scale by volatility known before the new return, without peeking at later bars.
        if self.previous is None:
            return 0
        ret = log(bar.close / self.previous)
        vote = 0
        if len(self.window) == self.window.maxlen:
            _, sigma = dispersion(self.window)
            if sigma > 1e-12:
                z = ret / sigma
                self.up = max(0.0, self.up + z - self.cfg.cusum_drift)
                self.down = min(0.0, self.down + z + self.cfg.cusum_drift)
                self.value = self.up if self.up >= -self.down else self.down
                if abs(self.value) >= self.cfg.cusum_limit:
                    vote = signed(self.value)
                    self.up = self.down = 0.0
            else:
                self.value = self.up = self.down = 0.0
        self.window.append(ret)
        return vote
