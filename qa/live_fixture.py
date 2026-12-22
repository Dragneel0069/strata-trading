"""Serve deterministic Live Charts using synthetic provider responses on loopback."""
from math import sin
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import uvicorn

import app
from core import live_feed


def quotes(url, headers=None):
    if "api.kite.trade" in url:
        raise ValueError("Kite is offline in this fixture.")
    interval = parse_qs(urlsplit(url).query)["interval"][0]
    step = live_feed._INTERVAL_SEC[interval]
    if any(symbol in url for symbol in ("NSEI", "NSEBANK", ".NS")):
        per_day = max(1, (375 * 60 + step - 1) // step)
        times = [1766115900 + i // per_day * 86400 + i % per_day * step for i in range(60)]
    else:
        times = [1766102400 + i * step for i in range(60)]
    values = [100 + 10 * sin(i / 4) for i in range(60)]
    rows = [[ts * 1000, v, v + 1, v - 1, v, 100] for ts, v in zip(times, values)]
    if "binance" in url:
        return rows
    quote = dict(zip(("open", "high", "low", "close", "volume"), zip(*[r[1:] for r in rows])))
    return {"chart": {"result": [{"timestamp": times, "indicators": {"quote": [quote]}}]}}


if __name__ == "__main__":
    with patch.object(live_feed, "_http_get_json", quotes):
        uvicorn.run(app.app, host="127.0.0.1", port=3845)
