"""Verify Kraken public REST and streaming market data. No fixtures or credentials."""

import argparse
import json
import time
from urllib.request import urlopen

from websockets.sync.client import connect

from core import kraken_feed
from core.kraken_spot import REST_HOST, WS_HOST, WS_URL, rest_bars, ws_bar
from core.kraken_transport import public_error


def stream_probe():
    start = time.monotonic()
    subscribed = False
    with connect(WS_URL, open_timeout=8, close_timeout=1) as socket:
        socket.send(json.dumps({
            "method": "subscribe",
            "params": {"channel": "ohlc", "symbol": ["BTC/USD"], "interval": 1, "snapshot": True},
        }))
        while (remaining := 30 - (time.monotonic() - start)) > 0:
            message = json.loads(socket.recv(timeout=remaining))
            if message.get("method") == "subscribe":
                if not message.get("success"):
                    raise ValueError("Kraken rejected the OHLC subscription")
                subscribed = message["result"]["symbol"] == "BTC/USD"
            if subscribed and message.get("channel") == "ohlc" and message.get("type") == "update":
                for row in message["data"]:
                    if row["symbol"] == "BTC/USD":
                        candle = ws_bar(row, 1)
                        if candle["timestamp"] == int(time.time()) // 60 * 60:
                            return f"current BTC/USD OHLC update at {row['interval_begin']}"
    raise TimeoutError("No current market update after subscription")


def app_probe(base):
    deadline = time.monotonic() + 80
    while time.monotonic() < deadline:
        url = base.rstrip("/") + "/api/live/candles?symbol=KRAKEN_BTCUSD&interval=1m"
        with urlopen(url, timeout=5) as response:
            payload = json.load(response)
        if payload["data_status"] == "LIVE" and 0 < payload["closed_bars"] < len(payload["candles"]):
            return f"{payload['closed_bars']} REST-confirmed candles and a live forming candle"
        time.sleep(1)
    raise ValueError(payload["notice"] or payload["data_status"])


def funding_probe():
    rates = kraken_feed.funding()
    if not rates:
        raise ValueError("Kraken returned no funding records")
    return f"{len(rates)} funding records"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app", help="Optional running Strata server, such as http://127.0.0.1:3000")
    args = parser.parse_args()
    failures = 0
    for name, host, check in (
        ("Spot REST", REST_HOST, lambda: f"{len(rest_bars('BTC/USD', 1))} validated OHLC rows"),
        ("Spot WebSocket v2", WS_HOST, stream_probe),
        ("Derivatives REST", kraken_feed.HOST, funding_probe),
    ):
        try:
            print(f"PASS {name} — {check()}", flush=True)
        except Exception as error:
            print(f"FAIL {name} — {public_error(error, host)}", flush=True)
            failures += 1
    if args.app:
        try:
            print(f"PASS Strata live endpoint — {app_probe(args.app)}", flush=True)
        except (OSError, ValueError, KeyError) as error:
            print(f"FAIL Strata live endpoint — {error}", flush=True)
            failures += 1
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
