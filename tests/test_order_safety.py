"""Broker protocol regressions with local fixtures."""

import io
import os
import time
import unittest
import zipfile
from dataclasses import replace
from types import SimpleNamespace as NS
from unittest.mock import patch

from core.walkforward import (
    evaluate_nifty_sl_tp,
    resolve_sl_tp_directional,
    resolve_sl_tp_long,
    walk_forward,
)
from execution.brokers import VantageMT5Adapter, ZerodhaKiteAdapter
from execution.models import OrderRequest


class Terminal:
    TRADE_ACTION_DEAL = 1
    TRADE_ACTION_PENDING = 5
    TRADE_RETCODE_DONE = 10009
    ORDER_TYPE_BUY = 0
    ORDER_TYPE_SELL = 1
    ORDER_TYPE_BUY_LIMIT = 2
    ORDER_TYPE_SELL_LIMIT = 3
    ORDER_TIME_GTC = 0
    ORDER_FILLING_IOC = 1
    ORDER_FILLING_RETURN = 2

    def __init__(self):
        self.sent = []
        self.deals = []
        self.pending = []
        self.historical = []
        self.positions = []
        self.login = 123
        self.code = 10008

    def account_info(self):
        return NS(
            login=self.login,
            server="Vantage-Demo",
            company="Vantage",
            currency="USD",
            trade_allowed=True,
            trade_expert=True,
        )

    def terminal_info(self):
        return NS(connected=True, trade_allowed=True)

    def symbol_select(self, symbol, active):
        return True

    def symbol_info(self, symbol):
        return NS(
            digits=2, volume_min=0.01, volume_max=50, volume_step=0.01, trade_contract_size=100
        )

    def symbol_info_tick(self, symbol):
        return NS(ask=3000, bid=2999, time=time.time())

    def order_send(self, request):
        self.sent.append(request)
        return NS(retcode=self.code, order=1234, volume=0.4, price=3000, deal=77)

    def orders_get(self):
        return self.pending

    def positions_get(self):
        return self.positions

    def history_orders_get(self, *args):
        return self.historical

    def history_deals_get(self, *args, **kwargs):
        return self.deals


@patch.dict(os.environ, {"VANTAGE_LOGIN": "123", "VANTAGE_SERVER": "Vantage-Demo"})
class BrokerSafety(unittest.TestCase):
    def setUp(self):
        self.mt = Terminal()
        self.ad = VantageMT5Adapter(self.mt)
        self.req = OrderRequest(
            "vantage_mt5", "XAUUSD", "BUY", 1, "strategy", "id", price=2950, sl_pct=5
        )
        self.deal = NS(
            position_id=88,
            volume=0.4,
            price=3000,
            symbol="XAUUSD",
            order=1234,
            type=0,
            commission=-1,
            profit=0,
            swap=0,
            fee=0,
        )
        self.order = NS(
            ticket=1234,
            symbol="XAUUSD",
            magic=self.req.magic,
            comment=self.req.tag,
            volume_initial=1,
            volume_current=0.6,
            state=3,
        )

    def test_dispatch_rechecks_spread_after_preflight(self):
        req = replace(self.req, max_spread_pct=0.01)
        self.assertEqual(self.ad.place_order(req).status, "REJECTED")
        self.assertFalse(self.mt.sent)
        kite_req = OrderRequest(
            "zerodha", "NIFTY26D2225600CE", "BUY", 65, "s", "key", price=100, max_spread_pct=1
        )
        with patch("execution.brokers._default_kite_http") as http:
            kite = ZerodhaKiteAdapter("demo", "demo")
            with patch.object(kite, "book", return_value=(98, 100)):
                self.assertEqual(kite.place_order(kite_req).status, "REJECTED")
            with patch.object(kite, "book", side_effect=TimeoutError):
                self.assertEqual(kite.place_order(kite_req).status, "REJECTED")
            http.assert_not_called()

    def test_deadline_is_checked_again_before_dispatch(self):
        req = replace(self.req, valid_until="2001-01-01T09:20:00+05:30")
        self.assertEqual(self.ad.place_order(req).status, "REJECTED")
        self.assertFalse(self.mt.sent)

    def test_resting_limit_not_market(self):
        result = self.ad.place_order(self.req)
        self.assertEqual((result.status, result.filled_qty), ("SUBMITTED", 0))
        sent = self.mt.sent[0]
        self.assertEqual(
            (sent["type"], sent["action"], sent["price"], sent["sl"]), (2, 5, 2950, 2802.5)
        )
        self.assertFalse(self.ad.place_order(replace(self.req, price=3100)).accepted)
        self.assertEqual(len(self.mt.sent), 1)

    def test_account_and_size_mismatch_do_not_send(self):
        self.assertFalse(self.ad.place_order(replace(self.req, quantity=0.053)).accepted)
        self.mt.login = 456
        self.assertFalse(self.ad.place_order(self.req).accepted)
        self.assertFalse(self.mt.sent)

    def test_partial_execution_uses_deal_volume_and_position_id(self):
        self.mt.code = 10010
        self.mt.deals = [self.deal]
        self.mt.pending = [self.order]
        result = self.ad.place_order(replace(self.req, order_type="MARKET", price=None))
        self.assertEqual(
            (result.status, result.filled_qty, result.position_ticket, result.fees),
            ("PARTIAL", 0.4, 88, 1),
        )
        self.assertEqual(result.contract_size, 100)

    def test_close_has_ticket_and_actual_deal_profit(self):
        self.mt.code = 10009
        self.mt.positions = [NS(symbol="XAUUSD", ticket=88, volume=1, type=0)]
        self.mt.historical = [self.order]
        self.order.state = 4
        self.order.volume_current = 0
        self.deal.volume = 1
        self.deal.profit = -100
        self.deal.type = 1
        self.mt.deals = [self.deal]
        close = replace(self.req, order_type="MARKET", side="SELL", position_ticket=88, sl_pct=None)
        self.assertFalse(self.ad.place_order(replace(close, position_ticket=77)).accepted)
        report = self.ad.place_order(close)
        self.assertEqual((report.profit, self.mt.sent[0]["position"]), (-100, 88))

    def test_kite_ack_then_order_book_confirmation(self):
        req = OrderRequest("zerodha", "NIFTY26D2225600CE", "BUY", 65, "s", "key", price=100)

        def fake(method, url, headers, data=None):
            body = (
                {"order_id": "1"}
                if method == "POST"
                else [
                    dict(
                        order_id="1",
                        tradingsymbol=req.symbol,
                        quantity=65,
                        product="MIS",
                        exchange="NFO",
                        transaction_type="BUY",
                        status="COMPLETE",
                        average_price=98,
                        filled_quantity=65,
                        tag=req.tag,
                    )
                ]
            )
            return {"status": "success", "data": body}

        ad = ZerodhaKiteAdapter("key", "token", fake)
        self.assertEqual(ad.place_order(req).filled_qty, 0)
        self.assertEqual(ad.order_status(req, None).fill_price, 98)


class ResearchSafety(unittest.TestCase):
    def test_boundary_has_no_future_high_or_low(self):
        self.assertEqual(
            resolve_sl_tp_long([("15:15", 100, 200, 0, 75)], 100, 20, 20), ("15:15", 100, "time")
        )
        for sign in (-1, 1):
            self.assertEqual(
                resolve_sl_tp_directional([("15:15", 100, 200, 0)], sign, 100, 20, 20),
                ("15:15", 100, "time"),
            )

    def test_stops_and_control_have_identical_coverage(self):
        a = evaluate_nifty_sl_tp(["rsi", "bollinger"], 2, sl_pct=99.99)
        b = evaluate_nifty_sl_tp(["rsi", "bollinger"], 2, matched_coverage=True)
        self.assertGreater(a["missing_bars"], 0)
        self.assertEqual(a["delta_vs_matched"], 0)
        self.assertEqual(a["daily"], b["daily"])
        self.assertEqual(a["matched_baseline"]["net"], b["overall"]["net"])

    def test_forward_selection_uses_no_test_scores(self):
        days = {f"2026-01-0{i}": None for i in range(1, 7)}
        results = [
            {"daily": dict(zip(days, values)), "excluded": {}}
            for values in ([1, 1, -100, 1, 5, 5], [0, 0, 100, 1, -5, -5])
        ]
        with (
            patch("core.walkforward.history", return_value={"NIFTY": days}),
            patch("core.walkforward.evaluate_nifty_sl_tp", side_effect=results),
        ):
            w = walk_forward("NIFTY", [{"rules": ["bos"]}, {"rules": ["ema"]}], n_folds=3)
        self.assertEqual([f["selected"] for f in w["folds"]], [0, 1])
        self.assertEqual(w["out_of_sample"]["net"], -109)

    def test_download_includes_execution_but_not_runtime_secrets(self):
        from app import download

        with zipfile.ZipFile(io.BytesIO(download().body)) as z:
            self.assertIn("Strata/execution/monitor.py", z.namelist())
            self.assertFalse(
                any(p.endswith((".env", ".db", ".sqlite3", ".log")) for p in z.namelist())
            )
