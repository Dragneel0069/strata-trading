"""Known signal values, time ordering, comparison and replay regressions."""

import json
import unittest
from dataclasses import replace
from datetime import datetime, timedelta
from math import sqrt

from app import Session, apply_strategy, compare
from core import nifty_data as nfo
from core.engine import Bar, Settings, Signals, simulate
from core.strategies import PRICE_STRATEGIES


def nifty(**changes):
    return Settings.model_validate(
        {
            **nfo.options_init()["defaults"],
            "source": "sample",
            "expiry": nfo.DEMO_EXPIRY,
            "start": nfo.DEMO_DAY,
            "end": nfo.DEMO_DAY,
            **changes,
        }
    )


def bar(i, close, high=None, low=None):
    t = datetime.fromisoformat(nfo.DEMO_DAY + "T09:15") + timedelta(minutes=5 * i)
    return Bar(t.isoformat(), close, high or close, low or close, close)


def feed(signal, closes):
    return [signal.update(bar(i, p)) for i, p in enumerate(closes)]


class QuantRules(unittest.TestCase):
    def test_opening_range_uses_clock_and_freezes_first_three_bars(self):
        rule = Signals(nifty(strategy="orb", opening_minutes=15, opening_buffer=10))
        self.assertEqual(rule.update(bar(0, 100, 102, 98)), 0)
        self.assertEqual(rule.update(bar(1, 100)), 0)
        self.assertEqual(rule.update(bar(2, 101)), 0)
        self.assertIsNone(rule.value)
        self.assertEqual(rule.update(bar(3, 102.05, 106)), 0)
        self.assertEqual(rule.update(bar(4, 103)), 1)
        self.assertEqual(rule.update(bar(5, 100)), 0)
        self.assertEqual(rule.exit_reason(1), "Range midpoint")
        self.assertEqual(rule.update(bar(6, 97)), -1)

    def test_donchian_excludes_current_bar_and_uses_extremes(self):
        rule = Signals(Settings(strategy="channel", channel_period=2))
        rule.update(bar(0, 100, 105, 98))
        rule.update(bar(1, 100, 102, 99))
        self.assertEqual(rule.update(bar(2, 104)), 0)
        self.assertEqual(rule.update(bar(3, 105, 110)), 1)
        self.assertEqual(rule.update(bar(4, 103)), -1)

    def test_macd_signal_is_seeded_after_slow_ema(self):
        rule = Signals(Settings(strategy="macd", macd_fast=2, macd_slow=3, macd_signal=2))
        self.assertEqual(feed(rule, [100, 100, 103]), [0, 0, 0])
        self.assertIsNone(rule.value)
        self.assertEqual(rule.update(bar(3, 106)), 1)
        self.assertAlmostEqual(rule.value, 5 / 36)
        self.assertEqual(rule.update(bar(4, 100)), -1)

    def test_supertrend_wilder_true_range_and_direction_changes(self):
        rule = Signals(Settings(strategy="supertrend", atr_period=2, atr_factor=1))
        rule.update(bar(0, 100, 101, 99))
        self.assertEqual(rule.update(bar(1, 105, 106, 104)), 1)
        # TR = 2, 6, including the gap. Initial lower band is 105 - 4.
        self.assertEqual(rule.value, 101)
        self.assertEqual(rule.update(bar(2, 100, 101, 99)), -1)
        self.assertEqual(rule.value, 105)
        self.assertEqual(rule.update(bar(3, 108)), 1)

    def test_bollinger_population_sigma_and_mean_exit(self):
        rule = Signals(Settings(strategy="bollinger", band_period=3, band_width=1.2))
        self.assertEqual(feed(rule, [100, 100, 97]), [0, 0, 1])
        self.assertAlmostEqual(rule.value, -sqrt(2))
        self.assertIsNone(rule.exit_reason(1))
        self.assertEqual(rule.update(bar(3, 98.5)), 0)
        self.assertEqual(rule.exit_reason(1), "Return to mean")
        self.assertEqual(rule.update(bar(4, 110)), -1)

    def test_roc_distinguishes_weak_momentum_from_exit(self):
        rule = Signals(Settings(strategy="roc", roc_period=2, roc_percent=2))
        self.assertEqual(feed(rule, [100, 102, 103, 103]), [0, 0, 1, 0])
        self.assertIsNone(rule.exit_reason(1))
        self.assertEqual(rule.update(bar(4, 102)), 0)
        self.assertEqual(rule.exit_reason(1), "Momentum faded")
        self.assertEqual(rule.update(bar(5, 95)), -1)

    def test_regression_signed_fit_and_filter(self):
        for closes, vote in [([1, 2, 4, 8], 1), ([8, 4, 2, 1], -1), ([1, 2, 1, 2], 0)]:
            rule = Signals(Settings(strategy="regression", regression_period=4, min_r2=0.9))
            self.assertEqual(feed(rule, closes), [0, 0, 0, vote])
            self.assertAlmostEqual(rule.value, vote or 0.2)

    def test_cusum_scales_shock_by_prior_returns_then_resets(self):
        for shock, vote in [(130, 1), (70, -1)]:
            rule = Signals(Settings(strategy="cusum", vol_period=3, cusum_limit=5))
            self.assertEqual(feed(rule, [100, 101, 100, 101, shock]), [0, 0, 0, 0, vote])
            self.assertEqual(rule.update(bar(5, shock)), 0)
            self.assertEqual(rule.value, 0)

    def test_flat_series_no_artificial_signals(self):
        for strategy in PRICE_STRATEGIES:
            if strategy in ("ema", "rsi"):
                continue
            with self.subTest(strategy=strategy):
                rule = Signals(nifty(strategy=strategy))
                self.assertEqual(feed(rule, [100] * 30), [0] * 30)
                self.assertIsNotNone(rule.value)

    def test_settings_reject_invalid_lookbacks_and_thresholds(self):
        for params in [
            dict(strategy="macd", macd_fast=15, macd_slow=15),
            dict(strategy="orb", opening_minutes=17),
            dict(strategy="orb", square_off="09:35"),
            dict(strategy="regression", min_r2=1.01),
            dict(strategy="roc", roc_percent=0),
        ]:
            with self.subTest(params=params), self.assertRaises(ValueError):
                nifty(**params)
        with self.assertRaisesRegex(ValueError, "NIFTY"):
            Settings(strategy="orb")


class StrategyReplays(unittest.TestCase):
    def test_all_rules_on_three_timeframes_reconcile(self):
        for interval in ("1m", "5m", "15m"):
            rows, name = nfo.history(nifty(interval=interval), None)
            for strategy in PRICE_STRATEGIES:
                with self.subTest(strategy=strategy, interval=interval):
                    cfg = nifty(strategy=strategy, interval=interval)
                    result = simulate(cfg, rows)
                    self.assertIsNone(result["position"])
                    self.assertTrue(result["signal_ready"])
                    for trade in result["trades"]:
                        self.assertEqual(trade["entry"][:10], trade["exit"][:10])
                        self.assertGreater(trade["fee"], 0)

    def test_signal_and_fills_before_a_changed_suffix_are_identical(self):
        rows, _ = nfo.history(nifty(), None)
        altered = rows[:40] + [replace(r, opening=25600, close=25600, high=25600, low=25600) for r in rows[40:]]
        for strategy in PRICE_STRATEGIES:
            with self.subTest(strategy=strategy):
                cfg = nifty(strategy=strategy)
                a, b = simulate(cfg, rows), simulate(cfg, altered)
                self.assertEqual(a["curve"][:40], b["curve"][:40])

                def earlier_events(res):
                    return [e for e in res["events"] if e["t"] < rows[40].t]

                self.assertEqual(earlier_events(a), earlier_events(b))

    def test_opening_range_rejects_missing_open(self):
        cfg = nifty(strategy="orb")
        rows, _ = nfo.history(cfg, None)
        with self.assertRaisesRegex(ValueError, "09:15"):
            simulate(cfg, rows[1:])

    def test_opening_range_rejects_a_missing_candle(self):
        cfg = nifty(strategy="orb")
        rows, _ = nfo.history(cfg, None)
        with self.assertRaisesRegex(ValueError, "Missing NIFTY candles"):
            simulate(cfg, rows[:1] + rows[2:])

    def test_comparison_reports_untradeable_window(self):
        obj = Session()
        cfg = nifty(square_off="10:05")
        rows, name = nfo.history(cfg, None)
        obj.runs["saved"] = (cfg, rows, name, 0, "now")
        results = {r["strategy"]: r for r in compare("saved", obj)["results"]}
        self.assertIn("No time to fill", results["macd"]["error"])
        self.assertIn("stats", results["orb"])

    def test_csv_extremes_validation_and_close_only_fallback(self):
        cfg = nifty(strategy="channel", selection="fixed")
        rows, _ = nfo.history(cfg, None)
        original = rows[:20]
        text = nfo.export(original)
        self.assertIn("index_high,index_low", text)
        self.assertEqual(nfo.parse_csv(text), original)
        with self.assertRaisesRegex(ValueError, "index_low"):
            nfo.parse_csv(text.replace("index_low", "other"))
        with self.assertRaises(ValueError):
            replace(original[0], high=1)
        observed = [replace(r, high=None, low=None) for r in original]
        self.assertTrue(simulate(cfg, nfo.parse_csv(nfo.export(observed)))["sampled_range"])

    def test_compare_preserves_inputs_and_marks_short_series(self):
        obj = Session()
        cfg = nifty(band_period=200, roc_percent=100, macd_fast=4, slip=12, lots=2)
        rows, name = nfo.history(cfg, None)
        obj.runs["saved"] = (cfg, rows, name, 0, "now")
        results = {r["strategy"]: r for r in compare("saved", obj)["results"]}
        self.assertEqual(set(results), set(PRICE_STRATEGIES))
        self.assertEqual(list(obj.runs), ["saved"])
        self.assertIn("observations", results["bollinger"]["error"])
        self.assertEqual(results["roc"]["trades"], 0)
        self.assertIsNone(results["roc"]["stats"]["win_rate"])
        selected = json.loads(apply_strategy("saved", "macd", obj).body)
        self.assertEqual(selected["stats"], results["macd"]["stats"])
        self.assertEqual(selected["config"], {**cfg.model_dump(mode="json"), "strategy": "macd"})
        self.assertIs(obj.runs[selected["id"]][1], rows)

    def test_cash_exit_on_momentum_fade_uses_following_open(self):
        cfg = Settings(strategy="roc", roc_period=1, roc_percent=2, slip=0, fee=0)
        rows = [bar(i, p) for i, p in enumerate([100, 104, 105, 104, 103, 105])]
        trade = simulate(cfg, rows)["trades"][0]
        self.assertEqual(
            (trade["buy"], trade["sell"], trade["reason"]), (105, 103, "Momentum faded")
        )


if __name__ == "__main__":
    unittest.main()
