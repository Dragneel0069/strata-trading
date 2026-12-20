"""Offline validation of historical coverage, signal transfer and broker selection."""

import json
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from core.engine import Bar
from core.plans import Plan, PlanExport
from core.quant import LabConfig, decisions, evaluate, history
from core.walkforward import (
    audit_nifty,
    evaluate_spot_sl_tp,
    index_options,
    option_path,
    score_windows,
)
from execution.brokers import ZerodhaKiteAdapter
from execution.cli import LIVE_CONFIRM_TOKEN, main
from execution.engine import ExecutionEngine, signal_from_bars
from execution.ledger import IST, TradeLedger
from execution.monitor import Monitor
from execution.strategy import Strategy, select_option

DAY = "2026-12-17"


class Research(unittest.TestCase):
    def test_audit_accounts_for_every_time_and_direction(self):
        report = audit_nifty(by_month=True)
        self.assertEqual(report["index_sessions"], 246)
        self.assertEqual(report["possible_entries"], 34932)
        self.assertEqual(report["priced_entries"], 28454)
        self.assertEqual(report["complete_paths"], 22007)
        self.assertEqual(sum(sum(c.values()) for c in report["months"].values()), 34932)
        self.assertEqual(report["months"]["2026-10"]["complete"], 0)

    def test_same_sample_risk_comparison(self):
        time_only = evaluate(LabConfig(coverage="common"))
        risk = evaluate(LabConfig(coverage="common", stop_pct=20, target_pct=40))
        self.assertEqual(len(risk["excluded"]), 65)
        last = risk["validation"]["folds"][-1]
        self.assertEqual((last["test_sessions"], last["available_sessions"]), (7, 62))
        self.assertEqual(risk["excluded"], time_only["excluded"])
        self.assertEqual(risk["validation"]["excluded_dates"], sorted(risk["excluded"]))
        for a, b in zip(time_only["results"], risk["results"]):
            self.assertEqual((a["trades"], b["trades"]), (181, 181))
            self.assertEqual(a["net"], b["matched_net"])
            self.assertEqual(b["risk_delta"], round(b["net"] - a["net"], 2))
            for t in b["ledger"]:
                if t["day"] in risk["excluded"]:
                    self.assertNotIn("pnl", t)
                else:
                    self.assertLessEqual(t["entry"], t["exit"])
                    self.assertLessEqual(t["exit"], "15:15")
        self.assertEqual(time_only["results"][0]["net"], 83551.93)
        self.assertLess(risk["results"][0]["net"], 0)

    def test_spot_gold_matches_standalone_daily(self):
        result = evaluate(
            LabConfig(market="XAUUSD", rules=["channel"], required=1, stop_pct=0.3, target_pct=0.6)
        )
        gold = result["results"][0]
        ref = evaluate_spot_sl_tp("XAUUSD", ["channel"], 1, sl_bps=30, tp_bps=60)
        self.assertEqual({t["day"]: t["pnl"] for t in gold["ledger"]}, ref["daily"])
        self.assertEqual(
            (gold["trades"], gold["net"], gold["stopped"], gold["targets"]), (258, 398.39, 135, 73)
        )
        self.assertTrue(all(t["qty"] == 1 for t in gold["ledger"]))
        json.dumps(result, allow_nan=False)

    def test_archived_identity_and_missing_bars(self):
        row = dict(
            day=DAY,
            expiry=DAY,
            lot="65",
            token="1",
            side="PE",
            strike="25000",
            hm="15:05",
            open="20",
            high="25",
            low="18",
            close="22",
        )
        for changed in (
            {},
            dict(hm="15:10", lot="75"),
            dict(hm="15:10", token="2"),
            dict(hm="15:10", high="nan"),
            dict(hm="15:10", low="23"),
            dict(hm="15:12"),
        ):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                index_options([row, dict(row, **changed)])
        q = dict(row, in_open="20", out_open="20")
        rows = [row, dict(row, hm="15:15")]
        with patch("core.walkforward.option_archive", return_value=index_options(rows)):
            self.assertEqual(option_path(DAY, "15:05", "PE", q)[1], "missing candle 15:10")
            self.assertEqual(
                option_path(DAY, "15:05", "PE", dict(q, token="3"))[1], "contract identity mismatch"
            )
        with patch(
            "core.walkforward.option_archive",
            return_value=index_options(rows + [dict(row, hm="15:10")]),
        ):
            self.assertEqual(
                option_path(DAY, "15:05", "PE", dict(q, out_open="10"))[1],
                "inconsistent boundary price",
            )
            self.assertEqual(len(option_path(DAY, "15:05", "PE", q)[0]), 3)

    def test_ranking_never_uses_test_or_unpriced_dates(self):
        result = score_windows(
            "EURUSD",
            ["a", "b"],
            [["1", "2"], ["3"], ["4"], ["5"]],
            [{"1": 2, "3": -5, "4": 200}, {"1": 1, "2": 300, "3": 10, "4": -1}],
            {"2"},
            10000,
        )
        self.assertEqual([f["selected"] for f in result["folds"]], [0, 1, 0])
        self.assertEqual(result["out_of_sample"]["net"], -6)
        self.assertEqual(result["out_of_sample"]["trades"], 2)
        json.dumps(result, allow_nan=False)

    def test_no_window_fabricated_for_tiny_or_halted_runs(self):
        for cfg in (LabConfig(start=DAY, end=DAY), LabConfig(start="2026-12-10", halt=5)):
            self.assertIn("unavailable", evaluate(cfg)["validation"])


def nifty_plan(**options):
    return Plan(
        **dict(dict(market="NIFTY", rules=["ema"], required=1, size=1, stop_pct=20), **options)
    )


def chain():
    return [
        dict(
            name="NIFTY",
            exchange="NFO",
            expiry=expiry,
            lot_size="65",
            strike=str(strike),
            instrument_type=kind,
            tradingsymbol=f"NIFTY{expiry.replace('-', '')}{strike}{kind}",
        )
        for expiry in ("2026-12-15", DAY, "2026-12-22", "2026-12-29")
        for strike in range(24900, 25101, 50)
        for kind in ("CE", "PE")
    ]


class PlanTransfer(unittest.TestCase):
    def test_selected_rule_keeps_tuned_parameters_and_entry_window(self):
        cfg = LabConfig(
            rules=["ema", "rsi"],
            fast=3,
            slow=7,
            first_entry="10:00",
            last_entry="14:00",
            stop_pct=15,
            target_pct=30,
        )
        bars = history()["NIFTY"][DAY][0]
        hit = decisions(bars, cfg, {k: cfg.signal_config(k) for k in cfg.rules})["ema"]
        plan = PlanExport(config=cfg, selected="ema", size=1).paper_plan()
        self.assertEqual(
            (plan.rules, plan.required, plan.parameters["fast"], plan.parameters["slow"]),
            (["ema"], 1, 3, 7),
        )
        self.assertTrue(plan.paper_only)

        def run(candles):
            return signal_from_bars(
                candles,
                plan.market,
                plan.rules,
                plan.required,
                plan.first_entry,
                plan.last_entry,
                parameters=plan.parameters,
            )

        self.assertEqual(hit[:2], (8, -1))
        self.assertEqual(run(bars[:9]), (8, -1, [-1]))
        self.assertIsNone(run(bars[:10]))
        self.assertIsNone(run(bars[:8]))

    def test_reject_invalid_export_or_parameters(self):
        for kwargs in (
            dict(stop_pct=None),
            dict(expiry="mixed", stop_pct=10),
            dict(halt=2, stop_pct=10),
        ):
            with self.assertRaises(ValueError):
                PlanExport(config=LabConfig(**kwargs), selected="combined", size=1).paper_plan()
        for kwargs in (
            dict(parameters={"slip": 0}),
            dict(parameters={"fast": 30, "slow": 10}),
            dict(parameters={"required": 1}),
            dict(size=1.5),
            dict(market="EURUSD", strike_offset=1),
            dict(first_entry="09:22"),
            dict(strike_offset=5),
            dict(max_premium=float("nan")),
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                nifty_plan(**kwargs)

    def test_live_mode_refuses_export_before_ledger_or_broker(self):
        plan = PlanExport(config=LabConfig(stop_pct=20), selected="combined", size=1).paper_plan()
        strategy = Strategy(plan, "zerodha")
        engine = SimpleNamespace(live=True, ledger=None)
        with self.assertRaisesRegex(ValueError, "paper mode"):
            Monitor(engine, "zerodha", plan=strategy)
        with self.assertRaisesRegex(ValueError, "Paper plans"):
            strategy.step(engine, None)
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "plan.json"
            path.write_text(plan.model_dump_json())
            db = Path(tmp) / "test.sqlite3"
            with self.assertRaisesRegex(SystemExit, "Paper-only"):
                main(
                    [
                        "--db",
                        str(db),
                        "monitor",
                        "--broker",
                        "zerodha",
                        "--plan",
                        str(path),
                        "--live",
                        "--confirm-live",
                        LIVE_CONFIRM_TOKEN,
                        "--max-qty",
                        "65",
                        "--max-daily-loss",
                        "1",
                    ]
                )
            self.assertFalse(db.exists())


class AutomatedSelection(unittest.TestCase):
    def setUp(self):
        self.clock = datetime.fromisoformat(DAY + "T10:00:05+05:30")
        self.ledger = TradeLedger(":memory:")
        self.addCleanup(self.ledger.close)
        self.zerodha = SimpleNamespace(book=lambda symbol: (99.95, 100))
        self.engine = ExecutionEngine(
            self.ledger, {"zerodha": self.zerodha}, now=lambda: self.clock
        )
        self.last = Bar(DAY + "T09:55:00+05:30", 25000, 25000, 25000, 25000)

    def test_expiry_then_offset_by_direction(self):
        for direction, option, strike in [(1, "CE", "25050"), (-1, "PE", "24950")]:
            plan = nifty_plan(strike_offset=1, skip_zero_dte=True)
            r = select_option(chain(), DAY, 25000, direction, plan)
            self.assertEqual(
                (r["expiry"], r["instrument_type"], r["strike"]), ("2026-12-22", option, strike)
            )
        r = select_option(chain(), DAY, 25025, 1, nifty_plan())
        self.assertEqual((r["expiry"], r["strike"]), (DAY, "25050"))
        r = select_option(chain(), DAY, 25000, -1, nifty_plan(expiry="next", strike_offset=-1))
        self.assertEqual((r["expiry"], r["strike"]), ("2026-12-22", "25050"))

    def test_no_substitution_for_missing_or_duplicate_strike(self):
        rows = chain()
        for bad in (
            rows + rows,
            [r for r in rows if r["strike"] != "25050"],
            [r for r in rows if r["instrument_type"] != "CE" and r["expiry"] == DAY],
            [r for r in rows if r["strike"] != "25000"],
            [],
        ):
            with self.assertRaises(ValueError):
                select_option(bad, DAY, 25000, 1, nifty_plan(strike_offset=1))

    def poll(self, plan, broker="zerodha"):
        monitor = Monitor(self.engine, broker, plan=Strategy(plan, broker))
        with (
            patch.object(Strategy, "_bars", return_value=[self.last]),
            patch("execution.strategy.contracts", return_value=chain()),
            patch("execution.strategy.signal_from_bars", return_value=(0, -1, [-1])),
        ):
            return monitor.cycle()

    def test_bearish_nifty_is_long_put_with_premium_bound(self):
        r = self.poll(nifty_plan(size=2, strike_offset=1, max_premium=100, max_spread_pct=1))
        self.assertFalse(r["issues"], r)
        self.assertEqual(r["orders"], [["signal", "entry", "FILLED"]])
        self.assertEqual(r["signal"]["votes"], [-1])
        pos = self.ledger.list_open_positions()[0]
        self.assertEqual((pos.side, pos.quantity, pos.entry_price), ("BUY", 130, 100))
        self.assertTrue(pos.symbol.endswith("24950PE"))
        order = json.loads(self.ledger.order(r["signal"]["key"])["request_json"])
        self.assertEqual((order["order_type"], order["price"]), ("LIMIT", 100))
        self.assertEqual(order["valid_until"], DAY + "T10:01:00+05:30")

    def test_no_orders_for_bad_spread_premium_or_late_data(self):
        for bid, ask, expected in [
            (99, 101, "Premium"),
            (95, 99, "Spread"),
            (100, 99, "crossed"),
            (0, 0, "crossed"),
        ]:
            self.zerodha.book = lambda symbol: (bid, ask)
            r = self.poll(nifty_plan(max_premium=100, max_spread_pct=1))
            self.assertIn(expected, r["issues"]["strategy"])
            self.assertFalse(r["orders"])
        self.clock += timedelta(minutes=1)
        self.assertFalse(self.poll(nifty_plan())["orders"])
        self.assertFalse(self.ledger.recent_orders())

    def test_broker_book_freshness_volume_and_bid_for_exits(self):
        tick = dict(
            timestamp=datetime.now(IST).isoformat(),
            depth={"buy": [dict(price=98, quantity=1)], "sell": [dict(price=99, quantity=65)]},
        )
        kite = ZerodhaKiteAdapter(api_key="demo", access_token="demo")
        with patch.object(kite, "_read", return_value={"NFO:test": tick}):
            self.assertEqual(kite.book("test"), (98, 99))
            self.assertEqual(kite.quote("test"), 98)
            tick["depth"]["buy"][0]["quantity"] = 0
            with self.assertRaises(ValueError):
                kite.book("test")
            tick["timestamp"] = (datetime.now(IST) - timedelta(minutes=1)).isoformat()
            with self.assertRaisesRegex(RuntimeError, "Stale"):
                kite.book("test")

    def test_paper_short_usdjpy_marks_and_closes_in_dollars(self):
        client = SimpleNamespace(
            symbol_info=lambda symbol: SimpleNamespace(
                trade_contract_size=100000, currency_profit="JPY"
            )
        )
        self.engine.adapters["vantage_mt5"] = SimpleNamespace(
            book=lambda s: (150, 150.005), _client=lambda: client
        )
        r = self.poll(nifty_plan(market="USDJPY.a", size=0.1), "vantage_mt5")
        self.assertFalse(r["issues"], r)
        pos = self.ledger.list_open_positions()[0]
        self.assertEqual(pos.side, "SELL")
        self.assertAlmostEqual(pos.entry_price, 149.985)
        # A one-yen move is about $67, far below the default $10,000 loss limit.
        m = Monitor(self.engine, "vantage_mt5", paper_quotes=lambda s: 151)
        self.assertNotIn("halt", m.cycle())
        self.clock = self.clock.replace(hour=15, minute=15)
        r = m.cycle()
        self.assertEqual(r["orders"], [[pos.symbol, "time", "FILLED"]])
        closed = self.ledger.position(pos.position_id)
        expected = (pos.entry_price - closed.exit_price) * 10000 / closed.exit_price
        self.assertAlmostEqual(closed.realized_pnl, expected, places=6)
