"""Unit tests for live public intraday feeds and quick backtesting."""

import unittest
from unittest.mock import patch

from core.live_feed import catalog, compute_ema, fetch_live_candles, quick_backtest


class LiveFeedTests(unittest.TestCase):
    @staticmethod
    def trend(url, headers=None):
        return [[(1766102400 + i * 300) * 1000, 100 + i, 101 + i, 99 + i, 100 + i, 1]
                for i in range(30)]

    def test_ema_fill_and_fees_match_five_thirteen(self):
        result = quick_backtest("BTCUSDT", capital=1000, http_fn=self.trend)
        snap = fetch_live_candles("BTCUSDT", http_fn=self.trend)
        self.assertEqual(result["markers"][0]["t"], snap["candles"][13]["t"])
        buy = 113 * 1.0001
        qty = int(950 / (buy * 1.0005) * 1e8) / 1e8
        net = qty * (129 * 0.9999 * 0.9995 - buy * 1.0005)
        self.assertAlmostEqual(result["stats"]["net"], round(net, 2))
        self.assertAlmostEqual(snap["ema_fast"][4], 102.395062, places=6)

    def test_incomplete_bar_never_fills_or_liquidates(self):
        with patch("core.live_feed.time.time", return_value=1766102400 + 29 * 300 + 30):
            result = quick_backtest("BTCUSDT", http_fn=self.trend)
            self.assertEqual(result["bars"], 29)
            self.assertAlmostEqual(result["markers"][-1]["price"], 128 * 0.9999)

    def test_stale_crypto_and_unavailable_quotes(self):
        with patch("core.live_feed.time.time", return_value=1766202400):
            self.assertFalse(fetch_live_candles("BTCUSDT", http_fn=self.trend)["is_live"])
        for data in (TimeoutError(), {"chart": {"result": None}}, []):
            def offline(url):
                if isinstance(data, Exception):
                    raise data
                return data
            with self.assertRaisesRegex(ValueError, "unavailable"):
                fetch_live_candles("NIFTY", http_fn=offline)

    def test_snapshot_pins_backtest_to_displayed_prices(self):
        with patch("core.live_feed._CACHE", {}), patch("core.live_feed._http_get_json", self.trend):
            snap = fetch_live_candles("BTCUSDT")
            with patch("core.live_feed.time.time", return_value=1900000000):
                result = quick_backtest("BTCUSDT", snapshot=snap["snapshot"])
            self.assertEqual(result["bars"], len(snap["candles"]))
            with self.assertRaisesRegex(ValueError, "refresh"):
                quick_backtest("ETHUSDT", snapshot=snap["snapshot"])

    def test_bad_capital_is_not_replaced_with_default(self):
        for value in (0, -1, 99, float("nan"), float("inf")):
            with self.assertRaisesRegex(ValueError, "capital"):
                quick_backtest("BTCUSDT", capital=value, http_fn=self.trend)

    def test_no_signal_is_distinct_from_insufficient_capital(self):
        def yahoo(url):
            values = list(range(100, 130))
            quote = dict.fromkeys(("open", "high", "low", "close"), values)
            series = dict(timestamp=[1766115900 + 300 * i for i in range(30)],
                          indicators={"quote": [quote]})
            return {"chart": {"result": [series]}}
        self.assertIn("capital", quick_backtest("NIFTY", capital=114, http_fn=yahoo)["verdict"])
        self.assertIn("No signals", quick_backtest("NIFTY", strategy="rsi", capital=100, http_fn=yahoo)["verdict"])

    def test_yahoo_snapshot_is_not_a_closing_bar(self):
        # The vendor appends a quote at the 15:30 IST session boundary.
        times = [1766102400 + 36000 + delta for delta in (-300, -10, 0)]
        prices = [100, 110, 120]
        quote = dict.fromkeys(("open", "high", "low", "close"), prices)
        data = {"chart": {"result": [dict(timestamp=times, indicators={"quote": [quote]})]}}
        snap = fetch_live_candles("RELIANCE", http_fn=lambda url: data)
        self.assertEqual([c["t"] for c in snap["candles"]], ["2025-12-19T15:25:00"])
        self.assertEqual(snap["last_price"], 100)

    def test_partial_last_nse_hour_closes_at_session_end(self):
        times = [1766102400 + 9 * 3600 + 45 * 60]  # 15:15 IST
        quote = dict.fromkeys(("open", "high", "low", "close"), [100])
        data = {"chart": {"result": [dict(timestamp=times, indicators={"quote": [quote]})]}}
        for seconds, expected in [(899, 0), (900, 1)]:
            with patch("core.live_feed.time.time", return_value=times[0] + seconds):
                snap = fetch_live_candles("RELIANCE", "1h", http_fn=lambda url: data)
                self.assertEqual(snap["closed_bars"], expected)

    def test_catalog_contains_india_fx_and_crypto(self):
        c = catalog()
        syms = {i["symbol"] for i in c["instruments"]}
        self.assertTrue({"NIFTY", "XAUUSD", "EURUSD", "BTCUSDT"}.issubset(syms))
        self.assertGreaterEqual(len(c["strategies"]), 5)

    def test_compute_ema(self):
        vals = [10.0, 11.0, 12.0, 13.0, 14.0, 15.0]
        ema = compute_ema(vals, 3)
        self.assertIsNone(ema[0])
        self.assertIsNone(ema[1])
        self.assertEqual(ema[2], 11.25)  # Nautilus seeds with the first close.
        self.assertGreater(ema[-1], ema[2])

    @patch("core.live_feed.time.time", return_value=1766190000 + 40 * 300)
    def test_binance_live_candles_and_quick_backtest(self, clock):
        base_ms = 1766190000000
        rows = []
        px = 45000.0
        for i in range(40):
            drift = 120.0 if i % 14 < 8 else -90.0
            o = px
            c = px + drift
            rows.append([base_ms + i * 300000, str(o), str(max(o, c) + 40), str(min(o, c) - 40), str(c), "12.5"])
            px = c

        snap = fetch_live_candles("BTCUSDT", "5m", use_cache=False, http_fn=lambda url, headers=None: rows)
        self.assertEqual(snap["symbol"], "BTCUSDT")
        self.assertEqual(len(snap["candles"]), 40)
        self.assertEqual(len(snap["ema_fast"]), 40)
        self.assertEqual(len(snap["ema_slow"]), 40)
        self.assertTrue(snap["is_live"])

        bt = quick_backtest("BTCUSDT", "5m", "ema", capital=1000, http_fn=lambda url, headers=None: rows)
        self.assertIn("plain_english", bt)
        self.assertEqual(bt["bars"], 40)
        self.assertEqual(bt["currency_symbol"], "$")

    @patch.dict("os.environ", {"KITE_API_KEY": "fixture", "KITE_ACCESS_TOKEN": "fixture"})
    def test_yahoo_fallback_when_kite_returns_error(self):
        base_ts = 1766115900  # 09:15 IST
        yahoo_resp = {
            "chart": {
                "result": [
                    {
                        "timestamp": [base_ts + i * 300 for i in range(25)],
                        "indicators": {
                            "quote": [
                                {
                                    "open": [25500.0 + i for i in range(25)],
                                    "high": [25510.0 + i for i in range(25)],
                                    "low": [25490.0 + i for i in range(25)],
                                    "close": [25505.0 + i for i in range(25)],
                                    "volume": [1000] * 25,
                                }
                            ]
                        },
                    }
                ]
            }
        }

        def fake_http(url, headers=None):
            if "api.kite.trade" in url:
                raise RuntimeError("403 PermissionException")
            return yahoo_resp

        snap = fetch_live_candles("NIFTY", "5m", use_cache=False, http_fn=fake_http)
        self.assertEqual(snap["symbol"], "NIFTY")
        self.assertEqual(len(snap["candles"]), 25)
        self.assertIn("Yahoo Finance", snap["source"])
        self.assertIn("Kite", snap["notice"])


if __name__ == "__main__":
    unittest.main()
