"""Deterministic checks for Kraken's public API adapter and health states."""

import json
import threading
import time
from datetime import UTC, datetime
from unittest import TestCase
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from core import kraken_spot as spot, live_feed
from core.kraken_transport import KrakenUnavailable, public_error


PAIR = "BTC/USD"
KEY = (PAIR, 1)


def frame(start, volume=7, kind="update"):
    return {
        "channel": "ohlc", "type": kind,
        "data": [{
            "symbol": PAIR, "interval": 1,
            "interval_begin": datetime.fromtimestamp(start, UTC).isoformat(),
            "open": 100, "high": 103, "low": 99, "close": 102, "volume": volume,
        }],
    }


class SpotSchema(TestCase):
    def test_rest_pair_and_final_uncommitted_row(self):
        def request(host, path):
            self.assertEqual(host, "api.kraken.com")
            self.assertEqual(path, "/0/public/OHLC?pair=XBTUSD&interval=1")
            return {
                "error": [],
                "result": {"XXBTZUSD": [
                    [60, "100", "103", "99", "102", "101", "7", 4],
                    [120, "102", "104", "101", "103", "102", "4", 3],
                ], "last": 120},
            }, {}
        rows = spot.rest_bars(PAIR, 1, request=request)
        state = spot.SpotFeed._snapshot(spot.Series(history=rows), 1, now=10, epoch=201)
        self.assertEqual(state["closed"], 1)
        self.assertEqual(state["rows"][-1]["c"], 103)
        self.assertEqual(state["status"], "DISCONNECTED")

    def test_venue_and_proxy_http_errors_remain_distinct(self):
        denied = public_error(URLError("Tunnel connection failed: 403 Forbidden"), spot.REST_HOST)
        self.assertIn("Proxy CONNECT HTTP 403", str(denied))
        throttled = public_error(HTTPError("", 429, "", {"Retry-After": "45"}, None), spot.REST_HOST)
        self.assertEqual(throttled.retry, 45)
        self.assertIn("returned HTTP 429", str(throttled))

    def test_rest_backoff_retains_last_valid_history(self):
        history = [spot.bar(60, 100, 103, 99, 102, 7, 1)]
        def blocked(*_):
            raise KrakenUnavailable("Throttled", retry=45)
        client = spot.SpotFeed(loader=blocked)
        self.addCleanup(client.close)
        series = spot.Series(history=history, rest_pending=True)
        with patch.object(spot.time, "monotonic", return_value=100):
            client._load(KEY, series)
        self.assertIs(series.history, history)
        self.assertEqual(series.rest_due, 145)
        self.assertFalse(series.rest_pending)

    def test_disconnected_app_snapshot_is_empty_and_cannot_backtest(self):
        empty = dict(rows=[], closed=0, status="DISCONNECTED", notice="Proxy CONNECT HTTP 403.")
        with patch.object(live_feed._spot, "snapshot", return_value=empty):
            snap = live_feed.fetch_live_candles("KRAKEN_BTCUSD", "1m", use_cache=False)
            self.assertEqual(snap["data_status"], "DISCONNECTED")
            self.assertEqual(snap["candles"], [])
            self.assertIsNone(snap["last_price"])
            self.assertFalse(snap["is_live"])
            with self.assertRaisesRegex(ValueError, "completed candle"):
                live_feed.quick_backtest("KRAKEN_BTCUSD", "1m")


class SpotStream(TestCase):
    def test_current_trade_refreshes_freshness_heartbeat_and_snapshot_do_not(self):
        client = spot.SpotFeed()
        self.addCleanup(client.close)
        series = client.series[KEY] = spot.Series()
        with patch.object(spot.time, "time", return_value=125), patch.object(
            spot.time, "monotonic", return_value=8,
        ):
            client._apply(
                {"method": "subscribe", "success": True, "result": {"symbol": PAIR, "interval": 1}},
                {KEY},
            )
            self.assertFalse(client._apply(frame(120, kind="snapshot"), {KEY}))
            self.assertFalse(client._apply({"channel": "heartbeat"}, {KEY}))
            self.assertEqual(client._snapshot(series, 1, 8, 125)["status"], "STALE")
            self.assertFalse(client._apply(frame(60), {KEY}))
            self.assertTrue(client._apply(frame(120, volume=8), {KEY}))
            self.assertFalse(client._apply(frame(120, volume=6), {KEY}))
        self.assertEqual(client._snapshot(series, 1, 8, 125)["status"], "LIVE")
        self.assertEqual(client._snapshot(series, 1, 8, 181)["status"], "STALE")
        self.assertEqual(client._snapshot(series, 1, 69, 125)["status"], "STALE")
        client._disconnect()
        state = client._snapshot(series, 1, 9, 125)
        self.assertEqual(state["status"], "DISCONNECTED")
        self.assertEqual(state["rows"][-1]["v"], 8)
        self.assertEqual(state["closed"], 0)

    def test_reconnect_resubscribes_and_rest_cache_is_shared(self):
        subscribed = []
        attempts = []
        received = threading.Event()
        backfill = threading.Event()
        loads = []

        def load(*key):
            loads.append(key)
            backfill.set()
            start = int(time.time()) // 60 * 60
            return [spot.bar(start - 60, 100, 103, 99, 102, 7, 1)]

        class Connection:
            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

            def send(self, text):
                subscribed.append(json.loads(text))

            def recv(self, timeout):
                if not getattr(self, "sent_ack", False):
                    self.sent_ack = True
                    return json.dumps({
                        "method": "subscribe", "success": True,
                        "result": {"symbol": PAIR, "interval": 1},
                    })
                if len(attempts) == 1:
                    raise OSError("connection dropped")
                if not received.is_set():
                    received.set()
                    return json.dumps(frame(int(time.time()) // 60 * 60))
                time.sleep(0.01)
                raise TimeoutError

        def connect(url, **_):
            attempts.append(url)
            return Connection()

        client = spot.SpotFeed(connector=connect, loader=load)
        self.addCleanup(client.close)
        with patch.object(spot, "backoff", return_value=0.02):
            client.snapshot(*KEY)
            self.assertTrue(received.wait(2))
            self.assertTrue(backfill.wait(2))
            deadline = time.monotonic() + 2
            while time.monotonic() < deadline:
                status = client.snapshot(*KEY)
                if status["status"] == "LIVE" and status["rest_age"] is not None:
                    break
                time.sleep(0.01)
            self.assertEqual(status["status"], "LIVE")
            self.assertEqual(attempts, [spot.WS_URL, spot.WS_URL])
            self.assertEqual(subscribed[0], subscribed[1])
            self.assertEqual(subscribed[0]["params"], {
                "channel": "ohlc", "symbol": [PAIR], "interval": 1, "snapshot": True,
            })
            self.assertEqual(loads, [KEY])
