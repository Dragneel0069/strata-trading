"""Unit tests for live public intraday feeds and quick backtesting."""

import unittest

from core.live_feed import catalog, compute_ema, fetch_live_candles, quick_backtest


class LiveFeedTests(unittest.TestCase):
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
        self.assertEqual(ema[2], 11.0)
        self.assertGreater(ema[-1], ema[2])

    def test_binance_live_candles_and_quick_backtest(self):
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

    def test_yahoo_fallback_when_kite_returns_error(self):
        base_ts = 1766190000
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


if __name__ == "__main__":
    unittest.main()
