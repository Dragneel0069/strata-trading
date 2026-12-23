"""Offline checks for the gold perpetual replay. No Kraken account or network needed."""

from datetime import date, datetime, timedelta
from unittest import TestCase
from unittest.mock import patch

from core import kraken as kr
from core import kraken_feed as feed


class DataIntegrity(TestCase):
    def test_closed_sessions_only(self):
        now = datetime(2026, 12, 18, 15, 21, tzinfo=feed.IST)
        self.assertEqual(feed.latest(now), date(2026, 12, 17))
        self.assertEqual(feed.latest(now + timedelta(minutes=1)), now.date())

    def test_paginated_trades_deduplicate_and_filter_boundaries(self):
        def execution(t):
            return {
                "event": {
                    "Execution": {
                        "execution": {
                            "uid": str(t),
                            "timestamp": t,
                            "takerOrder": {"tradeable": feed.SYMBOL, "direction": "Buy"},
                            "price": 3010.5,
                            "quantity": 0.75,
                        }
                    }
                }
            }

        pages = [
            ({"elements": [execution(10), execution(11)]}, "more"),
            ({"elements": [execution(11), execution(12), execution(13)]}, None),
        ]
        with patch.object(feed, "get", side_effect=pages) as get:
            self.assertEqual(
                feed.executions(10, 13), [(t, 3010.5, 0.75, True) for t in range(10, 13)]
            )
            self.assertEqual(get.call_args.kwargs["continuation_token"], "more")

    def test_taker_volume_and_missing_data(self):
        day = date(2026, 12, 18)
        t = feed.ms_start(day)
        marks = [
            dict(time=t + i * feed.STEP, open=1, close=1, high=2, low=1, volume=0)
            for i in range(73)
        ]
        rates = {m["time"] // feed.HOUR * feed.HOUR: 0.1 for m in marks}
        trades = [(t + 700, 1, 0.5, True), (t + 900, 2, 1.5, False)]
        with self.assertRaisesRegex(ValueError, "volume mismatch"):
            feed.build(day, marks, marks, trades, rates)
        marks[0]["volume"] = 2
        b = feed.build(day, marks, marks, trades, rates)
        self.assertEqual(
            [b[0][v] for v in ["buy", "sell", "first", "delay", "count"]], [0.5, 1.5, 1, 700, 2]
        )
        self.assertIsNone(b[1]["first"])
        with self.assertRaises((ValueError, KeyError)):
            feed.build(day, marks, marks, trades, {})

    def test_network_failure_preserves_archive(self):
        saved = kr.archive()
        old = saved["updated"]
        with (
            patch.object(kr, "_refreshed", None),
            patch.object(kr, "_refresh_error", None),
            patch.object(kr, "_refresh_failures", 0),
            patch.object(feed, "funding", side_effect=OSError("no network")),
        ):
            with self.assertRaisesRegex(ValueError, "previous snapshot"):
                kr.refresh()
        self.assertEqual(saved["updated"], old)


class GoldReplay(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = feed.bundle()
        cls.cfg = kr.Replay(start="2026-08-06", end="2026-12-19")

    def test_verified_data(self):
        days = self.base["days"]
        self.assertEqual(len(days), 135)
        self.assertEqual(sum(b["count"] for bars in days.values() for b in bars), 41676)
        for bars in days.values():
            self.assertEqual(len(bars), 73)
            for b in bars:
                self.assertEqual(b["count"] > 0, b["first"] is not None)
                self.assertGreaterEqual(b["h"], max(b["o"], b["c"]))
                self.assertLessEqual(b["l"], min(b["o"], b["c"]))

    def test_independent_ledger_and_coverage(self):
        with patch.object(kr, "archive", return_value=self.base):
            for model, count, skipped in [("mark", 95, 0), ("print", 41, 54)]:
                cfg = self.cfg.model_copy(update={"model": model})
                result = kr.run(cfg)
                self.assertEqual(result["gaps"], ["2026-10-30"])
                self.assertEqual(len(result["days"]), 96)
                self.assertEqual(result["stats"]["trades"], count)
                self.assertEqual(result["stats"]["missed"], skipped)
                equity = 10000
                for session in result["days"]:
                    row = session["trade"]
                    bars = session["bars"]
                    if row["status"] != "Closed":
                        self.assertNotIn("pnl", row)
                        continue
                    i = row["entry"]
                    self.assertEqual(i, row["signal"] + 1)
                    self.assertTrue(0 < i < 72)
                    self.assertEqual(session["votes"][i - 1].count(row["sign"]) >= 2, True)
                    for earlier in session["votes"][: i - 1]:
                        self.assertTrue(earlier.count(1) < 2 and earlier.count(-1) < 2)
                    ref = "first" if model == "print" else "o"
                    sign = row["sign"]
                    px = bars[i][ref] * (1 + sign / 10000)
                    exit_px = bars[-1][ref] * (1 - sign / 10000)
                    equity += round(
                        sign * (exit_px - px) - (px + exit_px) * 0.0005 - row["funding"], 6
                    )
                    self.assertAlmostEqual(equity, row["balance"], 5)
                self.assertAlmostEqual(equity - 10000, result["stats"]["net"], 5)

    def test_funding_prorates_fractional_periods(self):
        bars = [dict(rate=1) for _ in range(73)]
        self.assertAlmostEqual(kr.funding_cost(bars, 12, 30000, 90000, 1, 2), 2 * (5 + 1 / 60))
        self.assertAlmostEqual(kr.funding_cost(bars, 12, 0, 0, -1, 0.5), -2.5)
        bars[72]["rate"] = 2
        self.assertAlmostEqual(kr.funding_cost(bars, 71, 0, 60000, 1, 1), 7 / 60)

    def test_late_changes_cannot_change_earlier_signals(self):
        day = "2026-12-18"
        bars = self.base["days"][day]
        after = [*bars[:30], *[dict(b, o=2, h=2, l=2, c=2, buy=55.0, sell=1.0) for b in bars[30:]]]
        for keys in [["channel", "regression", "nr7"], ["delta", "sweep", "fvg"]]:
            self.assertEqual(kr.signals(day, bars, keys)[:30], kr.signals(day, after, keys)[:30])

    def test_invalid_settings(self):
        for key in [
            dict(required=4),
            dict(rules=["ema", "ema"]),
            dict(rules=["book"]),
            dict(size=0.0001),
            dict(fee=-1),
            dict(model="live"),
            dict(start="2026-08-05"),
        ]:
            with self.assertRaises(ValueError):
                kr.Replay(**{**self.cfg.model_dump(), **key})
