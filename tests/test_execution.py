"""Unit tests for SQLite trade ledger, risk guardrails, broker adapters, engine, and CLI."""

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from execution.brokers import (
    VantageMT5Adapter,
    ZerodhaKiteAdapter,
    build_kite_option_symbol,
    normalize_mt5_volume,
    slice_quantity,
)
from execution.cli import LIVE_CONFIRM_TOKEN
from execution.cli import main as cli_main
from execution.engine import ExecutionEngine, compute_sl_tp, evaluate_exit
from execution.ledger import TradeLedger
from execution.models import (
    ExecutionMode,
    OrderRequest,
    Position,
    RiskLimits,
)
from execution.risk import RiskGuard


class FakeClock:
    def __init__(self, t=100.0):
        self.t = t

    def __call__(self):
        return self.t


def nifty_req(idem="k1", qty=65, order_type="LIMIT", price=120.0, **kw):
    return OrderRequest(
        broker="zerodha",
        symbol="NIFTY26D2225600CE",
        side="BUY",
        quantity=qty,
        strategy_id="test_nifty",
        idempotency_key=idem,
        order_type=order_type,
        price=price if order_type == "LIMIT" else None,
        reference_price=price,
        sl_pct=30.0,
        tp_pct=None,
        **kw,
    )


class LedgerAndRiskTests(unittest.TestCase):
    def setUp(self):
        self.ledger = TradeLedger(":memory:")

    def tearDown(self):
        self.ledger.close()

    def test_invalid_signal_deadlines_and_spread_limits_are_rejected(self):
        engine = ExecutionEngine(self.ledger)
        for i, kwargs in enumerate((
            {"valid_until": "tomorrow"},
            {"valid_until": ""},
            {"max_spread_pct": float("nan")},
            {"max_spread_pct": -1},
        )):
            with self.subTest(kwargs=kwargs):
                key = f"invalid-{i}"
                result = engine.submit_entry(nifty_req(key, **kwargs))
                self.assertEqual(result.status, "REJECTED")
                self.assertFalse(self.ledger.has_idempotency_key(key))

    def test_idempotency_blocks_duplicates(self):
        eng = ExecutionEngine(self.ledger, mode=ExecutionMode.DRY_RUN)
        r1 = eng.submit_entry(nifty_req("dup-1"), trade_date="2026-12-18")
        r2 = eng.submit_entry(nifty_req("dup-1"), trade_date="2026-12-18")
        self.assertTrue(r1.accepted)
        self.assertFalse(r2.accepted)
        self.assertIn("Duplicate", r2.message)

    def test_kill_switch_blocks_entry_but_allows_exit(self):
        eng = ExecutionEngine(self.ledger, mode=ExecutionMode.DRY_RUN)
        r1 = eng.submit_entry(nifty_req("e1"), trade_date="2026-12-18")
        self.assertTrue(r1.accepted)
        self.ledger.trigger_kill_switch("manual halt")
        r2 = eng.submit_entry(nifty_req("e2"), trade_date="2026-12-18")
        self.assertFalse(r2.accepted)
        self.assertIn("Kill switch", r2.message)
        pos = self.ledger.list_open_positions("zerodha")[0]
        cex = eng.close_position(pos, 110.0, "manual_flat", trade_date="2026-12-18")
        self.assertTrue(cex.accepted)
        self.assertEqual(len(self.ledger.list_open_positions("zerodha")), 0)

    def test_daily_loss_auto_trips_kill_switch(self):
        limits = RiskLimits(max_daily_loss=500.0, max_open_positions=2, max_order_qty=195.0)
        eng = ExecutionEngine(self.ledger, limits=limits, mode=ExecutionMode.DRY_RUN)
        eng.submit_entry(nifty_req("loss1", price=100.0), trade_date="2026-12-18")
        pos = self.ledger.list_open_positions("zerodha")[0]
        eng.close_position(pos, 70.0, "sl", trade_date="2026-12-18")
        self.assertIsNotNone(self.ledger.kill_switch_reason())
        r2 = eng.submit_entry(nifty_req("loss2", price=100.0), trade_date="2026-12-18")
        self.assertFalse(r2.accepted)

    def test_zerodha_requires_market_protection_and_static_ip_for_live(self):
        guard = RiskGuard(self.ledger, RiskLimits())
        unprotected = nifty_req("m1", order_type="MARKET", price=120.0, market_protection_pct=None)
        self.assertFalse(guard.check_entry(unprotected, ExecutionMode.DRY_RUN).allowed)
        protected = nifty_req("m2", order_type="MARKET", price=120.0, market_protection_pct=1.0)
        self.assertTrue(guard.check_entry(protected, ExecutionMode.DRY_RUN).allowed)
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("KITE_STATIC_IP_CONFIRMED", None)
            self.assertFalse(guard.check_entry(protected, ExecutionMode.LIVE).allowed)
        with patch.dict(os.environ, {"KITE_STATIC_IP_CONFIRMED": "1"}):
            self.assertTrue(guard.check_entry(protected, ExecutionMode.LIVE).allowed)

    def test_rate_limiter_enforces_rolling_window(self):
        clock = FakeClock(50.0)
        guard = RiskGuard(self.ledger, RiskLimits(max_orders_per_sec=2), clock=clock)
        self.assertTrue(guard.rate_limiter.allow())
        self.assertTrue(guard.rate_limiter.allow())
        self.assertFalse(guard.rate_limiter.allow())
        clock.t += 1.01
        self.assertTrue(guard.rate_limiter.allow())

    def test_sl_tp_and_exit_evaluator(self):
        req_opt = nifty_req(price=100.0)
        self.assertEqual(compute_sl_tp(req_opt, 100.0), (70.0, None))
        pos = Position(
            "p1", "zerodha", "SYM", "BUY", 65, 100.0, "s", "t", sl_price=70.0, exit_time_ist="15:15"
        )
        self.assertEqual(evaluate_exit(pos, 69.9, "11:00"), "sl")
        self.assertEqual(evaluate_exit(pos, 110.0, "15:15"), "time")
        self.assertIsNone(evaluate_exit(pos, 110.0, "14:00"))

        req_fx = OrderRequest(
            broker="vantage_mt5",
            symbol="XAUUSD",
            side="SELL",
            quantity=1.0,
            strategy_id="g",
            idempotency_key="gx1",
            sl_bps=30.0,
            tp_bps=60.0,
        )
        sl, tp = compute_sl_tp(req_fx, 4000.0)
        self.assertEqual((sl, tp), (4012.0, 3976.0))


class BrokerAdapterTests(unittest.TestCase):
    def test_kite_symbol_and_slicing(self):
        self.assertEqual(build_kite_option_symbol("2026-12-22", 25600, "CE"), "NIFTY26D2225600CE")
        self.assertEqual(
            build_kite_option_symbol("2026-12-29", 25600, "PE", monthly=True), "NIFTY26DEC25600PE"
        )
        self.assertEqual(slice_quantity(4000, freeze_qty=1800), [1800, 1800, 400])
        with self.assertRaises(ValueError):
            slice_quantity(20000, freeze_qty=1800, max_slices=10)

    def test_zerodha_adapter_mocked_http(self):
        calls = []

        def fake_http(method, url, headers, data=None):
            calls.append((method, url, headers, data))
            return {"status": "success", "data": {"order_id": f"OID{len(calls)}"}}

        ad = ZerodhaKiteAdapter(api_key="ak", access_token="at", http_fn=fake_http, freeze_qty=1800)
        res = ad.place_order(nifty_req("z1", qty=2000, price=125.03))
        self.assertTrue(res.accepted)
        self.assertEqual(res.order_id, "OID1,OID2")
        self.assertEqual([c[3]["quantity"] for c in calls], [1800, 200])
        self.assertEqual(
            calls[0][3]["price"], 125.00
        )  # BUY rounding may never exceed the requested limit
        self.assertEqual(res.filled_qty, 0)
        self.assertIsNone(res.fill_price)
        self.assertEqual(calls[0][2]["Authorization"], "token ak:at")

    def test_zerodha_adapter_missing_creds(self):
        ad = ZerodhaKiteAdapter(api_key="", access_token="")
        res = ad.place_order(nifty_req("z2"))
        self.assertFalse(res.accepted)
        self.assertEqual(res.status, "ERROR")

    @patch.dict(os.environ, {"VANTAGE_LOGIN": "7", "VANTAGE_SERVER": "Vantage-Demo"})
    def test_mt5_volume_normalization_and_adapter(self):
        self.assertEqual(normalize_mt5_volume(0.037, 0.01, 10.0, 0.01), 0.03)
        with self.assertRaises(ValueError):
            normalize_mt5_volume(0.005, 0.01, 10.0, 0.01)

        sent = {}

        class FakeMT5:
            TRADE_ACTION_DEAL = 1
            ORDER_TYPE_BUY = 0
            ORDER_TYPE_SELL = 1
            ORDER_TIME_GTC = 0
            ORDER_FILLING_IOC = 1
            TRADE_RETCODE_DONE = 10009
            TIMEFRAME_M5 = 5

            def account_info(self):
                return SimpleNamespace(
                    login=7,
                    company="Vantage",
                    server="Vantage-Demo",
                    currency="USD",
                    trade_allowed=True,
                    trade_expert=True,
                )

            def history_deals_get(self, ticket):
                return [
                    SimpleNamespace(
                        order=999111, position_id=12345, commission=0, fee=0, volume=0.05
                    )
                ]

            def terminal_info(self):
                return SimpleNamespace(connected=True, trade_allowed=True)

            def symbol_select(self, sym, flag):
                return True

            def symbol_info(self, sym):
                return SimpleNamespace(
                    volume_min=0.01,
                    volume_max=10.0,
                    volume_step=0.01,
                    digits=2,
                    trade_contract_size=100,
                )

            def symbol_info_tick(self, sym):
                return SimpleNamespace(ask=4000.0, bid=3999.5, time=__import__("time").time())

            def order_send(self, payload):
                sent.update(payload)
                return SimpleNamespace(
                    retcode=10009, order=999111, deal=1, volume=0.05, price=4000.0, comment="filled"
                )

            def copy_rates_from_pos(self, sym, tf, start, count):
                return [
                    {
                        "time": 1766190000,
                        "open": 4000.0,
                        "high": 4002.0,
                        "low": 3999.0,
                        "close": 4001.0,
                        "tick_volume": 42,
                    }
                ]

        ad = VantageMT5Adapter(mt5_client=FakeMT5())
        req = OrderRequest(
            broker="vantage_mt5",
            symbol="XAUUSD",
            side="BUY",
            quantity=0.05,
            order_type="MARKET",
            strategy_id="xau_ch",
            idempotency_key="m1",
            sl_bps=30.0,
            tp_bps=60.0,
        )
        res = ad.place_order(req)
        self.assertTrue(res.accepted)
        self.assertEqual(res.order_id, "999111")
        self.assertEqual(sent["volume"], 0.05)
        self.assertEqual(sent["sl"], 3988.0)
        self.assertEqual(sent["tp"], 4024.0)
        bars = ad.fetch_bars("XAUUSD", "M5", 1)
        self.assertEqual(len(bars), 1)
        self.assertEqual(bars[0]["close"], 4001.0)


class CLITests(unittest.TestCase):
    def test_cli_demo_status_kill_reset(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "test.sqlite3")
            self.assertEqual(cli_main(["--db", db, "demo-run"]), 0)
            self.assertEqual(cli_main(["--db", db, "status"]), 0)
            self.assertEqual(cli_main(["--db", db, "kill", "--reason", "drill"]), 0)
            self.assertEqual(cli_main(["--db", db, "reset-kill"]), 0)

    def test_cli_refuses_live_without_confirm_token(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "test.sqlite3")
            with self.assertRaises(SystemExit):
                cli_main(
                    [
                        "--db",
                        db,
                        "order",
                        "--broker",
                        "zerodha",
                        "--symbol",
                        "NIFTY26D2225600CE",
                        "--side",
                        "BUY",
                        "--qty",
                        "65",
                        "--strategy",
                        "t",
                        "--idempotency-key",
                        "x",
                        "--price",
                        "100",
                        "--live",
                    ]
                )
            # With wrong token, still refuses
            with self.assertRaises(SystemExit):
                cli_main(
                    [
                        "--db",
                        db,
                        "order",
                        "--broker",
                        "zerodha",
                        "--symbol",
                        "NIFTY26D2225600CE",
                        "--side",
                        "BUY",
                        "--qty",
                        "65",
                        "--strategy",
                        "t",
                        "--idempotency-key",
                        "x",
                        "--price",
                        "100",
                        "--live",
                        "--confirm-live",
                        LIVE_CONFIRM_TOKEN + "_NO",
                    ]
                )


class KiteAuthTests(unittest.TestCase):
    def test_checksum_and_token_exchange(self):
        import hashlib

        from execution.kite_auth import (
            check_session,
            compute_checksum,
            exchange_request_token,
            list_nifty_expiries,
            resolve_nifty_option,
        )

        expected = hashlib.sha256(b"mykeyreqtokmysecret").hexdigest()
        self.assertEqual(compute_checksum("mykey", "reqtok", "mysecret"), expected)

        seen = {}

        def fake_http(method, url, headers, data=None):
            seen["url"] = url
            seen["data"] = data
            return {
                "status": "success",
                "data": {"access_token": "tok123", "login_time": "2026-12-20 09:00:00"},
            }

        res = exchange_request_token("mykey", "mysecret", "reqtok", http_fn=fake_http)
        self.assertEqual(res["access_token"], "tok123")
        self.assertEqual(seen["data"]["checksum"], expected)

        def fake_check(method, url, headers, data=None):
            if url.endswith("/user/profile"):
                return {
                    "status": "success",
                    "data": {
                        "user_type": "individual",
                        "exchanges": ["NSE", "NFO"],
                        "products": ["MIS"],
                        "order_types": ["LIMIT"],
                    },
                }
            return {
                "status": "success",
                "data": {
                    "equity": {"available": {"cash": 100000, "live_balance": 100000}, "net": 100000}
                },
            }

        info = check_session("mykey", "tok123", http_fn=fake_check)
        self.assertTrue(info["ok"])
        self.assertEqual(info["net_margin"], 100000)

        sample = [
            {
                "name": "NIFTY",
                "instrument_type": "CE",
                "expiry": "2026-12-22",
                "strike": "25600",
                "tradingsymbol": "NIFTY26D2225600CE",
                "instrument_token": "12345",
                "lot_size": "65",
                "tick_size": "0.05",
                "exchange": "NFO",
            },
            {
                "name": "BANKNIFTY",
                "instrument_type": "CE",
                "expiry": "2026-12-29",
                "strike": "52000",
                "tradingsymbol": "BANKNIFTY26DEC52000CE",
                "instrument_token": "99999",
                "lot_size": "30",
                "tick_size": "0.05",
                "exchange": "NFO",
            },
        ]
        self.assertEqual(list_nifty_expiries(sample), ["2026-12-22"])
        c = resolve_nifty_option("2026-12-22", 25600, "CE", instruments=sample)
        self.assertEqual(
            (c["tradingsymbol"], c["lot_size"], c["instrument_token"]),
            ("NIFTY26D2225600CE", 65, 12345),
        )


if __name__ == "__main__":
    unittest.main()
