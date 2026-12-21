import json
import os
import struct
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from pydantic import ValidationError

import app
from core import market_data as md
from core.recorder import Recorder, Start
from qa.flow_fixture import seed


def packet(token=222):
    data = bytearray(184)
    struct.pack_into(">5I", data, 0, token, 2563080, 65, 2560000, 6000)
    struct.pack_into(">4I", data, 48, 4550, 5020, 3000, 1797650000)
    for i in range(5):
        struct.pack_into(">II", data, 64 + i * 12, 65, 2563000 - i * 5)
        struct.pack_into(">II", data, 124 + i * 12, 130, 2563100 + i * 5)
    return struct.pack(">HH", 1, len(data)) + data


class MarketData(unittest.TestCase):
    def test_full_packet_quotes_are_not_fills(self):
        (event,) = md.decode_kite(packet(), 222)
        self.assertEqual(event["kind"], "book")
        self.assertEqual(event["oi"], 4550)
        self.assertEqual(event["price"], 25630.8)
        self.assertEqual(event["bids"][-1], [25629.8, 65])
        self.assertEqual(event["asks"][0], [25631, 130])
        self.assertNotIn("side", event)
        self.assertEqual(md.decode_kite(packet(), 333), [])
        self.assertEqual(md.decode_kite(b"0", 222), [])
        with self.assertRaises(ValueError):
            md.decode_kite(packet()[:-1], 222)

    @patch.dict(os.environ, KITE_API_KEY="key", KITE_ACCESS_TOKEN="test")
    @patch("websockets.sync.client.connect")
    @patch.object(md.feeds, "kite_get", return_value={"NFO:DEC": dict(instrument_token=222)})
    @patch.object(md.nifty_data, "kite_contracts", return_value=([], "DEC"))
    def test_kite_read_only_subscription(self, contracts, quote, connect):
        ws = connect.return_value.__enter__.return_value
        ws.recv.side_effect = [b"0", packet()]
        stop = threading.Event()
        rows = []

        def receive(batch):
            rows.extend(batch)
            stop.set()

        with patch.object(md, "datetime") as dt:
            dt.now.return_value.strftime.return_value = "10:15"
            md.kite_stream(stop, receive)
        self.assertEqual(
            [json.loads(c.args[0]) for c in ws.send.call_args_list],
            [{"a": "subscribe", "v": [222]}, {"a": "mode", "v": ["full", [222]]}],
        )
        self.assertEqual(rows[0]["symbol"], "DEC")

    def test_vantage_ignores_unchanged_last_and_subsecond_overlap(self):
        mt = MagicMock(TICK_FLAG_BUY=32, TICK_FLAG_SELL=64, TICK_FLAG_LAST=8)
        mt.account_info.return_value.company = "Vantage"
        mt.account_info.return_value.server = "demo"
        r = dict(bid=10, ask=11, last=11, volume_real=4, flags=2, time_msc=1797650000000)
        mt.copy_ticks_range.return_value = [
            r,
            dict(r, flags=40),
            dict(r, flags=72, time_msc=r["time_msc"] + 1980),
        ]
        state = {}
        with (
            patch.dict(sys.modules, MetaTrader5=mt),
            patch.object(md, "millis", return_value=r["time_msc"] + 2000),
        ):
            batch = md.mt5("XAUUSD", state)
            self.assertEqual([e["kind"] for e in batch], ["quote", "quote", "trade"])
            self.assertEqual(batch[-1]["side"], "buy")
            self.assertEqual(md.mt5("XAUUSD", state), [])
            mt.account_info.return_value.company = "Other"
            with self.assertRaises(ValueError):
                md.mt5("XAUUSD", state)
        self.assertEqual(mt.shutdown.call_count, 3)
        mt.order_send.assert_not_called()

    def test_cursor_and_classification(self):
        state = {}
        trades = dict(
            result={"XXBTZUSD": [["101", "2.5", 1797650000, "s", "m", "", 9]], "last": "123"}
        )
        book = dict(result={"XXBTZUSD": dict(bids=[[100, 1]], asks=[[101, 2]])})
        with patch.object(
            md.feeds, "get_json", side_effect=[trades, book, trades, ValueError()]
        ) as get:
            rows = md.kraken("BTC/USD", state)
            self.assertEqual(state, dict(since="123"))
            self.assertEqual(rows[0]["side"], "sell")
            self.assertEqual(rows[1]["kind"], "book")
            with self.assertRaises(ValueError):
                md.kraken("BTC/USD", state)
            self.assertIn("since=123", get.call_args_list[2].args[0])


class Recording(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "market.sqlite3"
        self.rec = Recorder(self.path)

    def test_closed_candles_never_take_later_snapshot(self):
        session = seed(self.path).replay(1)
        first, second, third = session["frames"]
        self.assertNotIn("chain", first)
        self.assertEqual(second["chain"][0]["call"]["oi"], 1000)
        self.assertEqual(third["chain"][0]["call"]["oi"], 1001)
        self.assertIn("09:29:50", third["observed"])
        self.assertEqual(len(self.rec.read()["events"]), 100)
        self.assertEqual(len(self.rec.read(1, 0)["events"]), 2500)

    def test_persistence_sorting_and_duplicate_trades(self):
        key = self.rec.create("kraken", "BTC/USD")
        trade = dict(id="8", kind="trade", price=2, t=2000, side="buy", size=3)
        self.rec.append(key, [trade, dict(trade, t=1000, id="9"), trade])
        old = Recorder(self.path).read(key)
        self.assertEqual(old["total"], 2)
        self.assertEqual([e["id"] for e in old["events"]], ["9", "8"])
        self.assertIsNone(old["active"])
        with self.assertRaises(ValueError):
            self.rec.replay(key)
        with self.assertRaises(ValueError):
            self.rec.read(key + 1)

    def test_reconnect_single_writer_and_stop(self):
        waiting = threading.Event()

        def feed(symbol, state):
            if not waiting.is_set():
                waiting.set()
                raise TimeoutError("sensitive upstream error")
            return [dict(kind="quote", bid=100, ask=120, t=md.millis())]

        with patch.object(md, "kraken", side_effect=feed):
            cfg = Start(source="kraken", symbol="BTC/USD")
            key = self.rec.begin(cfg)
            self.addCleanup(self.rec.stop.set)
            self.assertTrue(waiting.wait(4))
            with self.assertRaises(ValueError):
                self.rec.begin(cfg)
            with self.assertRaises(ValueError):
                self.rec.halt(key + 1)
            for _ in range(100):
                self.assertNotIn("sensitive", self.rec.message)
                if self.rec.read()["total"]:
                    break
                self.rec.stop.wait(0.05)
            self.rec.halt(key)
            self.rec.worker.join(3)
            saved = self.rec.read()
            self.assertEqual(saved["total"], 1)
            self.assertEqual(saved["run"]["retries"], 1)
            self.assertIsNone(saved["active"])

    def test_local_access_only(self):
        with self.assertRaises(ValidationError):
            Start(source="mt5", symbol="BTCUSD", suffix="<bad>")
        with self.assertRaises(ValueError):
            self.rec.begin(Start(source="kraken", symbol="NIFTY"))
        with patch.object(md.feeds, "availability", return_value={"kite": False, "mt5": False}):
            for src in ("kite", "mt5"):
                with self.assertRaisesRegex(ValueError, "offline"):
                    self.rec.begin(Start(source=src, symbol=md.MARKETS[src][0]))
        for host, name in [("192.0.2.1", "localhost"), ("127.0.0.1", "invalid.example")]:
            with self.assertRaises(ValueError):
                app.local_tape(
                    SimpleNamespace(
                        client=SimpleNamespace(host=host), url=SimpleNamespace(hostname=name)
                    )
                )
        self.assertFalse(self.path.exists())
