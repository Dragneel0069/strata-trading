"""Public Kraken Spot candle snapshots. Only REST-confirmed bars may be backtested."""

import json
import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from math import isfinite
from urllib.parse import urlencode

from websockets.exceptions import WebSocketException
from websockets.sync.client import connect

from .kraken_transport import KrakenUnavailable, get_json, public_error

WS_HOST = "ws.kraken.com"
REST_HOST = "api.kraken.com"
WS_URL = "wss://" + WS_HOST + "/v2"
PAIRS = {"BTC/USD": "XBTUSD", "ETH/USD": "ETHUSD", "SOL/USD": "SOLUSD"}
MINUTES = {"1m": 1, "5m": 5, "15m": 15, "1h": 60, "1d": 1440}
HISTORY = 180
IDLE = 180
FRESH = 60


def bar(start, o, high, low, close, volume, minutes):
    values = list(map(float, (o, high, low, close, volume)))
    o, high, low, close, volume = values
    if (
        not all(map(isfinite, values))
        or min(o, high, low, close) <= 0
        or low > min(o, close)
        or high < max(o, close)
        or volume < 0
        or start <= 0
        or start % (minutes * 60)
    ):
        raise ValueError("Invalid Kraken OHLC candle")
    return dict(timestamp=start, o=o, h=high, l=low, c=close, v=volume)


def rest_bars(symbol, minutes, request=get_json):
    params = urlencode({"pair": PAIRS[symbol], "interval": minutes})
    reply, _ = request(REST_HOST, "/0/public/OHLC?" + params)
    if reply["error"]:
        if any("rate limit" in item.lower() or "throttled" in item.lower() for item in reply["error"]):
            raise KrakenUnavailable("Kraken OHLC rate limit reached.", retry=30)
        raise KrakenUnavailable("Kraken rejected the public OHLC request.")
    (rows,) = (rows for key, rows in reply["result"].items() if key != "last")
    result = [
        bar(int(row[0]), row[1], row[2], row[3], row[4], row[6], minutes)
        for row in rows[-HISTORY:]
    ]
    if not result or any(a["timestamp"] >= b["timestamp"] for a, b in zip(result, result[1:])):
        raise ValueError("Empty or unordered Kraken OHLC response")
    # Kraken always includes the uncommitted current candle at the end.
    return result


def ws_bar(row, minutes):
    timestamp = datetime.fromisoformat(row["interval_begin"])
    if timestamp.tzinfo is None or row["interval"] != minutes:
        raise ValueError("Invalid Kraken OHLC time or interval")
    return bar(
        int(timestamp.timestamp()), row["open"], row["high"], row["low"],
        row["close"], row["volume"], minutes,
    )


def backoff(failures, minimum=2):
    return min(60, minimum * 2 ** min(max(failures - 1, 0), 6)) + random.uniform(0, 1)


@dataclass
class Series:
    requested: float = 0
    history: list = field(default_factory=list)
    rest_at: float | None = None
    rest_due: float = 0
    rest_pending: bool = False
    rest_error: str = ""
    rest_failures: int = 0
    stream: dict | None = None
    tick: float | None = None
    connected: bool = False
    stream_error: str = ""


class SpotFeed:
    """One demand-driven WebSocket connection multiplexes all requested charts."""

    def __init__(self, connector=connect, loader=rest_bars):
        self.connector = connector
        self.loader = loader
        self.lock = threading.Lock()
        self.series = {}
        self.worker = None
        self.stop = threading.Event()
        self.rest = ThreadPoolExecutor(max_workers=3, thread_name_prefix="kraken-rest")

    def close(self):
        with self.lock:
            self.stop.set()
            self.rest.shutdown(wait=False, cancel_futures=True)
        if self.worker:
            self.worker.join(timeout=1.5)

    def snapshot(self, symbol, minutes):
        key = (symbol, minutes)
        with self.lock:
            now = time.monotonic()
            series = self.series.setdefault(key, Series())
            series.requested = now
            if not self.stop.is_set():
                if self.worker is None or not self.worker.is_alive():
                    self.worker = threading.Thread(target=self._run, daemon=True, name="kraken-ohlc")
                    self.worker.start()
                if not series.rest_pending and now >= series.rest_due:
                    series.rest_pending = True
                    self.rest.submit(self._load, key, series)
            return self._snapshot(series, minutes, now, time.time())

    @staticmethod
    def _snapshot(series, minutes, now, epoch):
        confirmed = series.history[:-1]
        forming = series.history[-1] if series.history else None
        stream = series.stream
        if stream and (
            not forming or (stream["timestamp"], stream["v"]) >= (forming["timestamp"], forming["v"])
        ):
            forming = stream
        step = minutes * 60
        current = int(epoch) // step * step
        fresh = (
            stream is not None and stream["timestamp"] == current
            and series.tick is not None and 0 <= now - series.tick < FRESH
        )
        live = series.connected and fresh
        status = "LIVE" if live else "STALE" if series.connected and (forming or confirmed) else "DISCONNECTED"
        notices = []
        if not live:
            notices.append(series.stream_error or (
                "Waiting for a current Kraken WebSocket update." if series.connected else
                "Kraken WebSocket is disconnected. Any displayed candles are retained market data."
            ))
        if series.rest_error:
            notices.append(series.rest_error)
        rows = (confirmed + ([forming] if forming else []))[-HISTORY:]
        return {
            "rows": [r.copy() for r in rows],
            "closed": max(0, len(rows) - bool(forming)),
            "status": status,
            "notice": " ".join(notices) or None,
            "rest_age": None if series.rest_at is None else round(now - series.rest_at, 2),
            "connected": series.connected,
            "stream_age": None if series.tick is None else round(now - series.tick, 2),
        }

    def _load(self, key, series):
        try:
            rows = self.loader(*key)
            if rows[-1]["timestamp"] > time.time() + 5:
                raise ValueError("Kraken OHLC contained a future candle")
        except (OSError, ValueError, TypeError, IndexError, KeyError, OverflowError, AttributeError) as error:
            detail = public_error(error, REST_HOST)
            with self.lock:
                series.rest_pending = False
                series.rest_failures += 1
                series.rest_error = str(detail)
                series.rest_due = time.monotonic() + max(backoff(series.rest_failures), detail.retry)
            return
        with self.lock:
            now = time.monotonic()
            # Keep previously validated history if a regressing response arrives.
            if not series.history or rows[-1]["timestamp"] >= series.history[-1]["timestamp"]:
                series.history = rows
                series.rest_at = now
            series.rest_pending = False
            series.rest_failures = 0
            series.rest_error = ""
            until_close = rows[-1]["timestamp"] + key[1] * 60 - time.time()
            series.rest_due = now + max(5, min(60, until_close + 2))

    def _desired(self):
        now = time.monotonic()
        with self.lock:
            return {key for key, series in self.series.items() if now - series.requested < IDLE}

    def _apply(self, message, subscribed):
        if message.get("method") == "subscribe":
            if not message.get("success"):
                raise KrakenUnavailable("Kraken rejected an OHLC WebSocket subscription.")
            result = message["result"]
            key = (result["symbol"], result["interval"])
            if key in subscribed:
                with self.lock:
                    self.series[key].connected = True
                    self.series[key].stream_error = ""
            return False
        if message.get("channel") == "status":
            status = message["data"][0]["system"]
            if status != "online":
                raise KrakenUnavailable("Kraken Spot reports a non-online trading status.", retry=30)
            return False
        if message.get("channel") != "ohlc" or message.get("type") not in ("snapshot", "update"):
            return False
        accepted = False
        now = time.monotonic()
        epoch = time.time()
        for row in message["data"]:
            key = (row["symbol"], row["interval"])
            if key not in subscribed:
                continue
            candle = ws_bar(row, key[1])
            if candle["timestamp"] > epoch + 5:
                continue
            with self.lock:
                series = self.series[key]
                if series.stream and (
                    candle["timestamp"] < series.stream["timestamp"]
                    or (candle["timestamp"] == series.stream["timestamp"] and
                        candle["v"] < series.stream["v"])
                ):
                    continue
                series.stream = candle
                # A snapshot can hold a real but old candle. A heartbeat is transport only.
                if message["type"] == "update" and candle["timestamp"] >= int(epoch) // (key[1] * 60) * (key[1] * 60):
                    series.tick = now
                    accepted = True
        return accepted

    def _run(self):
        failures = 0
        while not self.stop.is_set() and self._desired():
            subscribed = set()
            awaiting = {}
            try:
                with self.connector(WS_URL, open_timeout=8, close_timeout=1, max_size=2**20) as ws:
                    last_frame = time.monotonic()
                    while not self.stop.is_set():
                        desired = self._desired()
                        if not desired:
                            return
                        now = time.monotonic()
                        for key in subscribed - desired:
                            awaiting.pop(key, None)
                        for key in desired - subscribed:
                            awaiting[key] = now
                        with self.lock:
                            for key in tuple(awaiting):
                                if self.series[key].connected:
                                    del awaiting[key]
                        if awaiting and now - min(awaiting.values()) >= 12:
                            raise TimeoutError("Kraken OHLC subscription acknowledgement")
                        for method, keys in (("subscribe", desired - subscribed), ("unsubscribe", subscribed - desired)):
                            for minutes in sorted({minutes for _, minutes in keys}):
                                symbols = sorted(symbol for symbol, size in keys if size == minutes)
                                params = {"channel": "ohlc", "symbol": symbols, "interval": minutes}
                                if method == "subscribe":
                                    params["snapshot"] = True
                                ws.send(json.dumps({"method": method, "params": params}))
                        with self.lock:
                            for key in subscribed - desired:
                                self.series[key].connected = False
                                self.series[key].tick = None
                        subscribed = desired
                        try:
                            raw = ws.recv(timeout=1)
                        except TimeoutError:
                            if time.monotonic() - last_frame >= 20:
                                raise
                            continue
                        last_frame = time.monotonic()
                        if self._apply(json.loads(raw), subscribed):
                            failures = 0
            except (OSError, WebSocketException, ValueError, TypeError, KeyError, IndexError, OverflowError, AttributeError) as error:
                if self.stop.is_set():
                    return
                failures += 1
                detail = public_error(error, WS_HOST)
                delay = max(backoff(failures, minimum=5), detail.retry)
                with self.lock:
                    for key in subscribed | self.series.keys():
                        series = self.series[key]
                        series.stream_error = f"{detail} Retrying in {round(delay)}s."
                self._disconnect()
                self.stop.wait(delay)
            finally:
                self._disconnect()

    def _disconnect(self):
        with self.lock:
            for series in self.series.values():
                series.connected = False
                series.tick = None
