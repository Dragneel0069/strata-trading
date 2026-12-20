import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from core.engine import Bar, Settings, simulate
from core.feeds import history, price_quote, read_csv


def data():
    return [
        Bar(f"2025-01-{i:02}", x, x, x, x, 100, vol)
        for i, (x, vol) in enumerate(
            [(100, 90), (110, 95), (130, 15), (120, 20), (110, 90), (125, 30)], 1
        )
    ]


def settings(**kw):
    options = dict(
        strategy="delta", window=1, threshold=10, fee=0, slip=0, capital=1000, allocation=100
    )
    return Settings(**dict(options, **kw))


class EngineTests(unittest.TestCase):
    def test_next_open_and_end_liquidation(self):
        result = simulate(settings(), data())
        self.assertEqual(
            [(r["side"], r["price"]) for r in result["events"]],
            [("Buy", 110), ("Sell", 120), ("Buy", 125), ("Sell", 125)],
        )
        self.assertEqual(result["trades"][0]["qty"], 9)
        self.assertEqual(result["stats"]["equity"], 1090)
        self.assertEqual(result["trades"][1]["reason"], "End of replay")

    def test_slippage_fees_reconcile(self):
        result = simulate(settings(fee=10, slip=5), data())
        self.assertAlmostEqual(result["events"][0]["price"], 110 * 1.0005)
        self.assertAlmostEqual(result["trades"][0]["sell"], 120 * 0.9995)
        self.assertAlmostEqual(result["stats"]["fees"], sum(r["fee"] for r in result["events"]))
        self.assertAlmostEqual(result["stats"]["pnl"], sum(r["pnl"] for r in result["trades"]))
        self.assertEqual(result["position"], None)

    def test_no_lookahead(self):
        rows = data()
        a = simulate(settings(), rows)
        rows[2] = Bar(rows[2].t, 130, 500, 120, 440, 100, 95)
        b = simulate(settings(), rows)
        self.assertEqual(a["curve"][:2], b["curve"][:2])
        self.assertEqual(a["events"][0], b["events"][0])

    def test_book_side_and_spread(self):
        bars = [
            Bar.quote(str(i), p, p + 2, b, 20)
            for i, (p, b) in enumerate([(100, 40), (102, 10), (107, 10)])
        ]
        result = simulate(settings(strategy="book"), bars)
        self.assertEqual([x["price"] for x in result["events"]], [104, 107])
        self.assertEqual(result["stats"]["pnl"], 27)

    def test_book_and_delta_require_actual_fields(self):
        with self.assertRaisesRegex(ValueError, "bid"):
            simulate(settings(strategy="book"), data())
        with self.assertRaisesRegex(ValueError, "taker"):
            simulate(settings(), [price_quote(str(i), 100, 101) for i in range(3)])

    def test_drawdown_halts_remaining_buys(self):
        bars = [
            Bar(str(i), p, p, p, p, 100, 100)
            for i, p in enumerate([100, 100, 85, 80, 90, 100, 120])
        ]
        result = simulate(settings(loss_limit=10), bars)
        self.assertTrue(result["halted"])
        self.assertEqual(result["events"][-1]["reason"], "Drawdown limit")
        self.assertEqual(len(result["trades"]), 1)
        self.assertEqual(result["events"][-1]["price"], 80)
        self.assertAlmostEqual(result["stats"]["drawdown"], -20)

    def test_close_checked_stop(self):
        bars = [Bar(str(i), p, p, p, p, 100, 100) for i, p in enumerate([100, 100, 94, 91, 99])]
        result = simulate(settings(stop=5), bars)
        self.assertEqual(result["events"][1]["reason"], "Stop loss")
        self.assertEqual(result["events"][1]["price"], 91)

    def test_position_sizing(self):
        r = simulate(settings(capital=50), data())
        self.assertFalse(r["trades"])
        self.assertTrue(all(e["side"] == "Skip" for e in r["events"]))
        self.assertGreater(
            simulate(settings(capital=50, market="Crypto"), data())["events"][0]["qty"], 0
        )

    def test_parameter_validation(self):
        for cfg in [
            dict(fee=-1),
            dict(upper=10, strategy="rsi"),
            dict(strategy="ema", fast=30, slow=10),
            dict(start="2025-02-02", end="2024-01-01"),
            dict(capital=float("inf")),
        ]:
            with self.assertRaises(ValueError):
                settings(**cfg)
        with self.assertRaises(ValueError):
            simulate(Settings(), data())


class ImportTests(unittest.TestCase):
    def test_csv_variants(self):
        bars = read_csv(
            "<DATE>\t<TIME>\t<OPEN>\t<HIGH>\t<LOW>\t<CLOSE>\t<TICKVOL>\n2025.01.03\t09:00:00\t1\t2\t1\t2\t500"
        )
        self.assertEqual(
            (bars[0].t, bars[0].close, bars[0].volume), ("2025-01-03T09:00:00", 2, 500)
        )
        self.assertIsNone(bars[0].buy)
        q = read_csv("timestamp,bid,ask,bid_size,ask_size\n2025-01-01T09:15:00+05:30,5,6,10,20")
        self.assertEqual(q[0].t, "2025-01-01T03:45:00")
        self.assertEqual(q[0].ask_size, 20)

    def test_invalid_csv_rows(self):
        for bad in [
            "2025-01-01,3,1,1,2",
            "2025-01-01,1,2,1,nan",
            "2025-01-02,1,1,1,1\n2025-01-01,1,1,1,1",
        ]:
            with self.assertRaises(ValueError):
                read_csv("timestamp,open,high,low,close\n" + bad)

    @patch("core.feeds.kite_get")
    def test_zerodha_read_only(self, kite):
        kite.side_effect = [
            {"NSE:RELIANCE": {"instrument_token": 123}},
            {"candles": [["2025-02-04T09:15:00+0530", 10, 13, 9, 12, 30]]},
        ]
        cfg = Settings(source="kite")
        self.assertEqual(history(cfg)[0][0].close, 12)
        self.assertIn("instruments/historical/123/day", kite.call_args_list[1].args[0])

    @patch("core.feeds.availability", return_value={"mt5": True})
    def test_mt5_read_only(self, _):
        terminal = SimpleNamespace(
            initialize=lambda **k: True,
            shutdown=lambda: None,
            account_info=lambda: SimpleNamespace(company="Vantage", server="Test"),
            symbol_info=lambda s: SimpleNamespace(visible=True, currency_profit="USD"),
            TIMEFRAME_D1=1,
            TIMEFRAME_H1=2,
            TIMEFRAME_M15=3,
            TIMEFRAME_M5=4,
            TIMEFRAME_M1=5,
            copy_rates_range=lambda *args: [
                dict(time=1735689600, open=1, high=1.2, low=0.99, close=1.1, real_volume=50)
            ],
        )
        with patch.dict(sys.modules, {"MetaTrader5": terminal}):
            cfg = Settings(market="Forex", symbol="EURUSD", source="mt5")
            self.assertAlmostEqual(history(cfg)[0][0].close, 1.1)
            terminal.account_info = lambda: SimpleNamespace(company="Other", server="Test")
            with self.assertRaises(ValueError):
                history(cfg)


if __name__ == "__main__":
    unittest.main()
