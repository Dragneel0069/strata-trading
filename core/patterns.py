"""Point-in-time 5-minute signals evaluated after each completed bar. +1 bullish, -1 bearish."""

from functools import lru_cache
from statistics import mean, pstdev

from .strategies import signed


@lru_cache(maxsize=20000)
def squeeze_band(prices):
    """Reuse identical closed-bar windows across optimizer candidates."""
    return mean(prices), 2 * pstdev(prices)


def smooth(old, n, v):
    return v if old is None else old + (v - old) * 2 / (n + 1)


def wilder(hist, n, prev):
    if len(hist) < n:
        return None
    return mean(hist[-n:]) if prev is None else prev + (hist[-1] - prev) / n


def pattern_votes(bars, cfg):
    """Yield the three volatility/ADX signals and five price patterns for one session."""
    highs = []
    lows = []
    zones = {}
    broken = set()
    active = None
    trs = []
    plus = []
    minus = []
    dx = []
    atr = up = down = adx = slow_atr = ema20 = ema10 = None
    squeezes = 0

    for i, b in enumerate(bars):
        v = {}
        p = bars[i - 1] if i else b
        prev10 = ema10
        ema10 = smooth(ema10, 10, b.close)
        ema20 = smooth(ema20, 20, b.close)
        trs.append(max(b.high - b.low, abs(b.high - p.close), abs(b.low - p.close)))
        h, l = b.high - p.high, p.low - b.low
        plus.append(h if h > 0 and h > l else 0.0)
        minus.append(l if l > 0 and l > h else 0.0)
        atr = wilder(trs, 14, atr)
        slow_atr = wilder(trs, 20, slow_atr)
        up = wilder(plus, 14, up)
        down = wilder(minus, 14, down)
        if atr:
            dx.append(100 * abs(up - down) / (up + down) if up + down else 0.0)
            adx = wilder(dx, 14, adx)
            if adx and adx > cfg.adx_floor:
                if up > down and p.close <= prev10 and b.close > ema10:
                    v["adx"] = 1
                if up < down and p.close >= prev10 and b.close < ema10:
                    v["adx"] = -1
        if slow_atr:
            center, width = squeeze_band(tuple(a.close for a in bars[i - 19 : i + 1]))
            inside = abs(center - ema20) + width < 1.5 * slow_atr
            if not inside and squeezes >= cfg.squeeze_bars:
                v["squeeze"] = signed(b.close - bars[i - 5].close)
            squeezes = squeezes + 1 if inside else 0
        if i >= cfg.nr_length and p.high - p.low < min(
            x.high - x.low for x in bars[i - cfg.nr_length : i - 1]
        ):
            v["nr7"] = 1 if b.close > p.high else -1 if b.close < p.low else 0
        if active:
            j, side, candle = active
            vote = 1 if b.close > candle.high else -1 if b.close < candle.low else 0
            if vote:
                v["sweep" if side == vote else "follow"] = vote
            if vote or i - j == 3:
                active = None
        if not active:
            a = b.low < p.low and b.close > p.low
            z = b.high > p.high and b.close < p.high
            if a != z:
                active = (i, 1 if a else -1, b)
        # Each setup tracks the latest live zone, one attempt, never on the creation bar.
        for k, (j, s, lo, hi) in list(zones.items()):
            if i - j > 6 or (b.close < lo if s == 1 else b.close > hi):
                del zones[k]
            elif b.low <= hi and b.high >= lo and (b.close > hi if s == 1 else b.close < lo):
                v[k] = s
                del zones[k]
        if i >= 2:
            first = bars[i - 2]
            if b.low > first.high and p.close > p.open:
                zones["fvg"] = (i, 1, first.high, b.low)
            if b.high < first.low and p.close < p.open:
                zones["fvg"] = (i, -1, b.high, first.low)
        if i >= 4:
            other = bars[i - 4 : i - 2] + bars[i - 1 : i + 1]
            if first.high > max(x.high for x in other):
                highs.append((i - 2, first.high))
            if first.low < min(x.low for x in other):
                lows.append((i - 2, first.low))
        for s, levels in [(1, highs), (-1, lows)]:
            if not levels:
                continue
            j, level = levels[-1]
            if (s, j) in broken or not s * (b.close - level) > 0:
                continue
            broken.add((s, j))
            if all(len(z) >= 2 and s * (z[-1][1] - z[-2][1]) > 0 for z in [highs, lows]):
                zones["bos"] = (i, s, level, level)
            for candle in reversed(bars[max(0, i - 5) : i]):
                if s * (candle.close - candle.open) < 0:
                    zones["block"] = (i, s, candle.low, candle.high)
                    break
        yield v
