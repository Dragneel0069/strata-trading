"""Live public intraday candle feeds and beginner-friendly quick backtesting."""

import json
import os
import time
from datetime import UTC, datetime, timedelta, timezone
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .engine import Bar, Settings, simulate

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

FRIENDLY_STRATEGIES = {
    "ema": {
        "label": "Fast trend (EMA 5/13)",
        "blurb": "Buys when the short-term average crosses above the slower average. Easy to follow on trending days.",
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
    k = 2.0 / (period + 1.0)
    out: list[float | None] = []
    ema: float | None = None
    for i, v in enumerate(values):
        if i + 1 < period:
            out.append(None)
        elif ema is None:
            ema = sum(values[:period]) / period
            out.append(round(ema, 6))
        else:
            ema = (v - ema) * k + ema
            out.append(round(ema, 6))
    return out


def _fetch_yahoo(meta: dict, interval: str, http_fn=None) -> tuple[list[dict], str, bool]:
    fn = http_fn or _http_get_json
    rng = _YAHOO_RANGE.get(interval, "5d")
    ticker = meta["ticker"]
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}?range={rng}&interval={interval}"
    data = fn(url)
    res = data["chart"]["result"][0]
    quote = res["indicators"]["quote"][0]
    volumes = quote.get("volume") or []
    candles = []
    tz = IST if meta["market"] == "NSE" else UTC
    for i, ts in enumerate(res.get("timestamp") or []):
        o, h, l, c = (quote[k][i] for k in ("open", "high", "low", "close"))
        if None in (o, h, l, c):
            continue
        dt = datetime.fromtimestamp(ts, tz)
        label = dt.strftime("%Y-%m-%d") if interval == "1d" else dt.strftime("%Y-%m-%dT%H:%M:%S")
        v = float(volumes[i] or 0) if i < len(volumes) else 0.0
        if candles and label <= candles[-1]["t"]:
            continue
        candles.append(
            {
                "t": label,
                "o": float(o),
                "h": max(float(h), float(o), float(c)),
                "l": min(float(l), float(o), float(c)),
                "c": float(c),
                "v": v,
            }
        )
    # Consider feed actively updating if latest candle is within 2 intervals of now
    last_ts = (res.get("timestamp") or [0])[-1]
    is_live = (time.time() - last_ts) <= max(900, _INTERVAL_SEC[interval] * 2)
    return candles, "Yahoo Finance · live public feed", is_live


def _fetch_binance(meta: dict, interval: str, http_fn=None) -> tuple[list[dict], str, bool]:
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
                "o": float(r[1]),
                "h": float(r[2]),
                "l": float(r[3]),
                "c": float(r[4]),
                "v": float(r[5]),
            }
        )
    return candles, "Binance Spot · live 24/7", True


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
            return None, "Zerodha returned no candles for this window; showing public live feed."
        candles = []
        for r in rows:
            dt = datetime.fromisoformat(r[0]).astimezone(IST)
            label = dt.strftime("%Y-%m-%d") if interval == "1d" else dt.strftime("%Y-%m-%dT%H:%M:%S")
            candles.append(
                {"t": label, "o": float(r[1]), "h": float(r[2]), "l": float(r[3]), "c": float(r[4]), "v": float(r[5])}
            )
        return candles, None
    except Exception:
        return (
            None,
            "Zerodha Market Data isn't enabled on your current Kite plan (403) — showing live public feed instead.",
        )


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
        if hit and time.time() - hit[0] < 12.0:
            return hit[1]

    notice = None
    candles = None
    source = ""
    is_live = False

    if meta["provider"] == "yahoo" and meta.get("kite_token"):
        candles, notice = _try_kite_candles(meta, interval, http_fn=http_fn)
        if candles:
            source = "Zerodha Kite · live"
            is_live = True

    if not candles:
        if meta["provider"] == "binance":
            candles, source, is_live = _fetch_binance(meta, interval, http_fn=http_fn)
        else:
            candles, source, is_live = _fetch_yahoo(meta, interval, http_fn=http_fn)

    if not candles:
        raise ValueError("No candle data returned by provider.")

    trimmed = candles[-180:]
    closes = [c["c"] for c in trimmed]
    first_close = closes[0]
    last_close = closes[-1]
    change = last_close - first_close
    change_pct = (change / first_close * 100.0) if first_close else 0.0

    # Today/session high & low (latest date prefix)
    latest_day = trimmed[-1]["t"][:10]
    day_bars = [c for c in trimmed if c["t"].startswith(latest_day)] or trimmed
    payload = {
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
        "last_price": round(last_close, meta["decimals"]),
        "change": round(change, meta["decimals"]),
        "change_pct": round(change_pct, 2),
        "session_high": round(max(c["h"] for c in day_bars), meta["decimals"]),
        "session_low": round(min(c["l"] for c in day_bars), meta["decimals"]),
        "updated_at": datetime.now(IST).strftime("%d %b %Y, %H:%M:%S IST"),
        "candles": trimmed,
        "ema_fast": compute_ema(closes, 5),
        "ema_slow": compute_ema(closes, 13),
    }
    if use_cache and http_fn is None:
        _CACHE[cache_key] = (time.time(), payload)
    return payload


def quick_backtest(
    symbol: str,
    interval: str = "5m",
    strategy: str = "ema",
    capital: float | None = None,
    http_fn=None,
) -> dict:
    """Run a Strata simulation directly on the latest live candles with plain-English output."""
    if strategy not in FRIENDLY_STRATEGIES:
        raise ValueError(f"Unsupported strategy: {strategy}")
    snap = fetch_live_candles(symbol, interval, http_fn=http_fn)
    meta = LIVE_INSTRUMENTS[snap["symbol"]]
    cap = float(capital if capital and capital > 0 else meta["default_capital"])

    # Convert to naive increasing Bar timestamps required by core.engine.simulate
    bars = [
        Bar(c["t"][:19] if len(c["t"]) >= 19 else c["t"], c["o"], c["h"], c["l"], c["c"], c["v"])
        for c in snap["candles"]
    ]
    start_d = bars[0].t[:10]
    end_d = bars[-1].t[:10]
    sim_market = "NSE" if meta["market"] == "NSE" else ("Crypto" if meta["market"] == "Crypto" else "Forex")
    cfg = Settings(
        market=sim_market,
        symbol=snap["symbol"] if sim_market != "NSE" else "RELIANCE",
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
        if sim_market == "NSE" and cap < snap["last_price"]:
            verdict = "Practice capital too low for 1 unit"
            plain = f"1 unit of {snap['label']} is around {curr}{snap['last_price']:,.2f}. Bump starting practice money above that (e.g. {curr}1,00,000) to see simulated trades."
        else:
            verdict = "No signals triggered yet"
            plain = f"On these {len(bars)} live candles, {FRIENDLY_STRATEGIES[strategy]['label']} stayed flat — try a longer timeframe like 15m or 1h."
    elif net > 0:
        verdict = "Positive on recent live data"
        win_txt = f", winning {win:.0f}% of trades" if win is not None else ""
        plain = f"Would have made {curr}{net:,.2f} (+{pct:.2f}%) over {count} trade{'s' if count != 1 else ''}{win_txt}. Worst dip was −{dd:.2f}%."
    elif net < 0:
        verdict = "Negative on recent live data"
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
