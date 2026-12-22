"""Paper replay, forward accounting and read-only dashboard regressions."""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import app
from core.plans import Plan
from core.quant import LabConfig, evaluate
from execution.cli import main
from execution.dashboard import dashboard
from execution.engine import ExecutionEngine
from execution.ledger import IST, TradeLedger
from execution.models import OrderRequest
from execution.monitor import Monitor
from execution.replay import Advance, PaperReplay, Rehearsal

DAY = "2026-12-17"


def configuration(loss=3000, spread=0, units=None, **changes):
    values = dict(
        market="NIFTY",
        rules=["ema"],
        required=1,
        size=1,
        stop_pct=20,
        target_pct=40,
        paper_only=True,
    )
    values.update(changes)
    return Rehearsal(
        plan=Plan(**values), day=DAY, loss_limit=loss, spread_pct=spread, contract_size=units
    )


def command(r, action):
    return Advance(token=r.token, cursor=r.cursor, action=action)


class ReplayTests(unittest.TestCase):
    def replay(self, **kwargs):
        r = PaperReplay(configuration(**kwargs))
        self.addCleanup(r.db.close)
        self.assertFalse(r.engine.live)
        return r

    def test_no_future_candles_and_quant_lab_parity(self):
        r = self.replay()
        start = r.snapshot()
        for n in range(1, 13):
            tick = r.advance(command(r, "step"))
            self.assertEqual(len(tick["curve"]), n + 1)
            self.assertIsNone(tick["position"])
            self.assertEqual(len(tick["events"]), 1)
        opened = r.advance(command(r, "event"))
        self.assertEqual(opened["curve"][-1]["time"], "10:20")
        self.assertEqual(opened["position"]["size"], 65)
        self.assertIsNone(opened["position"]["exit"])
        self.assertIn("25550 CE", opened["events"][-2]["detail"])
        end = r.advance(command(r, "finish"))
        self.assertEqual(len(start["curve"]), 1)
        self.assertEqual(len(start["events"]), 1)
        self.assertEqual(len(opened["events"]), 4)
        self.assertTrue(end["done"])
        self.assertEqual(end["events"][-1]["time"], "15:15")
        pos = end["position"]
        self.assertEqual((pos["entry"], pos["exit"], pos["fees"]), (181.60, 215.85, 79.46))
        self.assertEqual(r.net(), 2146.79)
        cfg = LabConfig(start=DAY, end=DAY, rules=["ema"], required=1, stop_pct=20, target_pct=40)
        self.assertEqual(r.net(), evaluate(cfg)["results"][0]["net"])

    def test_bearish_signals_only_buy_puts(self):
        r = self.replay(rules=["rsi", "bollinger"], required=2)
        end = r.advance(command(r, "finish"))
        pos = end["position"]
        self.assertTrue(pos["symbol"].endswith("25600PE"))
        self.assertEqual((pos["side"], pos["entry"], pos["exit"]), ("BUY", 128.45, 102.70))
        self.assertEqual(end["events"][-1]["detail"], "Stop loss")

    def test_double_click_manual_exit_does_not_double_fill(self):
        r = self.replay()
        pending = command(r, "event")
        r.advance(pending)
        with self.assertRaisesRegex(ValueError, "moved"):
            r.advance(pending)
        exit_command = command(r, "flatten")
        r.advance(exit_command)
        with self.assertRaisesRegex(ValueError, "moved"):
            r.advance(exit_command)
        with self.assertRaisesRegex(ValueError, "No open"):
            r.advance(command(r, "flatten"))
        r.advance(command(r, "finish"))
        self.assertEqual(len(r.db.recent_orders()), 2)
        self.assertFalse(r.db.list_open_positions())
        self.assertEqual(r.events[-1]["detail"], "Manual exit")

    def test_missing_exit_candles_exclude_result(self):
        r = self.replay()
        r.advance(command(r, "event"))
        r.contract = dict(r.contract)
        del r.contract["10:25"]
        end = r.advance(command(r, "finish"))
        self.assertEqual(end["state"], "Incomplete")
        self.assertTrue(end["done"])
        self.assertIsNone(end["curve"][-1]["net"])
        self.assertIsNone(end["position"]["exit"])
        self.assertEqual(len(r.db.recent_orders()), 1)

    def test_spread_and_premium_caps_prevent_orders(self):
        for args in (dict(max_spread_pct=1, spread=2), dict(max_premium=100)):
            with self.subTest(args=args):
                r = self.replay(**args)
                self.assertEqual(r.advance(command(r, "finish"))["state"], "Skipped")
                self.assertIsNone(r.net())
                self.assertFalse(r.db.recent_orders())

    def test_marked_loss_includes_fees(self):
        r = self.replay(loss=1)
        r.advance(command(r, "event"))
        self.assertEqual(r.events[-1]["detail"], "Loss limit")
        self.assertLess(r.net(), -1)
        self.assertFalse(r.db.list_open_positions())

    def test_forex_conversion_and_ounce_size(self):
        for market, units, expected in (("XAUUSD", 100, -5.28), ("USDJPY", 100000, 0.71)):
            with self.subTest(market=market):
                r = self.replay(market=market, size=0.01, units=units)
                r.advance(command(r, "finish"))
                self.assertEqual(r.net(), expected)

    def test_only_supported_paper_settings(self):
        for changes in (
            dict(paper_only=False),
            dict(strike_offset=1),
            dict(max_spread_pct=1),
            dict(expiry="next"),
            dict(market="XAUUSD"),
            dict(size=4),
            dict(market="EURUSD.a", units=100000),
            dict(loss=0),
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                configuration(**changes)

    def test_workspace_and_reload_isolation(self):
        a, b = app.Session(), app.Session()
        app.start_rehearsal(configuration(), a)
        self.addCleanup(lambda: a.rehearsal.db.close())
        old = command(a.rehearsal, "event")
        with self.assertRaisesRegex(ValueError, "Load"):
            app.advance_rehearsal(old, b)
        app.start_rehearsal(configuration(), a)
        with self.assertRaisesRegex(ValueError, "moved"):
            app.advance_rehearsal(old, a)
        self.assertEqual(app.rehearsal_status(a)["state"]["cursor"], 0)
        self.assertIsNone(app.rehearsal_status(b)["state"])


class DashboardTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "private account.sqlite3"
        self.db = TradeLedger(self.path)
        self.addCleanup(self.db.close)
        self.now = datetime(2026, 12, 17, 10, 30, tzinfo=IST)
        self.engine = ExecutionEngine(self.db, now=lambda: self.now)
        request = OrderRequest(
            "zerodha",
            "NIFTY26D2225550CE",
            "BUY",
            65,
            "ema",
            "private-key",
            price=181.60,
            sl_pct=20,
            tp_pct=40,
        )
        self.assertTrue(self.engine.submit_entry(request).accepted)

    def heartbeat(self, **extra):
        v = dict(stamp=self.now.isoformat(), ok=True, floating=1200)
        v.update(extra)
        with self.db.atomic() as c:
            c.execute(
                "INSERT OR REPLACE INTO state VALUES (?,?,?)",
                ("watch:dry_run:zerodha", json.dumps(v), v["stamp"]),
            )

    def test_read_only_broker_and_mode_separation(self):
        before = self.path.read_bytes()
        data = dashboard(self.path, now=self.now)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(data["health"], "Stopped")
        self.assertEqual(data["realized"], -28.92)
        self.assertEqual(len(data["orders"]), 1)
        self.assertEqual(len(data["positions"]), 1)
        for k in ("request_json", "account", "broker_order_id", "private-key", "raw_json"):
            self.assertNotIn(k, json.dumps(data))
        self.assertFalse(dashboard(self.path, mode="live")["orders"])
        self.assertFalse(dashboard(self.path, "vantage_mt5")["orders"])

    def test_stale_or_failed_heartbeat_suppresses_marks(self):
        self.heartbeat()
        for delta, health, expected in (
            (0, "Healthy", 1200),
            (30, "Healthy", 1200),
            (31, "Stale", None),
            (-1, "Stale", None),
        ):
            result = dashboard(self.path, now=self.now + timedelta(seconds=delta))
            self.assertEqual((result["health"], result["floating"]), (health, expected))
        self.heartbeat(ok=False)
        self.db.trigger_kill_switch("confidential", "dry_run")
        data = dashboard(self.path, now=self.now)
        self.assertTrue(data["halted"])
        self.assertNotIn("confidential", json.dumps(data))
        self.assertIsNone(data["floating"])
        self.assertEqual(data["health"], "Check monitor")
        self.assertFalse(dashboard(self.path, mode="live")["halted"])

    def test_same_symbol_positions_have_independent_stops_and_marks(self):
        second = OrderRequest(
            "zerodha", "NIFTY26D2225550CE", "BUY", 65, "rsi", "second",
            price=181.60, sl_pct=5,
        )
        self.assertTrue(self.engine.submit_entry(second).accepted)
        monitor = Monitor(self.engine, "zerodha", paper_quotes=lambda symbol: 182.60)
        self.assertAlmostEqual(monitor.cycle()["floating"], 130)
        monitor.paper_quotes = lambda symbol: 170
        report = monitor.cycle()
        self.assertEqual(report["orders"], [[second.symbol, "sl", "FILLED"]])
        self.assertEqual([p.strategy_id for p in self.db.list_open_positions("zerodha")], ["ema"])

    def test_floating_excludes_realized_and_requires_an_actual_quote(self):
        monitor = Monitor(self.engine, "zerodha", paper_quotes=lambda symbol: 182.60)
        self.assertEqual(monitor.cycle()["floating"], 65)
        monitor.paper_quotes = lambda symbol: float("nan")
        self.assertIsNone(monitor.cycle()["floating"])
        monitor.paper_quotes = lambda symbol: 100
        self.assertIsNone(monitor.cycle()["floating"])
        self.assertEqual(dashboard(self.path)["daily"][0]["closed"], 1)

    def test_forward_report_cli(self):
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(
                main(["--db", str(self.path), "forward-report", "--broker", "zerodha"]), 0
            )
        report = json.loads(out.getvalue())
        self.assertEqual(report["mode"], "dry_run")
        self.assertEqual(report["daily"], [dict(trade_date=DAY, closed=0, wins=0, net=-28.92)])

    def test_missing_and_invalid_database_do_not_create_files(self):
        self.assertFalse(dashboard(None)["connected"])
        missing = self.path.with_suffix(".missing")
        with self.assertRaisesRegex(ValueError, "unavailable"):
            dashboard(missing)
        self.assertFalse(missing.exists())
        for broker, mode in (("invalid", "live"), ("zerodha", "untrusted")):
            with self.assertRaises(ValueError):
                dashboard(self.path, broker, mode)

    def test_local_browser_only(self):
        with patch.object(app.app.state, "monitor_path", self.path):
            for host, addr, site in [
                ("remote.invalid", "127.0.0.1", "same-origin"),
                ("localhost", "192.0.2.1", "same-origin"),
                ("127.0.0.1", "127.0.0.1", "cross-site"),
            ]:
                req = SimpleNamespace(
                    url=SimpleNamespace(hostname=host),
                    client=SimpleNamespace(host=addr),
                    headers={"sec-fetch-site": site},
                )
                self.assertEqual(app.monitor_status(req, obj=app.Session()).status_code, 403)
