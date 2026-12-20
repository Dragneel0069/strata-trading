"""Quant Lab signal timing, fills, controls and archive regression checks."""

import csv
import unittest
from unittest.mock import patch

from core.engine import Bar, Settings, Signals
from core.quant import (
    ENTRY_TIMES,
    ROOT,
    LabConfig,
    consensus,
    decisions,
    evaluate,
    history,
    premiums,
    price,
)


def candles(closes):
    return [
        Bar(f"2026-01-02T{hm}:00+05:30", v, v, v, v)
        for hm, v in zip(("09:15", *ENTRY_TIMES), closes)
    ]


class QuantSignals(unittest.TestCase):
    def test_signed_efficiency_and_neutral_exits(self):
        s = Signals(Settings(strategy="efficiency", er_period=3, er_threshold=0.6))
        self.assertEqual([s.update(b) for b in candles([100, 101, 102, 103])], [0, 0, 0, 1])
        self.assertEqual(s.value, 1)
        self.assertEqual(s.update(candles([100])[0]), 0)
        self.assertAlmostEqual(s.value, -0.2)
        self.assertEqual(s.exit_reason(1), "Direction reversed")
        self.assertEqual([s.update(b) for b in candles([99, 98, 98, 98, 98])], [-1, -1, -1, -1, 0])
        self.assertEqual(s.value, 0)

    def test_keltner_uses_ema_and_wilder_atr(self):
        s = Signals(Settings(strategy="keltner", kc_period=3, kc_width=1))
        self.assertEqual([s.update(b) for b in candles([100, 100, 103])], [0, 0, 1])
        self.assertAlmostEqual(s.value, 1.5)
        self.assertEqual(s.update(candles([101])[0]), 0)
        self.assertAlmostEqual(s.value, -0.25 / (4 / 3))
        self.assertEqual(s.exit_reason(1), "Channel center")

    def test_ties_and_minimum_confluence(self):
        self.assertEqual(consensus([1, -1, 0], 1), 0)
        self.assertEqual(consensus([-1, -1, 1], 2), -1)
        self.assertEqual(consensus([0, 1, 0], 2), 0)
        self.assertEqual(consensus([1, 1, 0], 2), 1)

    def test_config_rejects_duplicate_rules_and_impossible_windows(self):
        for change in [
            dict(rules=["ema", "ema"]),
            dict(rules=["ema"]),
            dict(required=3),
            dict(last_entry="15:15"),
            dict(first_entry="11:25", last_entry="11:20"),
            dict(start="2025-01-01"),
            dict(lower=70, upper=50),
            dict(period=100),
            dict(rules=["squeeze"], required=1, last_entry="11:00"),
            dict(unknown_rule=1),
        ]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                LabConfig(**change)

    def test_first_entry_cannot_depend_on_future_bars(self):
        cfg = LabConfig(rules=["efficiency", "roc"], er_period=2, roc_period=2)
        settings = {k: cfg.signal_config(k) for k in cfg.rules}
        for future in [[110, 111, 112], [70, 60, 40]]:
            bars = candles([100, 101, 102, *future])
            hits = decisions(bars, cfg, settings)
            self.assertEqual(hits["combined"], (2, 1, [1, 1]))
            later = cfg.model_copy(update={"first_entry": "09:35"})
            self.assertEqual(decisions(bars, later, settings)["combined"][0], 3)

    def test_missing_exit_never_triggers_fallback(self):
        day = "2026-01-02"
        cfg = LabConfig(expiry="mixed")
        bars = candles([100, 101, 102])
        q = dict(
            expiry=day, strike=100, token="1", in_source="test", in_open="4", out_open="", lot="65"
        )
        front = (day, "09:20", "CE", False)
        fallback = (day, "09:20", "CE", True)
        with patch("core.quant.premiums", return_value={front: q, fallback: dict(q, out_open="5")}):
            r = price(day, (0, 1, [1, 1]), bars, "index", cfg)
            self.assertFalse(r["fallback"])
            self.assertEqual(r["status"], "missing exit")
            self.assertNotIn("pnl", r)
            q["in_open"] = ""
            r = price(day, (0, 1, [1, 1]), bars, "index", cfg)
            self.assertTrue(r["fallback"])
            self.assertEqual(r["status"], "filled")
            self.assertEqual(
                price(day, (0, 1, [1, 1]), bars, "index", LabConfig())["status"], "missing entry"
            )


class ReplayArchive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with (ROOT / "web/intraday/summary.csv").open(encoding="utf-8-sig") as fh:
            cls.expected = {(r["market"], r["key"]): r for r in csv.DictReader(fh)}

    def test_archive_indices_and_strikes(self):
        data = history()["NIFTY"]
        self.assertEqual(len(data), 246)
        book = premiums()
        for day, (bars, _) in data.items():
            for i, t in enumerate(ENTRY_TIMES):
                for side in ["CE", "PE"]:
                    q = book[(day, t, side, False)]
                    self.assertEqual(int(q["strike"]), int((bars[i].close + 25) / 50) * 50)
                    self.assertGreaterEqual(q["expiry"], day)
                    self.assertIn(int(q["lot"]), [65, 75])

    def test_annual_results_match_independent_study(self):
        for mkt in ["NIFTY", "EXTENDED", "EURUSD", "USDJPY", "USDINR"]:
            cfg = LabConfig(
                market="NIFTY" if mkt == "EXTENDED" else mkt,
                expiry="mixed" if mkt == "EXTENDED" else "nearest",
                rules=["ema", "rsi", "bollinger"],
            )
            data = evaluate(cfg)
            for r in data["results"][1:]:
                ref = self.expected[mkt, r["key"]]
                for key, original in [
                    ("net", "net"),
                    ("missed", "unpriced"),
                    ("trades", "trades"),
                    ("cost", "total_cost"),
                    ("dd", "max_dd_pct"),
                    ("win", "win_pct"),
                ]:
                    with self.subTest(market=mkt, strategy=r["key"], stat=key):
                        self.assertEqual(r[key], float(ref[original]))
            combined = data["results"][0]
            self.assertEqual(len(combined["curve"]), len(data["days"]))
            self.assertEqual(len(combined["ledger"]), len({t["day"] for t in combined["ledger"]}))
            for t in combined["ledger"]:
                self.assertEqual(t["exit"], "15:15")
                self.assertEqual(t["side"] in ("Long", "CE"), consensus(t["votes"], 2) > 0)
                self.assertGreater(t["entry"], t["signal_bar"])
                self.assertEqual("pnl" in t, t["status"] == "filled")

    def test_drawdown_halt_and_missing_prices(self):
        cfg = LabConfig(rules=["ema"], required=1, halt=20)
        r = evaluate(cfg)["results"][0]
        ref = self.expected["NIFTY", "ema"]
        self.assertEqual(r["halt"], ref["halt_date"])
        self.assertEqual(r["net"], float(ref["net_with_halt"]))
        self.assertEqual(r["trades"], int(ref["trades_with_halt"]))
        self.assertEqual(r["ledger"][-1]["day"], r["halt"])
        self.assertEqual(r["ledger"][-1]["equity"], r["curve"][-1])
        regular = evaluate(LabConfig())["results"][0]
        missed = next(t for t in regular["ledger"] if t["status"] != "filled")
        only = evaluate(LabConfig(start=missed["day"], end=missed["day"]))["results"][0]
        self.assertEqual(
            (only["missed"], only["trades"], only["win"], only["net"]), (1, 0, None, 0)
        )

    def test_short_and_long_use_adverse_prices(self):
        run = evaluate(LabConfig(market="USDJPY", rules=["ema"], required=1, slip=2))["results"][0]
        self.assertEqual({t["side"] for t in run["ledger"]}, {"Short", "Long"})
        for t in run["ledger"]:
            sign = 1 if t["side"] == "Long" else -1
            self.assertGreater(sign * (t["buy"] - t["raw_entry"]), 0)
            self.assertLess(sign * (t["sell"] - t["raw_exit"]), 0)
            self.assertGreater(t["cost"], 0)
            self.assertEqual(
                t["pnl"], round(sign * 9500 * (t["sell"] - t["buy"]) / t["raw_exit"], 2)
            )

    def test_smc_and_quant_replay_in_partial_interval(self):
        run = evaluate(
            LabConfig(
                market="EURUSD",
                start="2026-12-01",
                rules=["bos", "nr7", "ema"],
                first_entry="11:00",
                last_entry="13:30",
            )
        )
        self.assertEqual(len(run["results"]), 4)
        for r in run["results"]:
            for t in r["ledger"]:
                self.assertTrue("11:00" <= t["entry"] <= "13:30")
                self.assertGreaterEqual(t["day"], "2026-12-01")
        with self.assertRaisesRegex(ValueError, "No complete sessions"):
            evaluate(LabConfig(market="USDINR", end="2026-01-01"))
