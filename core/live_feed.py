"""Live public intraday candle feeds and beginner-friendly quick backtesting."""

import json
import os
import time
from datetime import UTC, datetime, timedelta, timezone
from math import isfinite
from urllib.parse import quote as urlquote, urlencode
from urllib.request import Request, urlopen
from uuid import uuid4

from nautilus_trader.indicators import ExponentialMovingAverage

from .engine import Bar, Settings, simulate
from .kraken_spot import MINUTES as KRAKEN_MINUTES, PAIRS as KRAKEN_PAIRS, SpotFeed, rest_bars
from .kraken_transport import public_error

IST = timezone(timedelta(hours=5, minutes=30))

LIVE_INSTRUMENTS = {
    "NIFTY": {
        "label": "NIFTY 50",
        "group": "India",
        "provider": "yahoo",
        "ticker": "^NSEI",
        "currency": "INR",
        "market": "NSE",
        "kite_token": 256265,
        "default_capital": 100000,
        "decimals": 2,
        "hours": "NSE · 09:15–15:30 IST",
    },
    "BANKNIFTY": {
        "label": "Bank NIFTY",
        "group": "India",
        "provider": "yahoo",
        "ticker": "^NSEBANK",
        "currency": "INR",
        "market": "NSE",
        "kite_token": 260105,
        "default_capital": 100000,
        "decimals": 2,
        "hours": "NSE · 09:15–15:30 IST",
    },
    "RELIANCE": {
        "label": "RELIANCE",
        "group": "India",
        "provider": "yahoo",
        "ticker": "RELIANCE.NS",
        "currency": "INR",
        "market": "NSE",
        "default_capital": 10000,
        "decimals": 2,
        "hours": "NSE · 09:15–15:30 IST",
    },
    "INFY": {
        "label": "INFY",
        "group": "India",
        "provider": "yahoo",
        "ticker": "INFY.NS",
        "currency": "INR",
        "market": "NSE",
        "default_capital": 10000,
        "decimals": 2,
        "hours": "NSE · 09:15–15:30 IST",
    },
    "XAUUSD": {
        "label": "Gold (XAU)",
        "group": "Gold & FX",
        "provider": "yahoo",
        "ticker": "GC=F",
        "currency": "USD",
        "market": "Forex",
        "default_capital": 10000,
        "decimals": 2,
        "hours": "Global futures · near 24/5",
    },
    "EURUSD": {
        "label": "EUR/USD",
        "group": "Gold & FX",
        "provider": "yahoo",
        "ticker": "EURUSD=X",
        "currency": "USD",
        "market": "Forex",
        "default_capital": 1000,
        "decimals": 5,
        "hours": "Global FX · 24/5",
    },
    "GBPUSD": {
        "label": "GBP/USD",
        "group": "Gold & FX",
        "provider": "yahoo",
        "ticker": "GBPUSD=X",
        "currency": "USD",
        "market": "Forex",
        "default_capital": 1000,
        "decimals": 5,
        "hours": "Global FX · 24/5",
    },
    "USDINR": {
        "label": "USD/INR",
        "group": "Gold & FX",
        "provider": "yahoo",
        "ticker": "USDINR=X",
        "currency": "INR",
        "market": "Forex",
        "default_capital": 10000,
        "decimals": 4,
        "hours": "Global FX · 24/5",
    },
    "BTCUSDT": {
        "label": "BTC/USDT",
        "group": "Crypto 24/7",
        "provider": "binance",
        "ticker": "BTCUSDT",
        "currency": "USD",
        "market": "Crypto",
        "default_capital": 1000,
        "decimals": 2,
        "hours": "Crypto · live 24/7",
    },
    "ETHUSDT": {
        "label": "ETH/USDT",
        "group": "Crypto 24/7",
        "provider": "binance",
        "ticker": "ETHUSDT",
        "currency": "USD",
        "market": "Crypto",
        "default_capital": 1000,
        "decimals": 2,
        "hours": "Crypto · live 24/7",
    },
    "SOLUSDT": {
        "label": "SOL/USDT",
        "group": "Crypto 24/7",
        "provider": "binance",
        "ticker": "SOLUSDT",
        "currency": "USD",
        "market": "Crypto",
        "default_capital": 1000,
        "decimals": 2,
        "hours": "Crypto · live 24/7",
    },
}

# Kraken USD spot pairs are separate from Binance USDT and Kraken gold futures.
for pair in KRAKEN_PAIRS:
    LIVE_INSTRUMENTS["KRAKEN_" + pair.split("/")[0] + "USD"] = {
        "label": pair,
        "group": "Kraken spot",
        "provider": "kraken",
        "ticker": pair,
        "currency": "USD",
        "market": "Crypto",
        "default_capital": 1000,
        "decimals": 2,
        "hours": "Kraken Spot · 24/7",
    }

_spot = SpotFeed()


def start_spot():
    global _spot
    if _spot.stop.is_set():
        _spot = SpotFeed()


def stop_spot():
    _spot.close()


class LiveFeedUnavailable(ValueError):
    pass


FRIENDLY_STRATEGIES = {
    "ema": {
        "label": "Fast trend (EMA 5/13)",
        "blurb": "Buys at the next open when EMA 5 is above EMA 13. Exits when it is no longer above.",
    },
    "rsi": {
        "label": "Buy dips / sell rips (RSI)",
        "blurb": "Looks for stretched drops to buy and overheated spikes to exit. Works best in sideways ranges.",
    },
    "channel": {
        "label": "Breakout (Donchian)",
        "blurb": "Enters when price breaks above the recent 10-candle high and exits at the midpoint.",
    },
    "supertrend": {
        "label": "Volatility trend (Supertrend)",
        "blurb": "Follows the main trend direction using candle range to filter out small noise.",
    },
    "bollinger": {
        "label": "Mean reversion (Bollinger)",
        "blurb": "Buys near the lower band and exits back toward the average price.",
    },
}

_YAHOO_RANGE = {"1m": "1d", "5m": "5d", "15m": "1mo", "1h": "3mo", "1d": "1y"}
_INTERVAL_SEC = {"1m": 60, "5m": 300, "15m": 900, "1h": 3600, "1d": 86400}
_CACHE: dict[tuple[str, str], tuple[float, dict]] = {}


def catalog() -> dict:
    return {
        "instruments": [
            {"symbol": sym, **meta} for sym, meta in LIVE_INSTRUMENTS.items()
        ],
        "strategies": [
            {"id": sid, **info} for sid, info in FRIENDLY_STRATEGIES.items()
        ],
        "kite_configured": bool(os.getenv("KITE_API_KEY") and os.getenv("KITE_ACCESS_TOKEN")),
    }


def _http_get_json(url: str, headers: dict | None = None) -> dict | list:
    req = Request(url, headers=headers or {"User-Agent": "Mozilla/5.0"})
    with urlopen(req, timeout=10) as resp:
        return json.loads(resp.read().decode("utf-8"))


def compute_ema(values: list[float], period: int) -> list[float | None]:
    if not values or period < 1:
        return []
    ema = ExponentialMovingAverage(period)
    out = []
    for value in values:
        ema.update_raw(value)
        out.append(round(ema.value, 6) if ema.initialized else None)
    return out


def _fetch_yahoo(meta: dict, interval: str, http_fn=None) -> tuple[list[dict], str]:
    fn = http_fn or _http_get_json
    rng = _YAHOO_RANGE.get(interval, "5d")
    ticker = urlquote(meta["ticker"])
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}?range={rng}&interval={interval}"
    data = fn(url)
    res = data["chart"]["result"][0]
    if res.get("meta", {}).get("symbol", meta["ticker"]) != meta["ticker"]:
        raise ValueError("Provider symbol mismatch.")
    quote = res["indicators"]["quote"][0]
    volumes = quote.get("volume") or []
    candles = []
    tz = IST if meta["market"] == "NSE" else UTC
    for i, ts in enumerate(res.get("timestamp") or []):
        o, h, l, c = (quote[k][i] for k in ("open", "high", "low", "close"))
        if None in (o, h, l, c):
            continue
        dt = datetime.fromtimestamp(ts, tz)
        # Yahoo can append a last-trade timestamp after the regular bars.
        if interval != "1d":
            minute = dt.hour * 60 + dt.minute
            origin = 9 * 60 + 15 if meta["market"] == "NSE" else 0
            if origin and not origin <= minute < 15 * 60 + 30:
                continue
            if dt.second or (minute - origin) % (_INTERVAL_SEC[interval] // 60):
                continue
        label = dt.strftime("%Y-%m-%d") if interval == "1d" else dt.strftime("%Y-%m-%dT%H:%M:%S")
        v = float(volumes[i] or 0) if i < len(volumes) else 0.0
        if candles and label <= candles[-1]["t"]:
            continue
        candles.append(
            {
                "t": label,
                "timestamp": dt.timestamp(),
                "o": float(o),
                "h": max(float(h), float(o), float(c)),
                "l": min(float(l), float(o), float(c)),
                "c": float(c),
                "v": v,
            }
        )
    return candles, "Yahoo Finance"


def _fetch_binance(meta: dict, interval: str, http_fn=None) -> tuple[list[dict], str]:
    fn = http_fn or _http_get_json
    limit = 200
    params = urlencode({"symbol": meta["ticker"], "interval": interval, "limit": limit})
    rows = fn(f"https://data-api.binance.vision/api/v3/klines?{params}")
    candles = []
    for r in rows:
        dt = datetime.fromtimestamp(int(r[0]) / 1000.0, IST)
        label = dt.strftime("%Y-%m-%d") if interval == "1d" else dt.strftime("%Y-%m-%dT%H:%M:%S")
        candles.append(
            {
                "t": label,
                "timestamp": dt.timestamp(),
                "o": float(r[1]),
                "h": float(r[2]),
                "l": float(r[3]),
                "c": float(r[4]),
                "v": float(r[5]),
            }
        )
    return candles, "Binance Spot"


def _try_kite_candles(meta: dict, interval: str, http_fn=None) -> tuple[list[dict] | None, str | None]:
    token = meta.get("kite_token")
    api_key = os.getenv("KITE_API_KEY")
    access = os.getenv("KITE_ACCESS_TOKEN")
    if not (token and api_key and access):
        return None, None
    kite_iv = {"1m": "minute", "5m": "5minute", "15m": "15minute", "1h": "60minute", "1d": "day"}.get(interval)
    if not kite_iv:
        return None, None
    now = datetime.now(IST)
    lookback = {"1m": 2, "5m": 7, "15m": 20, "1h": 60, "1d": 365}[interval]
    params = urlencode(
        {
            "from": (now - timedelta(days=lookback)).strftime("%Y-%m-%d 09:15:00"),
            "to": now.strftime("%Y-%m-%d %H:%M:%S"),
        }
    )
    fn = http_fn or _http_get_json
    try:
        data = fn(
            f"https://api.kite.trade/instruments/historical/{token}/{kite_iv}?{params}",
            headers={"X-Kite-Version": "3", "Authorization": f"token {api_key}:{access}"},
        )
        rows = data.get("data", {}).get("candles") or []
        if not rows:
            return None, "Kite returned no candles. Showing public data instead."
        candles = []
        for r in rows:
            dt = datetime.fromisoformat(r[0]).astimezone(IST)
            label = dt.strftime("%Y-%m-%d") if interval == "1d" else dt.strftime("%Y-%m-%dT%H:%M:%S")
            candles.append(
                {"t": label, "timestamp": dt.timestamp(), "o": float(r[1]), "h": float(r[2]), "l": float(r[3]), "c": float(r[4]), "v": float(r[5])}
            )
        return candles, None
    except Exception:
        return (
            None,
            "Kite data unavailable. Showing public data instead.",
        )


def _kraken_snapshot(meta, interval, http_fn):
    minutes = KRAKEN_MINUTES[interval]
    if http_fn is None:
        feed = _spot.snapshot(meta["ticker"], minutes)
    else:
        rows = rest_bars(meta["ticker"], minutes, request=lambda host, path: (http_fn("https://" + host + path), {}))
        feed = dict(rows=rows, closed=len(rows) - 1, status="STALE", notice="REST snapshot only.")
    candles = []
    for row in feed["rows"]:
        row = row.copy()
        local = datetime.fromtimestamp(row.pop("timestamp"), IST)
        row["t"] = local.date().isoformat() if interval == "1d" else local.replace(tzinfo=None).isoformat()
        candles.append(row)
    metadata = {key: value for key, value in feed.items() if key not in ("rows", "closed", "status", "notice")}
    metadata["data_status"] = feed["status"]
    return candles, feed["closed"], feed["notice"], metadata


def fetch_live_candles(
    symbol: str,
    interval: str = "5m",
    use_cache: bool = True,
    http_fn=None,
) -> dict:
    sym = symbol.upper()
    if sym not in LIVE_INSTRUMENTS:
        raise ValueError(f"Unsupported symbol: {sym}")
    if interval not in _INTERVAL_SEC:
        raise ValueError(f"Unsupported interval: {interval}")
    meta = LIVE_INSTRUMENTS[sym]
    if meta["provider"] == "yahoo" and interval == "1m":
        interval = "5m"

    cache_key = (sym, interval)
    if use_cache and http_fn is None:
        hit = _CACHE.get(cache_key)
        if meta["provider"] != "kraken" and hit and time.time() - hit[0] < 12.0:
            return hit[1]

    now = time.time()
    metadata = {}
    if meta["provider"] == "kraken":
        trimmed, closed, notice, metadata = _kraken_snapshot(meta, interval, http_fn)
        candles = trimmed
        is_live = metadata["data_status"] == "LIVE"
        source = "Kraken Spot · WebSocket v2 / REST"
    else:
        notice = None
        candles = None
        if meta.get("kite_token"):
            candles, notice = _try_kite_candles(meta, interval, http_fn=http_fn)
        provider = meta["provider"]
        source = "Zerodha Kite"
        host = "data-api.binance.vision" if provider == "binance" else "query1.finance.yahoo.com"
        try:
            if not candles:
                fetch = _fetch_binance if provider == "binance" else _fetch_yahoo
                candles, source = fetch(meta, interval, http_fn=http_fn)
            if not candles:
                raise ValueError("Empty response")
            trimmed = [c.copy() for c in candles[-180:]]
            previous = None
            for candle in trimmed:
                _bar(candle)
                if previous is not None and candle["t"] <= previous:
                    raise ValueError("Out-of-order bars")
                previous = candle["t"]
        except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError, OverflowError) as error:
            detail = public_error(error, host)
            raise LiveFeedUnavailable("Market data unavailable. " + str(detail)) from None

        step = _INTERVAL_SEC[interval]
        is_live = 0 <= now - trimmed[-1]["timestamp"] < 2 * step
        closed = 0
        for candle in trimmed:
            start = candle.pop("timestamp")
            end = start + step
            if meta["market"] == "NSE":
                session_end = datetime.fromtimestamp(start, IST).replace(
                    hour=15, minute=30, second=0, microsecond=0
                ).timestamp()
                end = min(end, session_end)
            if end <= now:
                closed += 1
        metadata["data_status"] = "LIVE" if is_live else "STALE"

    closes = [c["c"] for c in trimmed]
    last_close = closes[-1] if closes else None
    change = last_close - closes[0] if closes else None
    change_pct = change / closes[0] * 100 if closes and closes[0] else None
    latest_day = trimmed[-1]["t"][:10] if trimmed else None
    day_bars = [c for c in candles if latest_day and c["t"].startswith(latest_day)]
    session_high = max((c["h"] for c in day_bars), default=None)
    session_low = min((c["l"] for c in day_bars), default=None)
    snapshot = uuid4().hex
    if meta["provider"] == "kraken" and use_cache and http_fn is None:
        hit = _CACHE.get(cache_key)
        if hit and trimmed[:closed] == hit[1]["candles"][:hit[1]["closed_bars"]]:
            snapshot = hit[1]["snapshot"]
    received = now
    if meta["provider"] == "kraken":
        ages = [metadata[name] for name in ("rest_age", "stream_age") if metadata.get(name) is not None]
        received = now - min(ages) if ages else None
    payload = {
        **metadata,
        "snapshot": snapshot,
        "closed_bars": closed,
        "symbol": sym,
        "label": meta["label"],
        "group": meta["group"],
        "market": meta["market"],
        "currency": meta["currency"],
        "decimals": meta["decimals"],
        "hours": meta["hours"],
        "default_capital": meta["default_capital"],
        "interval": interval,
        "source": source,
        "is_live": is_live,
        "notice": notice,
        "last_price": round(last_close, meta["decimals"]) if last_close is not None else None,
        "change": round(change, meta["decimals"]) if change is not None else None,
        "change_pct": round(change_pct, 2) if change_pct is not None else None,
        "session_high": round(session_high, meta["decimals"]) if session_high is not None else None,
        "session_low": round(session_low, meta["decimals"]) if session_low is not None else None,
        "updated_at": (
            datetime.fromtimestamp(received, IST).strftime("%d %b %Y, %H:%M:%S IST")
            if received is not None else None
        ),
        "candles": trimmed,
        "ema_fast": compute_ema(closes, 5),
        "ema_slow": compute_ema(closes, 13),
    }
    if use_cache and http_fn is None:
        _CACHE[cache_key] = (time.time(), payload)
    return payload


def _bar(c):
    return Bar(c["t"], c["o"], c["h"], c["l"], c["c"], c["v"])


def quick_backtest(
    symbol: str,
    interval: str = "5m",
    strategy: str = "ema",
    capital: float | None = None,
    http_fn=None,
    *,
    snapshot: str | None = None,
) -> dict:
    """Run a Strata simulation directly on the latest live candles with plain-English output."""
    if strategy not in FRIENDLY_STRATEGIES:
        raise ValueError(f"Unsupported strategy: {strategy}")
    if capital is not None and not (isfinite(capital) and 100 <= capital <= 1e10):
        raise ValueError("Practice capital must be between 100 and 10,000,000,000.")
    if snapshot is None:
        snap = fetch_live_candles(symbol, interval, http_fn=http_fn)
    else:
        # Never silently re-fetch a different window for a paused chart.
        hit = _CACHE.get((symbol.upper(), interval))
        if not hit or hit[1]["snapshot"] != snapshot:
            raise ValueError("Chart data changed. Please refresh and rerun.")
        snap = hit[1]
    meta = LIVE_INSTRUMENTS[snap["symbol"]]
    cap = float(capital if capital is not None else meta["default_capital"])
    bars = [_bar(c) for c in snap["candles"][:snap["closed_bars"]]]
    if not bars:
        raise ValueError("Wait for a completed candle before running a backtest.")
    start_d = bars[0].t[:10]
    end_d = bars[-1].t[:10]
    sim_market = meta["market"]
    cfg = Settings(
        market=sim_market,
        symbol=snap["symbol"],
        fast=5,
        slow=13,
        source="csv",
        interval=snap["interval"],
        start=start_d,
        end=end_d,
        strategy=strategy,
        capital=cap,
        fee=2 if sim_market != "Crypto" else 5,
        slip=1,
    )
    res = simulate(cfg, bars)
    st = res["stats"]
    trades = res.get("trades", [])
    net = round(float(st.get("pnl", 0.0)), 2)
    pct = round(float(st.get("pct", 0.0)), 2)
    if abs(pct) < 0.005:
        pct = 0.0
    dd = round(abs(float(st.get("drawdown", 0.0))), 2)
    win = st.get("win_rate")
    count = len(trades)
    curr = "₹" if snap["currency"] == "INR" else "$"

    if count == 0:
        if any(e["reason"] == "Insufficient capital" for e in res["events"]):
            verdict = "Practice capital too low for 1 unit"
            plain = "The 95% allocation could not cover an entry including costs. Increase practice capital."
        else:
            verdict = "No signals triggered yet"
            plain = f"On these {len(bars)} completed candles, {FRIENDLY_STRATEGIES[strategy]['label']} stayed flat — try a longer timeframe like 15m or 1h."
    elif net > 0:
        verdict = "Positive on completed candles"
        win_txt = f", winning {win:.0f}% of trades" if win is not None else ""
        plain = f"Would have made {curr}{net:,.2f} (+{pct:.2f}%) over {count} trade{'s' if count != 1 else ''}{win_txt}. Worst dip was −{dd:.2f}%."
    elif net < 0:
        verdict = "Negative on completed candles"
        win_txt = f" ({win:.0f}% win rate)" if win is not None else ""
        plain = f"Would have lost {curr}{abs(net):,.2f} ({pct:.2f}%) over {count} trade{'s' if count != 1 else ''}{win_txt}. Worst dip was −{dd:.2f}%."
    else:
        verdict = "Flat"
        plain = f"Broke even across {count} trades on these {len(bars)} candles."

    markers = []
    for t in trades:
        if t.get("entry"):
            markers.append({"t": t["entry"], "price": t.get("buy"), "side": "BUY"})
        if t.get("exit"):
            markers.append({"t": t["exit"], "price": t.get("sell"), "side": "SELL"})

    return {
        "symbol": snap["symbol"],
        "label": snap["label"],
        "currency": snap["currency"],
        "currency_symbol": curr,
        "interval": snap["interval"],
        "strategy": strategy,
        "strategy_label": FRIENDLY_STRATEGIES[strategy]["label"],
        "capital": cap,
        "bars": len(bars),
        "source": snap["source"],
        "verdict": verdict,
        "plain_english": plain,
        "stats": {
            "net": net,
            "pct": pct,
            "dd": dd,
            "win": round(float(win), 1) if win is not None else None,
            "trades": count,
        },
        "markers": markers,
        "curve": [pt[1] for pt in res.get("curve", [])],
    }
