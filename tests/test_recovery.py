"""Real SQLite and fake brokers only. No network or terminal required."""

import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

from core.quant import history
from execution.engine import ExecutionEngine, signal_from_bars
from execution.ledger import IST, TradeLedger
from execution.models import ExecutionMode, OrderRequest, OrderResult, RiskLimits
from execution.monitor import Monitor
from execution.strategy import Plan, Strategy

SYMBOL = "NIFTY26D2225600CE"


class Broker:
    def __init__(self):
        self.sent = []
        self.states = {}
        self.remote = []
        self.cancelled = []
        self.value = 100
        self.identity = "account-a"
        self.crash = False

    def account(self):
        return self.identity

    def validate_contract(self, req, day):
        pass

    def place_order(self, req):
        self.sent.append(req)
        oid = str(len(self.sent))
        self.states[req.tag] = OrderResult(True, "SUBMITTED", oid)
        if self.crash:
            raise SystemExit("process killed after transmission")
        # Deliberately include bogus fill fields in an acknowledgment.
        return OrderResult(True, "SUBMITTED", oid, req.price, req.quantity)

    def order_status(self, req, oid):
        return self.states.get(req.tag)

    def working_orders(self):
        return {r.order_id for r in self.states.values() if r.status in ("SUBMITTED", "PARTIAL")}

    def get_positions(self):
        return self.remote

    def book(self, symbol):
        return self.value - 0.05, self.value

    def quote(self, symbol):
        return self.value

    def cancel_order(self, oid):
        self.cancelled.append(oid)
        return OrderResult(True, "SUBMITTED", oid)

    def fill(self, qty=65, px=100, status="FILLED", balance=None):
        self.states[self.sent[-1].tag] = OrderResult(True, status, str(len(self.sent)), px, qty)
        if balance is None:
            balance = qty if self.sent[-1].side == "BUY" else 0
        self.remote = [{"symbol": SYMBOL, "ticket": None, "qty": balance}] if balance else []


class Recovery(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.file = Path(self.tmp.name) / "journal.sqlite"
        self.clock = datetime(2026, 12, 21, 10, 0, tzinfo=IST)
        self.b = Broker()
        self.e = self.start()
        self.req = OrderRequest(
            "zerodha", SYMBOL, "BUY", 65, "s", "key", price=100, sl_pct=20, tp_pct=40
        )

    def start(self):
        db = TradeLedger(self.file)
        self.addCleanup(db.close)
        return ExecutionEngine(
            db,
            {"zerodha": self.b},
            RiskLimits(require_static_ip_env=False),
            ExecutionMode.LIVE,
            now=lambda: self.clock,
        )

    def positions(self):
        return self.e.ledger.list_open_positions("zerodha", ExecutionMode.LIVE)

    def open(self):
        self.assertTrue(self.e.submit_entry(self.req).accepted)
        self.b.fill()
        self.assertEqual(self.e.reconcile("zerodha"), {})
        return self.positions()[0]

    def test_only_verified_fills_affect_exposure(self):
        result = self.e.submit_entry(self.req)
        self.assertEqual((result.filled_qty, result.fill_price), (0, None))
        self.assertFalse(self.positions())
        self.b.fill(25, 99, "PARTIAL")
        for _ in range(2):
            self.e.reconcile("zerodha")
            self.assertEqual(self.positions()[0].quantity, 25)
        self.b.fill(65, 98)
        self.e.reconcile("zerodha")
        p = self.positions()[0]
        self.assertEqual((p.entry_price, p.quantity, p.sl_price), (98, 65, 78.4))
        self.assertTrue(self.e.close_position(p, 110, "tp").accepted)
        self.assertEqual(len(self.positions()), 1)
        self.assertFalse(self.e.close_position(p, 110, "sl").accepted)
        self.b.fill(30, 110, "PARTIAL", 35)
        self.e.reconcile("zerodha")
        self.assertEqual(self.positions()[0].quantity, 35)
        self.b.fill(65, 108)
        self.e.reconcile("zerodha")
        self.assertFalse(self.positions())
        self.assertFalse(self.e.close_position(p, 90, "time").accepted)
        self.assertEqual(len(self.b.sent), 2)
        from core.quant import option_cost

        expected = (
            650
            - option_cost(65 * 98, True, "2026-12-21")
            - option_cost(65 * 108, False, "2026-12-21")
        )
        self.assertAlmostEqual(
            self.e.ledger.daily_realized_pnl("zerodha", "2026-12-21"), expected, 2
        )

    def test_concurrent_claim_across_connections(self):
        other = self.start()
        barrier = Barrier(2)

        def send(engine):
            barrier.wait(timeout=5)
            return engine.submit_entry(self.req).accepted

        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sum(pool.map(send, [self.e, other])), 1)
        self.assertEqual(len(self.b.sent), 1)

    def test_restart_after_transmission_and_lost_reply(self):
        self.b.crash = True
        with self.assertRaises(SystemExit):
            self.e.submit_entry(self.req)
        self.assertEqual(self.e.ledger.order("key")["status"], "INTENT")
        self.b.crash = False
        self.e = self.start()
        self.b.fill()
        self.assertFalse(self.e.submit_entry(self.req).accepted)
        self.assertEqual(self.positions()[0].quantity, 65)
        self.assertEqual(len(self.b.sent), 1)

    def test_unknown_order_blocks_new_risk(self):
        self.e.submit_entry(self.req)
        self.b.states.clear()
        self.assertIn(SYMBOL, self.e.reconcile("zerodha"))
        self.assertFalse(self.e.submit_entry(replace(self.req, idempotency_key="other")).accepted)

    def test_mixed_modes_cannot_close_each_other(self):
        paper = ExecutionEngine(self.e.ledger)
        self.assertTrue(paper.submit_entry(self.req).accepted)
        p = self.start().ledger.list_open_positions()[0]
        self.assertFalse(self.e.close_position(p, 99, "sl").accepted)
        self.assertEqual(self.b.sent, [])

    def test_missing_broker_position_and_wrong_account(self):
        p = self.open()
        self.b.remote = []
        self.assertFalse(self.e.close_position(p, 90, "sl").accepted)
        self.b.identity = "account-b"
        self.assertFalse(self.e.close_position(p, 90, "sl").accepted)
        self.assertEqual(len(self.b.sent), 1)

    def test_automatic_exit_and_confirmation_after_restart(self):
        self.open()
        self.clock = self.clock.replace(hour=15, minute=15)
        self.e = self.start()
        watch = Monitor(self.e, "zerodha")
        self.assertEqual(watch.cycle()["orders"], [[SYMBOL, "time", "SUBMITTED"]])
        watch.cycle()
        self.assertEqual(len(self.b.sent), 2)
        self.assertEqual(self.b.sent[-1].side, "SELL")
        self.assertTrue(self.positions())
        self.b.fill(65, 88)
        watch.cycle()
        self.assertFalse(self.positions())

    def test_reconcile_exception_does_not_send_blind_orders(self):
        self.open()
        watch = Monitor(self.e, "zerodha")
        self.b.value = 70
        with patch.object(self.b, "get_positions", side_effect=TimeoutError):
            self.assertIn("*", watch.cycle()["issues"])
        self.assertEqual(len(self.b.sent), 1)
        self.assertEqual(watch.cycle()["orders"][0][1], "sl")

    def test_target_exit(self):
        self.open()
        self.b.value = 145
        self.assertEqual(Monitor(self.e, "zerodha").cycle()["orders"][0][1], "tp")

    def test_kill_cancels_unfilled_remainder_then_closes_confirmed_part(self):
        self.e.submit_entry(self.req)
        self.b.fill(25, 99, "PARTIAL")
        self.e.ledger.trigger_kill_switch("stop")
        watch = Monitor(self.start(), "zerodha")
        watch.cycle()
        watch.cycle()
        self.assertEqual(self.b.cancelled, ["1"])
        self.assertEqual(len(self.b.sent), 1)
        self.b.fill(25, 99, "CANCELLED", 25)
        watch.cycle()
        self.assertEqual((self.b.sent[-1].side, self.b.sent[-1].quantity), ("SELL", 25))

    def test_no_short_options_or_after_hours_or_invalid_inputs(self):
        for update in (
            {"side": "SELL"},
            {"quantity": float("nan")},
            {"price": float("inf")},
            {"sl_pct": None},
        ):
            self.assertFalse(self.e.submit_entry(replace(self.req, **update)).accepted)
        self.clock = self.clock.replace(hour=15, minute=15)
        self.assertFalse(self.e.submit_entry(self.req).accepted)
        self.assertEqual(self.b.sent, [])

    def test_legacy_live_records_require_audit(self):
        self.e.submit_entry(self.req)
        with self.e.ledger.atomic() as c:
            c.execute("UPDATE orders SET request_json=NULL")
        with self.assertRaisesRegex(RuntimeError, "legacy"):
            self.start().reconcile("zerodha")

    def test_paper_gold_multiplier(self):
        paper = ExecutionEngine(self.e.ledger)
        r = replace(
            self.req,
            broker="vantage_mt5",
            symbol="XAUUSD",
            price=3000,
            quantity=1,
            contract_size=100,
        )
        a = paper.submit_entry(r)
        p = paper.ledger.list_open_positions()[0]
        b = paper.close_position(p, 2999, "sl")
        self.assertAlmostEqual(
            paper.ledger.daily_realized_pnl(r.broker),
            round((b.fill_price - a.fill_price) * 100, 2),
            2,
        )

    def test_post_archive_completed_bar_no_delayed_signal(self):
        bars = history()["NIFTY"]["2026-12-17"][0]
        future = [replace(b, t=b.t.replace("2026-12-17", "2026-12-21")) for b in bars]
        args = ("NIFTY", ["sweep", "fvg", "bos"], 2)
        self.assertEqual(signal_from_bars(future[:62], *args)[:2], (61, 1))
        self.assertIsNone(signal_from_bars(future[:63], *args))
        with self.assertRaises(ValueError):
            signal_from_bars(future[1:], *args)

    def test_automated_atm_call_once_after_restart(self):
        self.clock = self.clock.replace(hour=14, minute=25)
        bars = history()["NIFTY"]["2026-12-17"][0][:62]
        bars = [replace(b, t=b.t.replace("2026-12-17", "2026-12-21")) for b in bars]
        plan = Plan(market="NIFTY", rules=["sweep", "fvg", "bos"], required=2, size=1, stop_pct=20)
        contract = dict(
            name="NIFTY",
            expiry="2026-12-22",
            instrument_type="CE",
            lot_size="65",
            strike=50 * int((bars[-1].close + 25) / 50),
            tradingsymbol=SYMBOL,
        )
        with (
            patch.object(Strategy, "_bars", return_value=bars),
            patch("execution.strategy.contracts", return_value=[contract]),
        ):
            for i in range(2):
                runner = Monitor(self.start(), "zerodha", plan=Strategy(plan, "zerodha"))
                report = runner.cycle()
                if i == 0:
                    self.assertEqual(report["orders"], [["signal", "entry", "SUBMITTED"]])
            self.assertEqual(len(self.b.sent), 1)
            self.assertEqual(
                (self.b.sent[0].symbol, self.b.sent[0].side, self.b.sent[0].quantity),
                (SYMBOL, "BUY", 65),
            )

    def test_signal_expiry_cancels_unfilled_order_and_waits_for_confirmation(self):
        req = replace(self.req, valid_until=self.clock.replace(minute=1).isoformat())
        self.assertTrue(self.e.submit_entry(req).accepted)
        monitor = Monitor(self.e, "zerodha")
        monitor.cycle()
        self.assertFalse(self.b.cancelled)
        self.clock = self.clock.replace(minute=1)
        monitor.cycle()
        monitor.cycle()
        self.assertEqual(self.b.cancelled, ["1"])
        self.assertEqual(len(self.e.ledger.pending("zerodha", ExecutionMode.LIVE)), 1)
        self.b.states[self.b.sent[-1].tag] = OrderResult(True, "CANCELLED", "1")
        monitor.cycle()
        self.assertFalse(self.e.ledger.pending("zerodha", ExecutionMode.LIVE))
        self.assertFalse(self.positions())
