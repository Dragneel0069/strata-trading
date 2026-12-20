"""Broker checks, incident isolation and end-to-end paper recovery."""

import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta
from io import StringIO
from pathlib import Path
from unittest.mock import Mock, patch

from execution.cli import main
from execution.dashboard import dashboard
from execution.drill import recovery_drill
from execution.engine import ExecutionEngine
from execution.ledger import IST, TradeLedger
from execution.models import ExecutionMode, OrderRequest, RiskLimits
from execution.monitor import Monitor
from execution.safety import (
    alert_snapshot,
    broker_check,
    changes,
    monitor_matches,
    preflight,
)

NOW = datetime(2026, 12, 17, 10, 20, tzinfo=IST)
KITE = dict(
    KITE_API_KEY="test-key",
    KITE_ACCESS_TOKEN="test-token",
    KITE_USER_ID="test-id",
    KITE_STATIC_IP_CONFIRMED="1",
)
VANTAGE = dict(ENABLE_MT5="1", VANTAGE_LOGIN="test-login", VANTAGE_SERVER="test-server")


def status(report, code):
    return next(c["level"] for c in report["checks"] if c["code"] == code)


class Readiness(unittest.TestCase):
    def test_probe_is_opt_in_and_does_not_send(self):
        for name, env in (("zerodha", KITE), ("vantage_mt5", VANTAGE)):
            with self.subTest(name=name), patch.dict(os.environ, env, clear=True):
                broker = Mock()
                broker.account.return_value = "private-identity"
                broker.get_positions.return_value = []
                broker.working_orders.return_value = set()
                self.assertEqual(broker_check(name, "live", False, broker)["level"], "Review")
                self.assertFalse(broker.mock_calls)
                output = broker_check(name, "live", True, broker)
                self.assertEqual(output["level"], "Pass")
                self.assertNotIn("private-identity", json.dumps(output))
                self.assertEqual(
                    [c[0] for c in broker.mock_calls],
                    ["account", "get_positions", "working_orders", "account"],
                )
                broker.working_orders.return_value = {"private-order"}
                review = broker_check(name, "live", True, broker)
                self.assertEqual(review["level"], "Review")
                self.assertNotIn("private-order", json.dumps(review))
                broker.account.side_effect = ["expected", "another"]
                self.assertEqual(broker_check(name, "live", True, broker)["level"], "Blocked")
                broker.place_order.assert_not_called()
                broker.cancel_order.assert_not_called()

    def test_missing_inputs_or_broker_errors_stay_local(self):
        with patch.dict(os.environ, {}, clear=True):
            adapter = Mock()
            for broker in ("zerodha", "vantage_mt5"):
                report = broker_check(broker, "live", True, adapter)
                self.assertEqual(report["level"], "Blocked")
            self.assertFalse(adapter.mock_calls)
        with patch.dict(os.environ, KITE, clear=True):
            adapter.account.side_effect = RuntimeError("private broker data")
            result = broker_check("zerodha", "live", True, adapter)
            self.assertEqual(result["level"], "Blocked")
            self.assertNotIn("private", str(result))
            os.environ["KITE_STATIC_IP_CONFIRMED"] = "0"
            self.assertIn("KITE_STATIC_IP_CONFIRMED", broker_check("zerodha", "live")["reason"])

    def test_heartbeat_validation_fails_closed(self):
        hb = dict(stamp=NOW.isoformat(), ok=True, max_loss=1000, max_qty=65, max_positions=2)
        for seconds, allowed in ((-1, False), (0, True), (20, True), (20.01, False), (31, False)):
            self.assertEqual(
                monitor_matches(hb, NOW + timedelta(seconds=seconds), 1000, 65, 2), allowed
            )
        for change in [
            dict(max_qty=None),
            dict(max_qty=float("nan")),
            dict(max_loss=999),
            dict(max_positions=1),
            dict(issues=1),
            dict(ok="true"),
            dict(stamp="bad"),
            dict(stamp="2026-12-17T10:20:00"),
        ]:
            self.assertFalse(monitor_matches(hb | change, NOW, 1000, 65, 2))
        for broken in (None, [], {}, False):
            self.assertFalse(monitor_matches(broken, NOW, 1000, 65, 2))

    def test_missing_db_does_not_get_created(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {}, clear=True):
            path = Path(tmp) / "missing.sqlite3"
            with redirect_stdout(StringIO()) as output:
                code = main(
                    ["--db", str(path), "preflight", "--broker", "zerodha", "--mode", "live"]
                )
            self.assertEqual(code, 1)
            self.assertFalse(path.exists())
            self.assertNotIn(tmp, output.getvalue())
            self.assertEqual(status(json.loads(output.getvalue()), "ledger"), "Blocked")


class RiskAndIncidents(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "ledger.sqlite3"
        self.db = TradeLedger(self.path)
        self.addCleanup(self.db.close)
        self.engine = ExecutionEngine(
            self.db,
            now=lambda: NOW,
            limits=RiskLimits(max_daily_loss=1000, max_open_positions=2, max_order_qty=65),
        )
        self.runner = Monitor(self.engine, "zerodha", paper_quotes=lambda s: 100)
        self.req = OrderRequest(
            "zerodha", "NIFTY26D2225550PE", "BUY", 65, "ema", "first", price=100, sl_pct=20
        )
        self.hb = dict(
            stamp=NOW.isoformat(),
            ok=True,
            issues=0,
            max_qty=65,
            max_loss=1000,
            max_positions=2,
            max_orders=10,
            floating=0,
            strategy=dict(market="NIFTY", rules=["ema"], required=1),
        )

    def write(self, mode="dry_run", **fields):
        with self.db.atomic() as c:
            c.execute(
                "INSERT OR REPLACE INTO state VALUES(?,?,?)",
                (f"watch:{mode}:zerodha", json.dumps(self.hb | fields), NOW.isoformat()),
            )

    def read(self, **kwargs):
        return dashboard(self.path, now=NOW, **kwargs)

    def test_ledger_does_not_disclose_secret_broker_fields(self):
        self.write()
        self.assertEqual(self.read()["safety"]["status"], "Clear")
        with patch.dict(os.environ, KITE, clear=True):
            report = preflight(self.path, "zerodha", "dry_run", now=NOW)
        self.assertEqual(report["status"], "Review")
        self.assertNotIn("test-token", str(report))
        self.assertNotIn("test-key", str(report))
        self.assertNotIn(str(self.path), str(report))

    def test_live_age_uses_manual_order_limit_even_when_watch_healthy(self):
        self.write("live", stamp=(NOW - timedelta(seconds=20.001)).isoformat())
        report = self.read(mode="live")
        self.assertEqual(report["health"], "Healthy")
        self.assertEqual(status(report["safety"], "watch"), "Blocked")
        self.assertEqual(status(report["safety"], "hours"), "Pass")
        self.write("live", stamp=NOW.replace(hour=15, minute=15).isoformat())
        later = dashboard(self.path, mode="live", now=NOW.replace(hour=15, minute=15))
        self.assertEqual(status(later["safety"], "hours"), "Blocked")

    def test_old_ledger_and_missing_marks_do_not_give_clearance(self):
        self.assertTrue(self.engine.submit_entry(self.req).accepted)
        self.write(floating=None, max_orders=None)
        result = self.read()["safety"]
        self.assertIsNone(result["remaining"])
        self.assertIsNone(result["marked"])
        self.assertEqual(status(result, "orders"), "Blocked")
        self.assertEqual(status(result, "loss"), "Blocked")
        self.write(stamp=(NOW - timedelta(seconds=31)).isoformat(), floating=500)
        self.assertIsNone(self.read()["safety"]["remaining"])

    def test_position_cap_max_orders_and_overdue(self):
        self.assertTrue(self.engine.submit_entry(self.req).accepted)
        self.write(max_positions=1, max_orders=1)
        report = self.read()["safety"]
        for code in ("exposure", "orders"):
            self.assertEqual(status(report, code), "Blocked")
        self.write()
        after = dashboard(self.path, now=NOW.replace(hour=15, minute=15))
        self.assertEqual(status(after["safety"], "exposure"), "Blocked")
        with self.db.atomic() as c:
            c.execute("UPDATE positions SET sl_price=NULL")
        self.assertEqual(status(self.read()["safety"], "exposure"), "Blocked")

    def test_floating_limits_include_costs_and_do_not_expand_on_profits(self):
        self.assertTrue(self.engine.submit_entry(self.req).accepted)
        for mark, level in ((10, "Pass"), (500, "Pass"), (-780, "Review"), (-990, "Blocked")):
            self.write(floating=mark)
            data = self.read()
            self.assertEqual(status(data["safety"], "loss"), level)
            net = round(mark + data["realized"], 2)
            self.assertEqual(data["safety"]["marked"], net)
            self.assertEqual(data["safety"]["remaining"], round(min(1000, max(0, 1000 + net)), 2))

    def test_pending_blocks_reset_and_other_modes_are_isolated(self):
        self.db.reserve(self.req, ExecutionMode.DRY_RUN, str(NOW.date()), "paper")
        self.db.trigger_kill_switch("private reason", "dry_run")
        self.runner.publish(self.runner.cycle(), NOW)
        with self.assertRaises(ValueError):
            self.db.reset_kill_switch()
        report = self.read()
        self.assertTrue(report["halted"])
        self.assertEqual(status(report["safety"], "pending"), "Blocked")
        self.assertEqual(report["incidents"][0]["event"], "halt")
        self.assertNotIn("private reason", str(report))
        for data in [self.read(mode="live"), self.read(broker="vantage_mt5")]:
            self.assertFalse(data["incidents"])
            self.assertFalse(data["pending"])

    def test_transition_deduplication_and_recovery(self):
        problem = dict(issues={"private-account": "Quote/P&L unavailable (private text)"})
        self.runner.publish(problem, NOW)
        self.runner.publish(problem, NOW + timedelta(seconds=2))
        self.runner.publish(self.runner.cycle(), NOW + timedelta(seconds=35))
        self.db.log_event("WARNING", "watch:dry_run:zerodha", "private-detail")
        report = dashboard(self.path, now=NOW + timedelta(seconds=35))
        self.assertEqual(
            [i["event"] for i in report["incidents"]], ["healthy", "restarted", "quote", "started"]
        )
        self.assertNotIn("private", str(report))
        self.assertEqual(report["safety"]["status"], "Review")

    def test_stopped_monitor_keeps_history(self):
        with (
            patch("execution.monitor.time.sleep", side_effect=KeyboardInterrupt),
            redirect_stdout(StringIO()),
        ):
            with self.assertRaises(KeyboardInterrupt):
                self.runner.run()
        result = self.read()
        self.assertEqual(result["health"], "Stopped")
        self.assertEqual(result["incidents"][0]["event"], "stopped")

    def test_watcher_reports_transitions_and_skips_unchanged_polls(self):
        self.write()
        normal = alert_snapshot(self.path, "zerodha", "dry_run", NOW)
        stale = alert_snapshot(self.path, "zerodha", "dry_run", NOW + timedelta(seconds=31))
        missing = alert_snapshot(self.path.with_suffix(".missing"), "zerodha", "dry_run", NOW)
        self.assertIsNone(changes(normal, normal))
        self.assertEqual(changes(normal, stale)["status"], "Blocked")
        self.assertEqual(changes(stale, missing)["cleared"], [])
        self.assertEqual(changes(stale, normal)["cleared"], ["watch"])
        with (
            patch("execution.cli.alert_snapshot", side_effect=[normal, normal, stale, normal]),
            patch("execution.cli.time.sleep", side_effect=[None, None, None, KeyboardInterrupt]),
            redirect_stdout(StringIO()) as buf,
        ):
            result = main(["--db", str(self.path), "alerts", "--broker", "zerodha", "--watch"])
        self.assertEqual(result, 0)
        rows = [json.loads(line) for line in buf.getvalue().splitlines()]
        self.assertEqual([r["health"] for r in rows], ["Healthy", "Stale", "Healthy"])

    def test_ledger_read_failure_never_clears_alerts(self):
        self.assertTrue(self.engine.submit_entry(self.req).accepted)
        self.write(floating=-850)
        first = alert_snapshot(self.path, "zerodha", "dry_run", NOW)
        self.write(floating=-880)
        second = alert_snapshot(self.path, "zerodha", "dry_run", NOW)
        self.assertIsNone(changes(first, second))
        self.write(floating=-1050)
        urgent = alert_snapshot(self.path, "zerodha", "dry_run", NOW)
        self.assertEqual(changes(second, urgent)["status"], "Blocked")
        with redirect_stdout(StringIO()) as out:
            code = main(
                ["--db", str(self.path.with_suffix(".missing")), "alerts", "--broker", "zerodha"]
            )
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out.getvalue())["health"], "Unavailable")

    def test_recovery_exercise_is_disposable_and_isolated(self):
        before = self.path.read_bytes()
        with (
            patch("execution.brokers.ZerodhaKiteAdapter.place_order", side_effect=AssertionError),
            patch("execution.brokers.VantageMT5Adapter.place_order", side_effect=AssertionError),
        ):
            result = recovery_drill()
        self.assertTrue(result["paper_only"])
        steps = [s["snapshot"] for s in result["steps"]]
        self.assertEqual(len(steps), 6)
        self.assertEqual(steps[1]["health"], "Check monitor")
        self.assertEqual(steps[2]["health"], "Stale")
        self.assertEqual(steps[3]["safety"]["remaining"], 119.58)
        self.assertEqual(steps[3]["safety"]["marked"], -880.42)
        self.assertEqual(len(steps[3]["positions"]), 1)
        self.assertEqual(steps[-1]["realized"], -1288.35)
        self.assertTrue(steps[-1]["halted"])
        self.assertEqual(len(steps[-1]["orders"]), 2)
        self.assertFalse(steps[-1]["positions"] or steps[-1]["pending"])
        self.assertEqual(before, self.path.read_bytes())
