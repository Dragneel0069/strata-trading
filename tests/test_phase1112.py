"""Temporal isolation, accounting and deterministic resampling checks."""

import unittest
from random import Random
from unittest.mock import patch

from pydantic import ValidationError

from core import research
from core.quant import LabConfig
from core.validation import Simulation, Walk, quantiles, simulate, walk

DAYS = [f"2026-04-{i:02}" for i in range(1, 17)]


def grid(**changes):
    args = dict(
        config=LabConfig(rules=["ema"], required=1), axes={"fast": [3, 5]}, folds=2, min_trades=1
    )
    return Walk(**(args | changes))


def observations(day, amount):
    if amount is None:
        return {"day": day, "status": "missing entry"}
    return {"day": day, "status": "filled", "pnl": amount, "cost": 1, "fallback": False}


def evaluate(request, payoff):
    def observe(cfg, days):
        return {d: observations(d, payoff(cfg.fast, DAYS.index(d))) for d in days}

    with (
        patch.object(research, "dates_for", return_value=set(DAYS)),
        patch.object(research, "observe", side_effect=observe),
    ):
        return walk(request)


class OutOfSample(unittest.TestCase):
    def test_default_request_matches_browser_and_covers_uneven_windows(self):
        data = walk(Walk(config=grid().config, axes={"fast": [3, 5, 8], "slow": [13, 21, 34]}))
        self.assertEqual([f["calendar"] for f in data["folds"]], [30, 31, 31, 31])
        self.assertEqual(data["test"]["calendar"], 123)
        self.assertEqual(data["test"]["sessions"], 76)
        self.assertEqual(data["test"]["net"], 20902.44)
        self.assertEqual(data["test"]["dd"], 19.45)
        self.assertEqual(len(set(data["test"]["days"])), 76)
        self.assertTrue(all(t["exit"] == "15:15" for t in data["test"]["ledger"]))
        self.assertAlmostEqual(sum(f["net"] for f in data["folds"]), data["test"]["net"])
        self.assertEqual(data["test"]["curve"][-1], 120902.44)

    def test_last_test_never_enters_selection(self):
        def payoff(k, i):
            if i < 8:
                return 2 if k == 3 else 1
            if i < 12:
                return 50 if k == 5 else -10
            return scenario

        results = []
        for scenario in [-120, 220]:
            results.append(evaluate(grid(), payoff))
        self.assertEqual(results[0]["folds"][1]["ranking"], results[1]["folds"][1]["ranking"])
        for out in results:
            self.assertEqual([f["winner"]["fast"] for f in out["folds"]], [3, 5])
            self.assertEqual(out["test"]["days"], DAYS[8:])
            self.assertEqual([r["candidate"] for r in out["test"]["ledger"]], [1] * 4 + [2] * 4)
            self.assertEqual(out["folds"][0]["net"], -40)
        self.assertNotEqual(results[0]["test"]["net"], results[1]["test"]["net"])

    def test_no_future_dates_visible_at_selection(self):
        observed = []
        original = research.rank_training

        def rank(request, candidates, train, rows):
            self.assertLessEqual(max(observed), train[-1])
            self.assertTrue(all(set(r).issubset(train) for r in rows))
            return original(request, candidates, train, rows)

        def payoff(k, i):
            observed.append(DAYS[i])
            return 1

        with patch.object(research, "rank_training", side_effect=rank) as fn:
            evaluate(grid(folds=4), payoff)
            self.assertEqual(fn.call_count, 4)

    def test_rolling_discards_old_observations_and_gaps(self):
        def payoff(k, i):
            if i == 0 and k == 5:
                return None
            if i < 4:
                return 1000 if k == 3 else 1
            return 10 if k == 5 else 1

        rolling = evaluate(grid(window="rolling"), payoff)["folds"]
        expanding = evaluate(grid(), payoff)["folds"]
        self.assertEqual(rolling[1]["train_start"], DAYS[4])
        self.assertEqual(rolling[1]["train_calendar"], 8)
        self.assertEqual(rolling[1]["train_excluded"], {})
        self.assertEqual(expanding[1]["train_excluded"], {DAYS[0]: {"2": "missing entry"}})
        self.assertEqual(expanding[1]["winner"]["fast"], 3)
        self.assertEqual(rolling[1]["winner"]["fast"], 5)

    def test_unpriced_window_never_becomes_zero_return(self):
        def payoff(k, i):
            if 8 <= i < 12 and k == 3:
                return None
            return 10 if k == 3 else 1

        data = evaluate(grid(), payoff)
        self.assertIsNone(data["folds"][0]["net"])
        self.assertEqual(data["folds"][0]["sessions"], 0)
        self.assertEqual(data["test"]["days"], DAYS[12:])
        self.assertEqual(data["test"]["net"], 40)
        with self.assertRaisesRegex(ValueError, "No priced"):
            evaluate(grid(), lambda k, i: 1 if i < 8 else None)

    def test_one_paisa_below_peak_drawdown_does_not_halt(self):
        cfg = LabConfig(rules=["ema"], required=1, halt=1)
        data = evaluate(grid(config=cfg), lambda k, i: -1000 if i == 9 else 1)
        self.assertIsNone(data["test"]["halt"])
        self.assertEqual(data["folds"][1]["trades"], 4)
        self.assertEqual(data["test"]["curve"][-1], 99007)

    def test_no_resets_after_drawdown_halt(self):
        cfg = LabConfig(rules=["ema"], required=1, halt=1)
        # First test close sets a 100001 peak. Exactly 1% is 1000.01.
        data = evaluate(grid(config=cfg), lambda k, i: -1000.01 if i == 9 else 1)
        self.assertEqual(data["test"]["halt"], DAYS[9])
        self.assertTrue(data["folds"][1]["halted"])
        self.assertEqual(data["folds"][1]["trades"], 0)
        self.assertEqual(data["test"]["curve"][-1], 99000.99)

    def test_bad_folds_or_insufficient_history(self):
        for invalid in (dict(folds=1), dict(folds=9), dict(window="future"), dict(train_pct=99)):
            with self.subTest(values=invalid), self.assertRaises(ValidationError):
                grid(**invalid)
        with self.assertRaisesRegex(ValueError, "two sessions"):
            evaluate(grid(folds=5), lambda k, i: 0)
        with self.assertRaisesRegex(ValueError, "Window 1"):
            evaluate(grid(min_trades=10), lambda k, i: 1)


class SimulatedRisk(unittest.TestCase):
    def run_simulation(self, changes, **settings):
        return simulate(
            Simulation(**({"paths": 100, "horizon": 10, "changes": changes} | settings))
        )

    def test_fixed_size_and_threshold_is_a_measurement(self):
        up = self.run_simulation([1] * 10)
        self.assertEqual(up["returns"], {"p05": 10, "p50": 10, "p95": 10})
        self.assertEqual(up["loss_pct"], 0)
        self.assertEqual(up["breach_pct"], 0)
        down = self.run_simulation([-2] * 10, threshold=10)
        self.assertEqual(down["loss_pct"], 100)
        self.assertEqual(down["breach_pct"], 100)
        self.assertEqual(down["paths"][0]["breach_day"], 5)
        self.assertEqual(down["paths"][0]["drawdown"], 20)
        self.assertEqual(down["bands"][-1]["p50"], 80)

    def test_depletion_keeps_triggering_loss_then_freezes(self):
        r = self.run_simulation([-30] * 10)
        self.assertEqual(r["depleted_pct"], 100)
        self.assertTrue(all(p["depleted_day"] == 4 for p in r["paths"]))
        self.assertEqual(r["drawdowns"]["p50"], 120)
        self.assertEqual([b["p05"] for b in r["bands"]][3:], [-20] * 7)

    def test_seed_controls_whole_distribution(self):
        changes = [3, -5, 1, 0, 0, 2, -3, 7, -1, 4]
        first = self.run_simulation(changes, seed=7)
        self.assertEqual(first, self.run_simulation(changes, seed=7))
        self.assertNotEqual(first["paths"], self.run_simulation(changes, seed=8)["paths"])
        self.assertEqual(first["loss_pct"], sum(p["net_pct"] < 0 for p in first["paths"]))
        for b in first["bands"]:
            self.assertLessEqual(b["p05"], b["p50"])
            self.assertLessEqual(b["p50"], b["p95"])

    def test_circular_blocks_keep_order_within_each_draw(self):
        changes = list(range(10))
        seed = 5
        self.assertEqual(Random(seed).randrange(10), 9)
        r = self.run_simulation(changes, seed=seed, block=5, horizon=5)
        self.assertEqual(r["paths"][0]["net_pct"], 9 + 0 + 1 + 2 + 3)
        self.assertEqual(r["bands"][-1]["p50"], 100 + r["returns"]["p50"])

    def test_drawdown_from_running_peak_and_not_original_capital(self):
        changes = [-12, 3, 4, 5, 6, 7, 8, 9, 10, 20]
        r = self.run_simulation(changes, seed=5, block=5, horizon=5, threshold=10)
        self.assertEqual(r["paths"][0]["drawdown"], 10)
        self.assertEqual(r["paths"][0]["breach_day"], 2)
        self.assertEqual(r["paths"][0]["net_pct"], 20)

    def test_interpolated_quantiles(self):
        self.assertEqual(quantiles([20, 10]), {"p05": 10.5, "p50": 15, "p95": 19.5})
        self.assertEqual(quantiles([7])["p95"], 7)

    def test_invalid_sample_or_workload_rejected(self):
        for values in (
            dict(changes=[1] * 9),
            dict(changes=[0] * 20),
            dict(changes=[float("nan")] * 12),
            dict(changes=[float("inf")] * 12),
            dict(block=11),
            dict(horizon=253),
            dict(block=6, horizon=5),
            dict(paths=5001),
            dict(threshold=0),
            dict(seed=-1),
        ):
            with self.subTest(values=values), self.assertRaises(ValidationError):
                Simulation(**({"changes": [1] * 10} | values))
