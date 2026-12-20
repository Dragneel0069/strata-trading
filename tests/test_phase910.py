"""Verify training isolation, reproducibility, pricing gaps and portfolio accounting."""

import unittest
from unittest.mock import patch

from pydantic import ValidationError

from core import research
from core.quant import LabConfig, evaluate
from core.research import Portfolio, Search, optimize, portfolio

DAYS = [f"2026-01-{i:02d}" for i in range(1, 11)]
EMA = LabConfig(rules=["ema"], required=1)
GOLD = LabConfig(market="XAUUSD", rules=["channel"], required=1)


def fills(days, *values):
    return {
        d: dict(day=d, status="filled", pnl=p, cost=1, fallback=False)
        for d, p in zip(days, values)
        if p is not None
    }


def allocation(config=EMA, name="Index", weight=60, **kwargs):
    return dict(config=config, name=name, weight=weight, **kwargs)


def mix(**kwargs):
    return Portfolio(legs=[allocation(), allocation(GOLD, "Gold", 40)], **kwargs)


class Optimizer(unittest.TestCase):
    def search(self, **options):
        return Search(config=EMA, axes={"fast": [3, 5]}, train_pct=60, **options)

    def test_grid_is_bounded_distinct_and_active(self):
        for axes in (
            {},
            {"fast": [5]},
            {"fast": [5, 5]},
            {"fast": [3, 4], "slow": []},
            {"market": [1, 2]},
            {"period": [2, 3]},
            {"fast": [float("inf"), 5]},
            {"fast": [3, 4], "slow": [13], "target_pct": [2]},
            {"fast": list(range(2, 9)), "slow": list(range(10, 16))},
        ):
            with self.subTest(axes=axes), self.assertRaises(ValidationError):
                Search(config=EMA, axes=axes)

    def test_combination_validation_before_pricing(self):
        search = Search(config=EMA, axes={"fast": [3, 13], "slow": [13, 21]})
        with (
            patch.object(research, "dates_for", return_value=DAYS),
            patch.object(research, "observe") as observe,
        ):
            with self.assertRaisesRegex(ValueError, "fast=13, slow=13"):
                optimize(search)
            observe.assert_not_called()

    def test_zero_disables_protection_and_combination_axes_work(self):
        cfg = LabConfig(rules=["ema", "adx"], required=2, stop_pct=12)
        candidates = list(
            Search(config=cfg, axes={"adx_floor": [15, 25], "stop_pct": [0, 20]}).candidates()
        )
        self.assertEqual(
            [(c.adx_floor, c.stop_pct) for _, c in candidates],
            [(15, None), (15, 20), (25, None), (25, 20)],
        )
        self.assertEqual(cfg.stop_pct, 12)

    def test_selection_precedes_test_and_uses_common_training_calendar(self):
        def price(cfg, days):
            seen.append((cfg.fast, days))
            if days == DAYS[:6]:
                if cfg.fast == 3:
                    return fills(days, 10, 20, 30, 40, None, 9900)
                return fills(days, 30, 40, 50, 60, 0) | {days[-1]: {"status": "missing exit"}}
            self.assertEqual(cfg.fast, 5)
            return fills(days, outcome, None, -1) | {days[-1]: {"status": "missing entry"}}

        for outcome in [-5000, 5000]:
            seen = []
            with (
                patch.object(research, "dates_for", return_value=set(DAYS)),
                patch.object(research, "observe", side_effect=price),
            ):
                r = optimize(self.search(min_trades=4))
            self.assertEqual(seen, [(3, DAYS[:6]), (5, DAYS[:6]), (5, DAYS[6:])])
            self.assertEqual(r["training"]["excluded"], {DAYS[5]: {"2": "missing exit"}})
            self.assertEqual([t["net"] for t in r["ranking"]], [180, 100])
            self.assertEqual(r["test"]["days"], DAYS[6:9])
            self.assertEqual(r["test"]["net"], outcome - 1)
            self.assertEqual(r["winner"]["end"], DAYS[9])
            self.assertEqual(r["test"]["curve"][1], r["test"]["curve"][0])

    def test_minimum_applied_before_ranking_and_no_fallback(self):
        def price(cfg, days):
            return fills(days, 900) if cfg.fast == 3 else fills(days, 10, 20)

        with (
            patch.object(research, "dates_for", return_value=DAYS),
            patch.object(research, "observe", side_effect=price),
        ):
            result = optimize(self.search(min_trades=2))
            self.assertEqual(result["winner"]["fast"], 5)
            self.assertFalse(result["ranking"][1]["eligible"])
            with self.assertRaisesRegex(ValueError, "No combination"):
                optimize(self.search(min_trades=3))
            with self.assertRaisesRegex(ValueError, "Too few comparable"):
                optimize(self.search(min_trades=7))

    def test_objectives_change_selection(self):
        def price(cfg, days):
            return fills(days, -3000, 5000) if cfg.fast == 3 else fills(days, 250, 100)

        with (
            patch.object(research, "dates_for", return_value=DAYS),
            patch.object(research, "observe", side_effect=price),
        ):
            for objective, expected in (("profit", 3), ("adjusted", 5), ("drawdown", 5)):
                r = optimize(self.search(min_trades=1, objective=objective))
                self.assertEqual(r["winner"]["fast"], expected)

    def test_no_prices_and_no_signals_are_distinct(self):
        with patch.object(research, "dates_for", return_value=DAYS):
            train = fills(DAYS, 1, 2)
            gaps = {d: {"status": "missing entry"} for d in DAYS[6:]}
            with patch.object(research, "observe", side_effect=[train, train, gaps]):
                with self.assertRaisesRegex(ValueError, "unpriced"):
                    optimize(self.search(min_trades=1))
            with patch.object(research, "observe", side_effect=[train, train, {}]):
                result = optimize(self.search(min_trades=1))
            self.assertEqual(result["test"]["trades"], 0)
            self.assertIsNone(result["test"]["win"])
            self.assertEqual(result["test"]["curve"], [100000] * 4)

    def test_common_mode_respects_missing_constituent(self):
        day = DAYS[0]
        cfg = LabConfig(rules=["rsi", "ema"], required=1, coverage="common")
        votes = {"rsi": 1, "combined": 2}
        with (
            patch.object(research, "session_series", return_value={day: ([], None)}),
            patch.object(research, "decisions", return_value=votes),
            patch.object(
                research, "price", side_effect=[{"status": "missing exit"}, {"status": "filled"}]
            ),
        ):
            self.assertIn("rsi", research.observe(cfg, [day])[day]["status"])
            self.assertEqual(
                research.observe(cfg.model_copy(update={"coverage": "available"}), [day])[day][
                    "status"
                ],
                "filled",
            )

    def test_archive_winner_reproduces_in_quant_lab(self):
        r = optimize(self.search(min_trades=5))
        lab = evaluate(LabConfig.model_validate(r["winner"]))["results"][0]
        for k in ["net", "pct", "trades", "cost", "dd", "win"]:
            self.assertEqual(r["test"][k], lab[k], k)
        self.assertTrue(all(t["exit"] == "15:15" for t in r["test"]["ledger"]))


class PortfolioAccounting(unittest.TestCase):
    def test_weight_name_and_training_boundaries(self):
        other = allocation(GOLD, "Gold", 40)
        for legs in (
            [allocation()],
            [allocation(weight=61), other],
            [allocation(weight=0), other],
            [allocation(name=" GOLD "), other],
            [allocation(trained_through="2026-01-01"), other],
            [allocation(name=str(i), weight=100 / 7) for i in range(7)],
        ):
            with self.subTest(legs=legs), self.assertRaises(ValidationError):
                Portfolio(legs=legs, start="2026-01-01")
        Portfolio(legs=[allocation(trained_through="2026-01-01"), other], start="2026-01-02")

    def test_fixed_weights_native_units_no_compounding(self):
        with (
            patch.object(research, "dates_for", return_value=set(DAYS[:3])),
            patch.object(
                research,
                "observe",
                side_effect=[fills(DAYS, 10000, 10000, -5000), fills(DAYS, -500, 1000, 500)],
            ),
        ):
            r = portfolio(mix())
        self.assertEqual([d["index"] for d in r["daily"]], [104, 114, 113])
        self.assertEqual([l["net"] for l in r["legs"]], [15000, 1000])
        self.assertEqual([l["contribution"] for l in r["legs"]], [9, 4])
        self.assertEqual(r["pct"], 13)
        self.assertAlmostEqual(r["dd"], 100 / 114, 4)
        self.assertEqual(sum(t["contribution"] for t in r["ledger"]), 13)
        self.assertEqual(r["correlation"][0][0], 1)

    def test_shared_dates_gap_reason_and_flat_day(self):
        with (
            patch.object(research, "dates_for", side_effect=[set(DAYS[:-1]), set(DAYS[1:])]),
            patch.object(
                research,
                "observe",
                side_effect=[fills(DAYS[1:], 100, 200), {DAYS[1]: {"status": "missing exit"}}],
            ),
        ):
            r = portfolio(mix())
        self.assertEqual(r["unshared"], [DAYS[0], DAYS[-1]])
        self.assertEqual(r["shared"], 8)
        self.assertEqual(r["excluded"], {DAYS[1]: {"Gold": "missing exit"}})
        self.assertEqual(r["daily"][-1]["contributions"], [0, 0])
        self.assertEqual(r["pct"], 0.12)
        self.assertIsNone(r["correlation"][1][0])
        self.assertIsNone(r["correlation"][1][1])

    def test_halt_after_trigger_keeps_losses_and_blocks_later_trades(self):
        with (
            patch.object(research, "dates_for", return_value=set(DAYS[:3])),
            patch.object(
                research, "observe", side_effect=[fills(DAYS, -5000, 20000), fills(DAYS, 100, 200)]
            ),
        ):
            r = portfolio(mix(halt=1))
        self.assertEqual(r["halt"], DAYS[0])
        self.assertEqual(r["active_days"], 1)
        self.assertEqual(r["pct"], -2.6)
        self.assertEqual(len(r["ledger"]), 2)
        self.assertEqual([d["index"] for d in r["daily"]], [97.4] * 3)
        self.assertEqual(r["correlation"], [[None, None], [None, None]])

    def test_strategy_halt_leaves_other_strategies_active(self):
        cfg = EMA.model_copy(update={"halt": 1})
        req = Portfolio(legs=[allocation(config=cfg), allocation(GOLD, "Gold", 40)])
        with (
            patch.object(research, "dates_for", return_value=set(DAYS[:3])),
            patch.object(
                research, "observe", side_effect=[fills(DAYS, -1000, 2000), fills(DAYS, 100, 200)]
            ),
        ):
            r = portfolio(req)
        self.assertIsNone(r["halt"])
        self.assertEqual(r["legs"][0]["halted"], DAYS[0])
        self.assertEqual([l["trades"] for l in r["legs"]], [1, 2])
        self.assertEqual(r["pct"], 0.6)

    def test_no_calendar_or_no_comparable_prices_fails_clearly(self):
        with patch.object(research, "dates_for", side_effect=[{DAYS[0]}, {DAYS[1]}]):
            with self.assertRaisesRegex(ValueError, "No common"):
                portfolio(mix())
        with (
            patch.object(research, "dates_for", return_value=set(DAYS[:2])),
            patch.object(
                research, "observe", side_effect=[{}, {DAYS[0]: {"status": "missing entry"}}]
            ),
        ):
            with self.assertRaisesRegex(ValueError, "Fewer than two"):
                portfolio(mix())
