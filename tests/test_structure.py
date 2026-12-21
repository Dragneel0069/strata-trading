import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

from core import structure as desk
from core.engine import Bar


class TestStructure(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 18, 10, 22, tzinfo=desk.IST)
        self.pairs = [dict(strike=25650, ce="CE", pe="PE")]
        base = dict(timestamp=self.now.isoformat(), last_price=110, oi=6500)
        self.quotes = {
            desk.INDEX: dict(base, last_price=25660),
            desk.VIX: dict(base, last_price=13.5),
            "NSE:NIFTY BANK": dict(base, last_price=101, ohlc={"close": 100}),
            "NFO:CE": dict(base, depth={"buy": [{"price": 100}], "sell": [{"price": 101}]}),
            "NFO:PE": dict(base),
            "NFO:FUT": dict(base, last_price=25670),
        }

    def snap(self):
        return desk.snapshot(self.quotes, self.pairs, "FUT", self.now)

    def test_archive(self):
        r = desk.archive("2026-12-18")
        self.assertEqual(len(r["frames"]), 72)
        self.assertEqual(r["frames"][-1]["time"], "15:15")
        self.assertEqual(r["frames"][12]["time"], "10:20")
        self.assertAlmostEqual(r["frames"][12]["close"], 25659.75)
        self.assertFalse(any("chain" in b for b in r["frames"]))
        with self.assertRaises(ValueError):
            desk.archive("2000-01-01")

    def test_offline(self):
        with patch.object(desk.feeds, "availability", return_value={"kite": False}):
            with self.assertRaisesRegex(ValueError, "offline"):
                desk.kite()

    def test_closed_only(self):
        bars = [Bar("2026-12-18T03:45:00", 100, 101, 98, 99),
                Bar("2026-12-18T03:50:00", 99, 102, 98, 100)]
        with patch.object(desk.feeds, "kite_history", return_value=bars):
            close = self.now.replace(hour=9, minute=20)
            desk.index_session.cache_clear()
            self.addCleanup(desk.index_session.cache_clear)
            rows = desk.index_session(close.date(), close)
            self.assertEqual([r["time"] for r in rows], ["09:20"])
            with self.assertRaisesRegex(ValueError, "last completed"):
                desk.index_session(close.date(), close + timedelta(minutes=10))

    def test_snapshot(self):
        s = self.snap()
        self.assertEqual(s["chain"][0]["call"]["ask"], 101)
        self.assertEqual(s["chain"][0]["put"]["oi"], 6500)
        self.assertIsNone(s["chain"][0]["put"]["bid"])
        self.assertEqual(s["future"]["price"], 25670)
        self.assertEqual(s["vix"], 13.5)
        self.assertEqual(s["sectors"][0]["name"], "Bank")
        self.assertAlmostEqual(s["sectors"][0]["change"], 1)

    def test_missing_or_stale(self):
        self.quotes["NFO:FUT"]["timestamp"] = (self.now - timedelta(minutes=1)).isoformat()
        self.assertNotIn("future", self.snap())
        self.quotes["NFO:PE"].pop("timestamp")
        with self.assertRaisesRegex(ValueError, "chain"):
            self.snap()
        del self.quotes[desk.INDEX]
        with self.assertRaisesRegex(ValueError, "stale"):
            self.snap()
