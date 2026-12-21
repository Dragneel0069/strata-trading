"""Disposable loopback server for paging and chain export tests. No broker is contacted."""

from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory

import uvicorn

import app
from core.recorder import Recorder


def seed(path):
    rec = Recorder(path)
    key = rec.create("kite", "NIFTY FIXTURE")
    start = int(datetime.fromisoformat("2026-12-18T09:20:00+05:30").timestamp() * 1000)
    rec.append(
        key,
        [
            dict(
                t=start + i * 200,
                kind="book",
                price=25630,
                oi=12000,
                bids=[[25629, 100 + i]],
                asks=[[25631, 300]],
            )
            for i in range(2600)
        ],
    )
    frames = [
        dict(time=t, open=25629, close=25630, high=25640, low=25610)
        for t in ("09:20", "09:25", "09:30")
    ]
    for i, t in enumerate(("09:24:45", "09:29:50", "09:30:05")):
        live = dict(
            observed="2026-12-18T" + t + "+05:30",
            spot=25630,
            chain=[
                dict(
                    strike=25650,
                    call=dict(bid=145, ask=146, oi=1000 + i),
                    put=dict(bid=148, ask=149, oi=2000 + i),
                )
            ],
        )
        rec.snapshot(
            key,
            dict(day="2026-12-18", expiry="2026-12-22", lot=65, frames=frames[: i + 1], live=live),
        )
    rec.message = "Synthetic replay fixture"
    return rec


if __name__ == "__main__":
    with TemporaryDirectory() as d:
        app.recorder = seed(Path(d) / "test.sqlite3")
        uvicorn.run(app.app, host="127.0.0.1", port=3844)
