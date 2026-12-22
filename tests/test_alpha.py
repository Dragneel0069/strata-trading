"""Research isolation, real Strata replay, metrics and rejection cases."""

import unittest
from unittest.mock import patch

from pydantic import ValidationError

from core import alpha, research


class AlphaTests(unittest.TestCase):
    def test_request_bounds(self):
        for options in (
            dict(rounds=5),
            dict(families=[]),
            dict(families=["ema", "ema"]),
            dict(market="BTCUSDT"),
            dict(holdout=80),
            dict(live=True),
            dict(stress=1),
            dict(start="2026-11-02", end="2026-10-01"),
        ):
            with self.subTest(options=options), self.assertRaises(ValidationError):
                alpha.Experiment(**options)

    def test_costs_missing_no_signal_and_flat(self):
        days = ["a", "b", "c", "d"]
        fills = {
            "a": dict(status="filled", pnl=50, cost=20),
            "b": dict(status="missing entry"),
            "c": dict(status="filled", pnl=-25, cost=10),
        }
        s = alpha.metrics(days, fills, 1000, 2)
        self.assertEqual(s["coverage"], 200 / 3)
        self.assertEqual(s["pf"], 2)
        self.assertEqual(s["stress_net"], -5)
        self.assertEqual(s["curve"], [1050, None, 1025, 1025])
        self.assertAlmostEqual(s["dd"], 100 * 25 / 1050)
        flat = alpha.metrics(days, {}, 1000, 2)
        self.assertIsNone(flat["sharpe"])
        self.assertIsNone(flat["pf"])
        self.assertEqual(flat["trades"], 0)

    def test_strict_chronology_and_replay(self):
        req = alpha.Experiment(rounds=2, families=["ema"], holdout=30)
        calls = []
        original = research.observe

        def traced(cfg, dates):
            calls.append((cfg, dates.copy()))
            return original(cfg, dates)

        with patch.object(research, "observe", side_effect=traced):
            result = alpha.run(req)
        days = result["test"]["days"]
        self.assertEqual(calls[-1][1], days)
        self.assertTrue(all(max(d) < days[0] for _, d in calls[:-1]))
        self.assertEqual(len(result["windows"]), req.folds)
        for fold in result["windows"]:
            self.assertLess(fold["through"], fold["start"])
            self.assertLess(fold["end"], days[0])
        self.assertGreater(len(result["trials"]), 3)
        self.assertTrue(any(r["parent"] for r in result["trials"]))
        self.assertEqual(result["test"]["net"], round(sum(r["pnl"] for r in result["ledger"]), 2))
        self.assertFalse(result["passed"])
        self.assertGreater(len(result["missing"]), 0)
        self.assertEqual(len(result["decay"]), 4)
        self.assertLessEqual(result["decay"][0]["n"], len(days))
        self.assertEqual(len({t["name"] for t in result["trials"]}), len(result["trials"]))
        self.assertEqual(sum(g["ok"] for g in result["gates"]), result["checks_passed"])

    def test_past_test_data_cannot_change_selection(self):
        req = alpha.Experiment(market="EURUSD", families=["ema", "channel"], rounds=2)
        first = alpha.run(req)
        real = research.observe

        def adverse(c, days):
            rows = real(c, days)
            if days[0] >= first["test"]["days"][0]:
                return {d: dict(r, pnl=-10) for d, r in rows.items()}
            return rows

        with patch.object(research, "observe", side_effect=adverse):
            second = alpha.run(req)
        for key in ("winner", "trials", "windows"):
            self.assertEqual(first[key], second[key])
        self.assertLess(second["test"]["net"], 0)
        self.assertFalse(second["passed"])

    def test_forward_replay_preserves_holdout_and_uses_later_sessions(self):
        req = alpha.Experiment(
            market="EURUSD", families=["ema"], rounds=2, explore_exits=True, end="2026-09-30"
        )
        report = alpha.run(req)
        params = [row["params"] for row in report["trials"]]
        self.assertTrue(any("stop_pct" in row for row in params))
        self.assertTrue(any("first_entry" in row for row in params))
        cfg = alpha.quant.LabConfig(**report["winner"])
        replay = alpha.forward(cfg)
        self.assertGreater(min(replay["summary"]["days"]), report["test"]["days"][-1])
        self.assertEqual(
            round(sum(r["pnl"] for r in replay["ledger"]), 2), replay["summary"]["net"]
        )
        with self.assertRaisesRegex(ValueError, "No new"):
            alpha.forward(cfg.model_copy(update={"end": alpha.quant.END}))

    def test_gate_boundaries_and_cost_stress(self):
        req = alpha.Experiment()
        stats = dict(
            coverage=95,
            pf=1.3,
            no_losses=False,
            sharpe=1.5,
            dd=15,
            trades=100,
            cost=50,
            stress_net=1,
        )
        windows = [dict(net=10, coverage=98)] * 3 + [dict(net=-1, coverage=95)]
        self.assertTrue(all(t["ok"] for t in alpha.gates(req, stats, windows)))
        for key, value in dict(
            coverage=94, pf=1.29, sharpe=None, dd=15.01, trades=99, cost=0, stress_net=0
        ).items():
            self.assertFalse(all(t["ok"] for t in alpha.gates(req, stats | {key: value}, windows)))
        self.assertFalse(all(t["ok"] for t in alpha.gates(req, stats, windows[1:])))

    def test_replay_cutoff_and_matching_lab(self):
        import app

        session = app.Session()
        req = alpha.Experiment(market="NIFTY", families=["rsi"], rounds=1)
        result = app.alpha_run(req, session)
        self.assertEqual(result["reused"], 0)
        replay = app.alpha_run(req, session)
        self.assertEqual(replay["reused"], len(result["test"]["days"]))
        self.assertEqual(app.alpha_run(req, app.Session())["reused"], 0)
        cfg = alpha.quant.LabConfig(**result["winner"])
        raw = research.observe(cfg, result["test"]["days"])
        scored = research.path(cfg, result["test"]["days"], raw)
        self.assertEqual(scored["net"], result["test"]["net"])
        self.assertEqual(scored["trades"], result["test"]["trades"])
        self.assertAlmostEqual(scored["dd"], result["test"]["dd"], places=2)

    def test_short_range_rejected(self):
        with self.assertRaisesRegex(ValueError, "48"):
            alpha.run(alpha.Experiment(start="2026-12-02"))

    def test_horizons_use_the_next_open_and_signed_direction(self):
        from types import SimpleNamespace
        from statistics import correlation, mean, stdev

        cfg = alpha.quant.LabConfig(rules=["ema"], required=1)
        days = [str(i) for i in range(60)]
        series = {}
        blocks = []
        for i, day in enumerate(days):
            if i % 20 == 0:
                blocks.append([])
            sign = 1 if i % 2 else -1
            change = sign * (i // 20 + 1) + i % 5
            blocks[-1].append((sign, change))
            bars = [SimpleNamespace(open=500, sign=sign), SimpleNamespace(open=100)]
            bars += [SimpleNamespace(open=100 + change)] * 12
            series[day] = (bars, "test")
        with (
            patch.object(alpha.quant, "session_series", return_value=series),
            patch.object(
                alpha.quant,
                "decisions",
                side_effect=lambda bars, *_: {"ema": (0, bars[0].sign, [])},
            ),
        ):
            outcomes = alpha.decay(cfg, days)
            short = alpha.decay(cfg, days[:40])
        expected = [correlation(*zip(*block)) for block in blocks]
        self.assertEqual([row["minutes"] for row in outcomes], [5, 15, 30, 60])
        for row in outcomes:
            self.assertEqual(row["n"], 60)
            self.assertAlmostEqual(row["icir"], mean(expected) / stdev(expected))
            self.assertAlmostEqual(row["bps"], 200)
        self.assertIsNone(short[0]["icir"])
