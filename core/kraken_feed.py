"""Read-only Kraken Derivatives data for XAU/USD perpetual futures."""

import gzip
import json
import math
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .engine import Bar

IST = timezone(timedelta(hours=5, minutes=30))
ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = ROOT / "data" / "kraken-xau.json.gz"
HOST = "https://futures.kraken.com"
SYMBOL = "PF_XAUUSD"
FIRST = date(2026, 8, 6)  # Listed on 5 August after the IST study window.
STEP = 300000
HOUR = 3600000


def ms_start(day):
    return int(datetime(day.year, day.month, day.day, 9, 15, tzinfo=IST).timestamp() * 1000)


def latest(now):
    local = now.astimezone(IST)
    # Require the full 15:15 bar and allow two minutes for exchange publication.
    return local.date() - timedelta(days=int(local.hour * 60 + local.minute < 922))


def get(path, **params):
    req = Request(
        HOST + path + "?" + urlencode(params),
        headers={"User-Agent": "Strata-Research/1.0", "Accept": "application/json"},
    )
    with urlopen(req, timeout=12) as response:
        return json.load(response), response.headers.get("Next-Continuation-Token")


def number(x):
    val = float(x)
    if not math.isfinite(val):
        raise ValueError("Invalid price or size from Kraken.")
    return val


def funding():
    result, _ = get("/derivatives/api/v3/historical-funding-rates", symbol=SYMBOL)
    if result["result"] != "success":
        raise ValueError("Funding rates unavailable.")
    return {
        int(datetime.fromisoformat(r["timestamp"]).timestamp() * 1000): number(r["fundingRate"])
        for r in result["rates"]
    }


def candles(kind, start, stop):
    if kind not in ("mark", "trade"):
        raise ValueError("Unknown chart type.")
    rows, _ = get(
        f"/api/charts/v1/{kind}/{SYMBOL}/5m", **{"from": start // 1000, "to": (stop - 1) // 1000}
    )
    by_time = {r["time"]: r for r in rows["candles"] if start <= r["time"] < stop}
    if len(by_time) != (stop - start) // STEP:
        raise ValueError("Incomplete five-minute candles.")
    return [by_time[t] for t in range(start, stop, STEP)]


def executions(start, stop):
    # Retain only the time, price, executed size and side of the aggressor.
    params = dict(since=start - 1, before=stop, sort="asc", count=1000)
    trades = {}
    for _ in range(24):
        result, token = get(f"/api/history/v3/market/{SYMBOL}/executions", **params)
        for event in result["elements"]:
            e = event["event"]["Execution"]["execution"]
            t = int(e["timestamp"])
            if not start <= t < stop:
                continue
            taker = e["takerOrder"]
            qty, px = number(e["quantity"]), number(e["price"])
            if (
                taker["tradeable"] != SYMBOL
                or taker["direction"] not in ("Buy", "Sell")
                or min(px, qty) <= 0
            ):
                raise ValueError("Invalid Kraken trade.")
            trades[e["uid"]] = (t, px, qty, taker["direction"] == "Buy")
        token = token or result.get("continuationToken")
        if not token:
            return sorted(trades.values(), key=lambda t: t[0])
        params["continuation_token"] = token
    raise ValueError("Too many trade pages. Session excluded.")


def build(day, marks, activity, trades, rates):
    start = ms_start(day)
    if len(marks) != 73 or len(activity) != 73:
        raise ValueError("Incomplete session.")
    bars = []
    for i, (m, c) in enumerate(zip(marks, activity)):
        now = start + STEP * i
        if m["time"] != now or c["time"] != now:
            raise ValueError("Out-of-order bars.")
        o, h, l, cl = [number(m[k]) for k in ["open", "high", "low", "close"]]
        Bar("", o, h, l, cl)
        bars.append(
            dict(
                o=o,
                h=h,
                l=l,
                c=cl,
                buy=0.0,
                sell=0.0,
                count=0,
                first=None,
                delay=None,
                size=None,
                rate=rates[now // HOUR * HOUR],
            )
        )
    for ts, px, q, is_buy in trades:
        if not start <= ts < start + 73 * STEP:
            raise ValueError("Out-of-session trade.")
        i, delay = divmod(ts - start, STEP)
        bar = bars[i]
        bar["buy" if is_buy else "sell"] += q
        bar["count"] += 1
        if bar["delay"] is None or bar["delay"] > delay:
            bar.update(first=px, delay=delay, size=q)
    for i, (b, c) in enumerate(zip(bars, activity)):
        b["buy"] = round(b["buy"], 8)
        b["sell"] = round(b["sell"], 8)
        if abs(b["buy"] + b["sell"] - number(c["volume"])) > 0.000001:
            raise ValueError(
                f"Trade volume mismatch at bar {i}: {b['buy'] + b['sell']} vs {c['volume']}"
            )
    return bars


def download(day, rates):
    start = ms_start(day)
    end = start + 73 * STEP
    return build(
        day,
        candles("mark", start, end),
        candles("trade", start, end),
        executions(start, end),
        rates,
    )


def bundle():
    with gzip.open(ARCHIVE, "rt") as f:
        return json.load(f)
