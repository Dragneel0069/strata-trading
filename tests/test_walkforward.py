"""Unit tests for conservative intrabar SL/TP and walk-forward helpers."""

import unittest

from core.quant import LabConfig, evaluate
from core.walkforward import (
    chronological_folds,
    evaluate_nifty_sl_tp,
    resolve_sl_tp_directional,
    resolve_sl_tp_long,
)


class WalkForwardTests(unittest.TestCase):
    def test_sl_beats_tp_when_both_hit_same_bar(self):
        # Long entry at 100, SL -20% (80), TP +40% (140). Bar spans 75..150 -> SL must win.
        bars = [
            ("09:20", 100.0, 105.0, 95.0, 100.0),
            ("09:25", 102.0, 150.0, 75.0, 145.0),
            ("15:15", 145.0, 146.0, 144.0, 145.0),
        ]
        hm, px, reason = resolve_sl_tp_long(bars, 100.0, sl_pct=20.0, tp_pct=40.0)
        self.assertEqual((hm, px, reason), ("09:25", 80.0, "sl"))

    def test_gap_through_stop_fills_at_open(self):
        bars = [
            ("09:20", 100.0, 101.0, 99.0, 100.0),
            ("09:25", 72.0, 85.0, 70.0, 82.0),
            ("15:15", 82.0, 83.0, 81.0, 82.0),
        ]
        hm, px, reason = resolve_sl_tp_long(bars, 100.0, sl_pct=20.0, tp_pct=40.0)
        self.assertEqual((hm, px, reason), ("09:25", 72.0, "sl"))

    def test_directional_short_sl_and_gap(self):
        bars = [
            ("13:30", 1.1000, 1.1010, 1.0990),
            ("13:35", 1.1005, 1.1030, 1.0950),  # hits both SL (1.1022) and TP (1.0956)
        ]
        hm, px, reason = resolve_sl_tp_directional(bars, -1, 1.1000, sl_bps=20, tp_bps=40)
        self.assertEqual((hm, reason), ("13:35", "sl"))
        self.assertAlmostEqual(px, 1.1022, places=6)

    def test_chronological_folds_non_overlapping(self):
        days = [f"2026-01-{d:02d}" for d in range(1, 21)]
        folds = chronological_folds(days, 4)
        self.assertEqual(len(folds), 4)
        flat = [d for f in folds for d in f]
        self.assertEqual(flat, days)
        for a, b in zip(folds, folds[1:]):
            self.assertLess(a[-1], b[0])

    def test_nifty_baseline_matches_quant_evaluate(self):
        q = evaluate(LabConfig(market="NIFTY", rules=["bos"], required=1))["results"][0]
        w = evaluate_nifty_sl_tp(["bos"], 1, sl_pct=None, tp_pct=None)
        self.assertEqual(w["overall"]["trades"], q["trades"])
        self.assertAlmostEqual(w["overall"]["net"], q["net"], places=2)


if __name__ == "__main__":
    unittest.main()
