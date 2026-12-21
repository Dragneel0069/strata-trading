"""Historical candles, user CSVs and read-only broker connectors. No order endpoints."""

import csv
import gzip
import io
import json
import os
import random
import time
from datetime import UTC, datetime, timedelta, timezone
from functools import lru_cache
from importlib.util import find_spec
from pathlib import Path
from threading import Lock
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

from .engine import MAX_ROWS, Bar

IST = timezone(timedelta(hours=5, minutes=30))
SYMBOLS = {
    "NSE": ["RELIANCE", "INFY", "TCS", "HDFCBANK", "SBIN", "ICICIBANK", "ITC", "LT"],
    "Crypto": ["BTCUSDT", "ETHUSDT", "SOLUSDT"],
    "Forex": ["EURUSD", "GBPUSD", "AUDUSD", "NZDUSD"],
}
INTERVALS = {"1d": 86400, "1h": 3600, "15m": 900, "5m": 300, "1m": 60, "tick": 1}
MT_LOCK = Lock()


def availability():
    return dict(
        kite=bool(os.getenv("KITE_API_KEY") and os.getenv("KITE_ACCESS_TOKEN")),
        mt5=os.getenv("ENABLE_MT5") == "1" and find_spec("MetaTrader5") is not None,
    )


def get_json(url, headers=None):
    try:
        req = Request(url, headers=headers or {"User-Agent": "Mozilla/5.0"})
        with urlopen(req, timeout=10) as response:
            return json.load(response)
    except Exception:
        if headers:
            raise ValueError(
                "Kite data unavailable. Check your daily access token and market data subscription."
            ) from None
        raise ValueError(
            "Public data provider unavailable. Retry, import a CSV or use the generated sample."
        ) from None


def read_csv(text):
    """Accept normal CSV, Kite-style date fields, MT5 tab-separated bars and snapshot CSV."""
    if len(text) > 8_000_000:
        raise ValueError("CSV exceeds 8 MB.")
    text = text.lstrip("\ufeff").strip()
    if not text:
        raise ValueError("CSV is empty.")
    first = text.splitlines()[0]
    sep = max([",", ";", "\t"], key=first.count)
    records = csv.DictReader(io.StringIO(text), delimiter=sep)
    fields = [v.strip().strip("<>").lower().replace(" ", "_") for v in records.fieldnames or []]
    records.fieldnames = fields
    if len(fields) != len(set(fields)):
        raise ValueError("Repeated CSV columns.")
    depth = "bid_size" in fields or "ask_size" in fields
    quote_only = not depth and "bid" in fields and "ask" in fields and "open" not in fields
    needs = (
        {"bid", "ask", "bid_size", "ask_size"}
        if depth
        else ({"bid", "ask"} if quote_only else {"open", "high", "low", "close"})
    )
    if not set(fields).issuperset(needs) or not {
        "date",
        "time",
        "timestamp",
        "datetime",
    }.intersection(fields):
        raise ValueError(
            "CSV needs a timestamp and open, high, low, close or bid, ask, bid_size, ask_size."
        )
    rows = []
    for n, row in enumerate(records, 2):
        if n > MAX_ROWS + 1:
            raise ValueError(f"CSV is limited to {MAX_ROWS:,} rows.")
        try:
            s = (
                row.get("timestamp")
                or row.get("datetime")
                or " ".join(filter(None, [row.get("date"), row.get("time")]))
            )
            s = s.strip()
            if s.isdigit() and len(s) in (10, 13, 16):
                dt = datetime.fromtimestamp(int(s) / (10 ** (len(s) - 10)), UTC)
            else:
                dt = datetime.fromisoformat(s[:10].replace(".", "-") + s[10:])
            if dt.tzinfo:
                dt = dt.astimezone(UTC).replace(tzinfo=None)
            t = dt.isoformat()
            if rows and t <= rows[-1].t:
                raise ValueError("Rows must have unique, increasing timestamps.")
            if depth:
                bar = Bar.quote(t, *[float(row[k]) for k in ("bid", "ask", "bid_size", "ask_size")])
            elif quote_only:
                bar = price_quote(t, float(row["bid"]), float(row["ask"]))
            else:
                v = row.get("volume") or row.get("vol") or row.get("tickvol") or 0
                b = row.get("buy_volume") or row.get("taker_buy_volume")
                bar = Bar(
                    t,
                    *[float(row[k]) for k in ("open", "high", "low", "close")],
                    float(v),
                    float(b) if b else None,
                )
            rows.append(bar)
        except (ValueError, TypeError, OverflowError, OSError, AttributeError) as exc:
            raise ValueError(f"Check CSV row {n}. {str(exc)[:150]}") from None
    if not rows:
        raise ValueError("No CSV data rows.")
    return rows


def cached_history_exists(cfg):
    return (
        Path(__file__).resolve().parents[1]
        / "history_cache"
        / f"{cfg.symbol}-{cfg.interval}.json.gz"
    ).is_file()


def cached_history(symbol, interval):
    # Optional private offline snapshots on the Cloud computer. Never distributed.
    path = Path(__file__).resolve().parents[1] / "history_cache" / f"{symbol}-{interval}.json.gz"
    if path.is_file():
        with gzip.open(path, "rt") as f:
            return json.load(f)
    return None


@lru_cache(maxsize=24)
def yahoo(symbol, market, interval, hour):
    if interval not in ("1d", "1h", "15m", "5m"):
        raise ValueError("Choose 5m, 15m, hourly, or daily public data.")
    name = symbol + (".NS" if market == "NSE" else "=X")
    span = {"1d": "5y", "1h": "2y", "15m": "60d", "5m": "5d"}[interval]
    data = cached_history(symbol, interval) or get_json(
        f"https://query1.finance.yahoo.com/v8/finance/chart/{name}?range={span}&interval={interval}"
    )
    series = data["chart"]["result"][0]
    if series["meta"]["symbol"] != name:
        raise ValueError("Public symbol mismatch.")
    prices = series["indicators"]["quote"][0]
    zone = IST if market == "NSE" else ZoneInfo("Europe/London")
    bars = []
    for i, ts in enumerate(series.get("timestamp", [])):
        if ts + INTERVALS[interval] > time.time():
            continue
        o, h, l, p = (prices[k][i] for k in ("open", "high", "low", "close"))
        if not all((o, h, l, p)):
            continue
        dt = datetime.fromtimestamp(ts, zone if interval == "1d" else UTC)
        label = dt.date().isoformat() if interval == "1d" else dt.replace(tzinfo=None).isoformat()
        if bars and label <= bars[-1].t:
            continue
        # Some indicative FX closes lie just outside the vendor's intraday high/low.
        bars.append(
            Bar(label, o, max(h, o, p), min(l, o, p), p, (prices.get("volume") or [])[i] or 0)
        )
    return bars


@lru_cache(maxsize=16)
def binance(symbol, interval, start, end, hour):
    step = INTERVALS[interval] * 1000
    first = int(datetime.fromisoformat(start).replace(tzinfo=UTC).timestamp() * 1000)
    stop = min(
        int(time.time() * 1000),
        int(datetime.fromisoformat(end).replace(tzinfo=UTC).timestamp() * 1000) + 86400000,
    )
    if (stop - first) / step > 10000:
        raise ValueError(
            "Choose a shorter period or a larger interval. Public crypto history is limited to 10,000 bars per run."
        )
    bars = []
    cached = cached_history(symbol, interval)
    if cached and (cached[0][0] > first or cached[-1][6] + 1 < stop):
        lower = datetime.fromtimestamp(cached[0][0] / 1000, UTC).date()
        upper = datetime.fromtimestamp(cached[-1][6] / 1000, UTC).date()
        raise ValueError(f"Choose dates in the cached period {lower} to {upper} or import a CSV.")
    while first + step <= stop:
        params = urlencode(
            dict(symbol=symbol, interval=interval, limit=1000, startTime=first, endTime=stop - 1)
        )
        chunk = cached or get_json("https://data-api.binance.vision/api/v3/klines?" + params)
        if not chunk:
            break
        for r in chunk:
            if r[0] < first or r[6] >= stop:
                continue
            dt = datetime.fromtimestamp(r[0] / 1000, UTC)
            label = (
                dt.date().isoformat() if interval == "1d" else dt.replace(tzinfo=None).isoformat()
            )
            bars.append(Bar(label, *map(float, r[1:6]), float(r[9])))
        if cached or chunk[-1][0] < first:
            break
        first = chunk[-1][0] + step
    return bars


def kite_get(path):
    if not availability()["kite"]:
        raise ValueError(
            "Zerodha is offline. Set KITE_API_KEY and KITE_ACCESS_TOKEN on your local server or import a CSV."
        )
    token = f"{os.environ['KITE_API_KEY']}:{os.environ['KITE_ACCESS_TOKEN']}"
    data = get_json(
        "https://api.kite.trade/" + path, {"X-Kite-Version": "3", "Authorization": "token " + token}
    )
    if data.get("status") != "success":
        raise ValueError("Kite query failed. Verify your market data subscription and credentials.")
    return data["data"]


def kite_quote(symbol):
    key = "NSE:" + symbol
    response = kite_get("quote?" + urlencode({"i": key}))
    if key not in response:
        raise ValueError("No Kite quote for this NSE symbol.")
    return response[key]


def kite_history(cfg):
    token = int(kite_quote(cfg.symbol)["instrument_token"])
    interval = {"1d": "day", "1h": "60minute", "15m": "15minute", "5m": "5minute", "1m": "minute"}[
        cfg.interval
    ]
    if (cfg.end - cfg.start).days >= {"1d": 2000, "1h": 400, "15m": 200, "5m": 100, "1m": 60}[
        cfg.interval
    ]:
        raise ValueError("Choose a shorter date range for this Kite interval.")
    params = urlencode({"from": f"{cfg.start} 00:00:00", "to": f"{cfg.end} 23:59:59"})
    data = kite_get(f"instruments/historical/{token}/{interval}?{params}")
    bars = []
    for r in data["candles"]:
        dt = datetime.fromisoformat(r[0]).astimezone(IST)
        if dt.timestamp() + INTERVALS[cfg.interval] > time.time():
            continue
        label = (
            dt.date().isoformat()
            if cfg.interval == "1d"
            else dt.astimezone(UTC).replace(tzinfo=None).isoformat()
        )
        bars.append(Bar(label, *map(float, r[1:6])))
    return bars


def mt5_read(cfg):
    """Use an already logged-in Vantage terminal. All MetaTrader reads are serialized."""
    if not availability()["mt5"]:
        raise ValueError(
            "Vantage is offline. Use a local Windows server with MT5 enabled or import an MT5 bar export."
        )
    import MetaTrader5 as mt

    with MT_LOCK:
        if not mt.initialize(timeout=10000):
            raise ValueError("Open and sign in to Vantage MT5 before connecting.")
        try:
            account = mt.account_info()
            if account is None or "vantage" not in (account.company + " " + account.server).lower():
                raise ValueError("Connect the terminal to a Vantage account.")
            sym = cfg.symbol
            info = mt.symbol_info(sym)
            if not info or not info.visible:
                raise ValueError(
                    "Add this exact Vantage symbol to MT5 Market Watch, including any suffix."
                )
            if info.currency_profit != "USD":
                raise ValueError("Choose a USD-quoted Vantage symbol for this simulator.")
            tf = {
                "1d": mt.TIMEFRAME_D1,
                "1h": mt.TIMEFRAME_H1,
                "15m": mt.TIMEFRAME_M15,
                "5m": mt.TIMEFRAME_M5,
                "1m": mt.TIMEFRAME_M1,
            }[cfg.interval]
            start = datetime.combine(cfg.start, datetime.min.time(), UTC)
            end = datetime.combine(cfg.end, datetime.max.time(), UTC)
            result = mt.copy_rates_range(sym, tf, start, end)
            if result is None:
                raise ValueError(
                    "MT5 history unavailable. Check the symbol and bars loaded in your terminal."
                )
            bars = []
            for r in result:
                if int(r["time"]) + INTERVALS[cfg.interval] > time.time():
                    continue
                dt = datetime.fromtimestamp(int(r["time"]), UTC).replace(tzinfo=None)
                label = dt.date().isoformat() if cfg.interval == "1d" else dt.isoformat()
                bars.append(
                    Bar(
                        label,
                        *[float(r[k]) for k in ("open", "high", "low", "close")],
                        float(r["real_volume"]),
                    )
                )
            return bars
        finally:
            mt.shutdown()


def price_quote(t, bid, ask):
    # A price quote has a spread, but no observed depth. Do not assign synthetic sizes.
    if not 0 < bid <= ask:
        raise ValueError("The quote has no usable bid or ask.")
    mid = (bid + ask) / 2
    return Bar(t, mid, mid, mid, mid, bid=bid, ask=ask)


def sample(cfg):
    """Deterministic generated observations, only on explicit selection."""
    rng = random.Random(7814)
    price = {"NSE": 1200, "Crypto": 64000, "Forex": 1.08}[cfg.market]
    dt = datetime.combine(cfg.start, datetime.min.time())
    rows = []
    while dt.date() <= cfg.end and len(rows) < 5000:
        if cfg.market == "Crypto" or dt.weekday() < 5:
            t = dt.isoformat()
            old = price
            price *= 1 + rng.gauss(0.0004, 0.011)
            if cfg.strategy == "book":
                rows.append(
                    Bar.quote(
                        t, price * 0.9998, price * 1.0002, rng.randint(5, 100), rng.randint(5, 100)
                    )
                )
            else:
                rows.append(
                    Bar(
                        t,
                        old,
                        max(price, old) * 1.001,
                        min(price, old) * 0.999,
                        price,
                        100,
                        rng.randint(25, 75),
                    )
                )
        if cfg.market != "Crypto" and dt.weekday() >= 5:
            dt += timedelta(days=7 - dt.weekday())
        else:
            dt += timedelta(seconds=INTERVALS[cfg.interval])
    return rows


def history(cfg, csv_rows=None):
    if cfg.market == "NIFTY":
        from .nifty_data import history as option_history

        return option_history(cfg, csv_rows)
    if cfg.source == "csv" and csv_rows and not isinstance(csv_rows[0], Bar):
        raise ValueError("Please load a price or order flow CSV for this instrument.")
    start, end = str(cfg.start), str(cfg.end)
    if cfg.source == "csv":
        if not csv_rows:
            raise ValueError("Import a CSV first.")
        rows, name = csv_rows, "Imported CSV"
    elif cfg.source == "sample":
        rows, name = sample(cfg), "Generated sample"
    elif cfg.interval == "tick" or cfg.strategy == "book":
        raise ValueError("For historical depth use a snapshot CSV or the generated sample.")
    elif cfg.source == "kite" and cfg.market == "NSE":
        rows, name = kite_history(cfg), "Zerodha Kite"
    elif cfg.source == "mt5" and cfg.market != "NSE":
        rows, name = mt5_read(cfg), "Vantage MT5"
    elif cfg.source == "public" and cfg.symbol in SYMBOLS[cfg.market]:
        hour = int(time.time() // 3600)
        if cfg.market == "Crypto":
            rows, name = binance(cfg.symbol, cfg.interval, start, end, hour), "Binance spot"
        else:
            rows, name = yahoo(cfg.symbol, cfg.market, cfg.interval, hour), "Yahoo Finance"
    else:
        raise ValueError("Check the selected symbol and data source.")
    result = [r for r in rows if start <= r.t[:10] <= end]
    if not result:
        raise ValueError("No completed observations in this period. Check the dates or load a CSV.")
    if len(result) > MAX_ROWS or any(b.t <= a.t for a, b in zip(result, result[1:])):
        raise ValueError("History must contain at most 50,000 unique, ordered observations.")
    if cfg.source == "public" and cached_history_exists(cfg):
        name += " · cached"
    return result, name
