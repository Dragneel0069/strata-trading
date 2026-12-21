"""Read-only NIFTY index bars and time-stamped derivative observations."""

from datetime import datetime, timedelta
from functools import lru_cache
from types import SimpleNamespace
from urllib.parse import urlencode

from . import feeds, nifty_data, quant

IST = feeds.IST
INDEX = "NSE:NIFTY 50"
VIX = "NSE:INDIA VIX"
SECTORS = {
    "NSE:NIFTY " + name: name.title()
    for name in ("BANK", "IT", "PHARMA", "AUTO", "METAL", "FMCG", "REALTY", "ENERGY")
}


def frame(bar, end):
    return dict(time=end, open=bar.open, high=bar.high, low=bar.low, close=bar.close)


def archive(day=None):
    sessions = quant.session_series("NIFTY")
    day = day or max(sessions)
    if day not in sessions:
        raise ValueError("Select a session in the NIFTY archive.")
    bars, provider = sessions[day]
    return dict(
        day=day,
        provider=provider,
        dates=sorted(sessions, reverse=True),
        frames=[frame(bar, following.t[11:16]) for bar, following in zip(bars, bars[1:])],
    )


def fresh(q, now):
    try:
        t = datetime.fromisoformat(q["timestamp"])
        if not t.tzinfo:
            t = t.replace(tzinfo=IST)
        return 0 <= (now - t).total_seconds() <= 45
    except (KeyError, TypeError, ValueError):
        return False


def option(q):
    def price(side):
        levels = q.get("depth", {}).get(side, [])
        return (levels[0]["price"] or None) if levels else None

    return dict(oi=q["oi"], bid=price("buy"), ask=price("sell"), volume=q.get("volume"))


def snapshot(quotes, pairs, future, now):
    """Use quote timestamps, not last-trade times, for the age of the observed book."""
    idx = quotes.get(INDEX, {})
    if not fresh(idx, now) or not idx.get("last_price"):
        raise ValueError("NIFTY quote is missing or stale. Watch stopped.")
    chain = []
    for pair in pairs:
        ce, pe = (quotes.get("NFO:" + pair[k], {}) for k in ("ce", "pe"))
        if any(not fresh(q, now) or q.get("oi") is None for q in (ce, pe)):
            continue
        chain.append(dict(strike=pair["strike"], call=option(ce), put=option(pe)))
    if not chain:
        raise ValueError("No recent two-sided option chain. Check Kite market data access.")
    result = dict(chain=chain, observed=now.isoformat(), spot=idx["last_price"])
    fut = quotes.get("NFO:" + future, {}) if future else {}
    if fresh(fut, now) and fut.get("oi") is not None and fut.get("last_price"):
        depth = fut.get("depth", {})
        result["future"] = dict(
            price=fut["last_price"], oi=fut["oi"], symbol=future,
            bidSize=sum(x["quantity"] for x in depth.get("buy", [])),
            askSize=sum(x["quantity"] for x in depth.get("sell", [])),
        )
    if fresh(quotes.get(VIX, {}), now):
        result["vix"] = quotes[VIX]["last_price"]
    sectors = []
    for key, name in SECTORS.items():
        q = quotes.get(key, {})
        previous = q.get("ohlc", {}).get("close")
        if fresh(q, now) and previous and q.get("last_price"):
            sectors.append(dict(name=name, change=100 * (q["last_price"] / previous - 1)))
    if sectors:
        result["sectors"] = sectors
    return result


@lru_cache(maxsize=3)
def index_session(day, close):
    cfg = SimpleNamespace(start=day, end=day, interval="5m", symbol="NIFTY 50")
    rows = []
    for bar in feeds.kite_history(cfg):
        opened = datetime.fromisoformat(bar.t).replace(tzinfo=feeds.UTC).astimezone(IST)
        end = opened + timedelta(minutes=5)
        if end > close or opened.date() != day:
            continue
        if opened != close.replace(hour=9, minute=15) + timedelta(minutes=5 * len(rows)):
            raise ValueError("Missing NIFTY candles. Retry when the session is complete.")
        rows.append(frame(bar, end.strftime("%H:%M")))
    if not rows or rows[-1]["time"] != close.strftime("%H:%M"):
        raise ValueError("Kite has not published the last completed candle. Retry shortly.")
    return rows


def kite():
    if not feeds.availability()["kite"]:
        raise ValueError("Zerodha is offline. Configure Kite on your local server or use replay.")
    now = datetime.now(IST)
    if now.weekday() >= 5 or not "09:20" <= now.strftime("%H:%M") < "15:20":
        raise ValueError("Kite desk hours are 09:20–15:20 IST on trading days.")
    close = now.replace(minute=now.minute // 5 * 5, second=0, microsecond=0)
    try:
        bars = index_session(now.date(), close)
        contracts, future = nifty_data.kite_contracts(now.date(), with_future=True)
        expiry = min(p["expiry"] for p in contracts)
        pairs = sorted(
            (p for p in contracts if p["expiry"] == expiry),
            key=lambda p: abs(p["strike"] - bars[-1]["close"]),
        )[:21]
        names = [INDEX, VIX, *SECTORS] + (["NFO:" + future] if future else [])
        names += ["NFO:" + p[k] for p in pairs for k in ("ce", "pe")]
        quotes = feeds.kite_get("quote?" + urlencode({"i": names}, doseq=True))
        checked = datetime.now(IST)
        if checked >= close + timedelta(minutes=5):
            raise ValueError("A new candle closed while fetching. Scan again.")
        live = snapshot(quotes, pairs, future, checked)
        return dict(
            day=str(now.date()), expiry=expiry, lot=pairs[0]["lot_size"],
            frames=bars, live=live, age=(checked - close).total_seconds(),
        )
    except (KeyError, TypeError, IndexError, OverflowError):
        raise ValueError("Incomplete Kite response. Check your data subscription.") from None
