"""Read-only tick adapters. Never promote a quote update to a classified execution."""

import json
import math
import os
import struct
import time
from datetime import UTC, datetime
from urllib.parse import urlencode

from . import feeds, nifty_data

MARKETS = {
    "kraken": ("BTC/USD", "ETH/USD", "SOL/USD"),
    "kite": ("NIFTY",),
    "mt5": ("XAUUSD", "EURUSD", "GBPUSD", "USDJPY", "BTCUSD", "ETHUSD"),
}


def millis():
    return time.time_ns() // 1_000_000


def levels(rows):
    result = []
    for price, volume, *_ in rows:
        price, volume = float(price), float(volume)
        if not (math.isfinite(price) and math.isfinite(volume)):
            raise ValueError("Invalid depth")
        if min(price, volume) > 0:
            result.append([price, volume])
    return result


def kraken(symbol, state):
    pair = symbol.replace("/", "").replace("BTC", "XBT")

    def request(name, **params):
        response = feeds.get_json(
            "https://api.kraken.com/0/public/" + name + "?" + urlencode(dict(pair=pair, **params))
        )
        if response.get("error"):
            raise ValueError("Kraken quote request failed.")
        result = response["result"]
        (key,) = [k for k in result if k != "last"]
        return result[key], result.get("last")

    args = {"since": state["since"]} if state.get("since") else {"count": 500}
    trades, cursor = request("Trades", **args)
    depth, _ = request("Depth", count=10)
    rows = []
    for price, size, ts, side, _, _, uid, *_ in trades:
        rows.append(
            dict(
                t=int(float(ts) * 1000),
                kind="trade",
                price=float(price),
                size=float(size),
                side={"b": "buy", "s": "sell"}.get(side, "unknown"),
                id=str(uid),
            )
        )
    bids, asks = levels(depth["bids"]), levels(depth["asks"])
    if not bids or not asks or bids[0][0] >= asks[0][0]:
        raise ValueError("Invalid book")
    rows.append(dict(t=millis(), kind="book", bids=bids, asks=asks))
    state["since"] = cursor
    return rows


def mt5(symbol, state):
    import MetaTrader5 as mt

    with feeds.MT_LOCK:
        if not mt.initialize(timeout=10000):
            raise ValueError("MT5 unavailable")
        try:
            acct = mt.account_info()
            if not acct or "vantage" not in (acct.company + " " + acct.server).lower():
                raise ValueError("Use a Vantage terminal")
            info = mt.symbol_info(symbol)
            if not info or not info.visible:
                raise ValueError("Add symbol to Market Watch")
            now = millis()
            start = state.get("next", now - 60000)
            rows = mt.copy_ticks_range(
                symbol,
                datetime.fromtimestamp(start / 1000, UTC),
                datetime.fromtimestamp(now / 1000, UTC),
                mt.COPY_TICKS_ALL,
            )
            if rows is None:
                raise ValueError("Tick history unavailable")
            events = []
            for r in rows:
                t = int(r["time_msc"])
                if not start <= t <= now:
                    continue
                bid, ask = float(r["bid"]), float(r["ask"])
                if 0 < bid <= ask:
                    events.append(dict(t=t, kind="quote", bid=bid, ask=ask))
                flags = int(r["flags"])
                price, size = float(r["last"]), float(r["volume_real"])
                if flags & mt.TICK_FLAG_LAST and price > 0 and size > 0:
                    flag = flags & (mt.TICK_FLAG_BUY | mt.TICK_FLAG_SELL)
                    side = {mt.TICK_FLAG_BUY: "buy", mt.TICK_FLAG_SELL: "sell"}.get(flag, "unknown")
                    events.append(dict(t=t, kind="trade", price=price, size=size, side=side))
            # Leave room for MT5's subsecond updates on subsequent polls.
            state["next"] = max(start, now - 1000)
            return [e for e in events if e["t"] < state["next"]]
        finally:
            mt.shutdown()


def decode_kite(frame, token):
    """Kite full packets for NFO futures only. Prices are in paise."""
    if not isinstance(frame, bytes) or len(frame) < 2:
        return []
    (count,) = struct.unpack_from(">H", frame)
    offset = 2
    rows = []
    for _ in range(count):
        (length,) = struct.unpack_from(">H", frame, offset)
        offset += 2
        packet = frame[offset : offset + length]
        offset += length
        if len(packet) != length:
            raise ValueError("Incomplete tick")
        if length != 184 or struct.unpack_from(">I", packet)[0] != token:
            continue
        _, last, _, _, volume = struct.unpack_from(">5I", packet)
        oi, _, _, ts = struct.unpack_from(">4I", packet, 48)

        def book(start):
            pairs = []
            for i in range(start, start + 60, 12):
                size, price = struct.unpack_from(">II", packet, i)
                pairs.append((price / 100, size))
            return levels(pairs)

        if last and ts:
            rows.append(
                dict(
                    t=ts * 1000,
                    kind="book",
                    price=last / 100,
                    oi=oi,
                    volume=volume,
                    bids=book(64),
                    asks=book(124),
                )
            )
    return rows


def kite_stream(stop, emit):
    """One daily front-month instrument. Re-resolve on each reconnect."""
    from websockets.sync.client import connect

    now = datetime.now(feeds.IST)
    _, symbol = nifty_data.kite_contracts(now.date(), with_future=True)
    if not symbol:
        raise ValueError("No NIFTY futures contract")
    key = "NFO:" + symbol
    quote = feeds.kite_get("quote?" + urlencode({"i": key}))[key]
    token = int(quote["instrument_token"])
    # Do not log connection URLs or raw exceptions. They may contain authentication data.
    url = "wss://ws.kite.trade/?" + urlencode(
        dict(api_key=os.environ["KITE_API_KEY"], access_token=os.environ["KITE_ACCESS_TOKEN"])
    )
    with connect(url, open_timeout=10, close_timeout=2) as ws:
        for action, value in [("subscribe", [token]), ("mode", ["full", [token]])]:
            ws.send(json.dumps({"a": action, "v": value}))
        last_update = time.monotonic()
        while not stop.is_set():
            if time.monotonic() - last_update > 45:
                raise TimeoutError("No market updates")
            local = datetime.now(feeds.IST)
            if local.date() != now.date() or local.strftime("%H:%M") >= "15:20":
                stop.set()
                break
            try:
                frame = ws.recv(timeout=1)
            except TimeoutError:
                continue
            if isinstance(frame, str):
                if json.loads(frame).get("type") == "error":
                    raise ValueError("Kite stream unavailable")
                continue
            batch = decode_kite(frame, token)
            for r in batch:
                r["symbol"] = symbol
            if batch:
                last_update = time.monotonic()
                emit(batch)
