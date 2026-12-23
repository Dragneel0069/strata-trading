"""Five-minute Kraken gold replay with explicit price references and hourly funding."""

import gzip
import json
import threading
import time
from datetime import UTC, date, datetime, timedelta
from functools import lru_cache
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from . import kraken_feed as feed
from .engine import Bar, Settings, Signals
from .kraken_spot import backoff
from .kraken_transport import KrakenUnavailable
from .patterns import pattern_votes
from .quant import ENTRY_TIMES, LabConfig, Pattern, consensus
from .strategies import PRICE_STRATEGIES, PriceStrategy

GRID = ("09:15", *ENTRY_TIMES, "15:15")
CAPITAL = 10000
CACHE = feed.ARCHIVE.with_name("kraken-cache.json.gz")
_lock = threading.Lock()
_refreshed = None
_refresh_error = None
_refresh_failures = 0


class RefreshUnavailable(ValueError):
    pass


class Replay(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    start: date
    end: date
    rules: list[PriceStrategy | Pattern | Literal["delta"]] = Field(
        default_factory=lambda: ["channel", "regression", "nr7"], min_length=1, max_length=3
    )
    required: int = Field(default=2, ge=1, le=3)
    weekends: bool = False
    model: Literal["mark", "print"] = "mark"
    size: float = Field(default=1, ge=0.001, le=2, multiple_of=0.001)
    fee: float = Field(default=5, ge=0, le=100)
    slip: float = Field(default=1, ge=0, le=100)

    @model_validator(mode="after")
    def validate_replay(self):
        if len(set(self.rules)) != len(self.rules) or self.required > len(self.rules):
            raise ValueError("Choose distinct rules and a reachable vote count.")
        if (
            self.end < self.start
            or self.start < feed.FIRST
            or self.end - self.start > timedelta(days=365)
        ):
            raise ValueError(
                "Choose an ordered range of up to a year, starting 6 August 2026 or later."
            )
        return self


@lru_cache(maxsize=1)
def archive():
    initial = feed.bundle()
    if CACHE.exists():
        try:
            with gzip.open(CACHE, "rt") as f:
                new = json.load(f)
            if new["updated"] > initial["updated"]:
                initial["days"].update(new["days"])
                initial["updated"] = new["updated"]
        except (OSError, ValueError, KeyError, EOFError, TypeError):
            pass
    return initial


def info():
    saved = archive()
    end = date.fromisoformat(max(saved["days"]))
    start = max(end - timedelta(days=365), feed.FIRST)
    return {
        "data_status": "REPLAY",
        "first": min(saved["days"]),
        "last": str(end),
        "updated": saved["updated"],
        "defaults": Replay(start=start, end=end).model_dump(mode="json"),
        "params": LabConfig().model_dump(mode="json"),
        "latest": str(feed.latest(datetime.now(UTC))),
    }


def refresh():
    """Synchronize recent closed sessions only. Leave the verified archive intact on failure."""
    global _refreshed, _refresh_error, _refresh_failures
    with _lock:
        if _refresh_error and time.monotonic() < _refresh_error[0]:
            raise RefreshUnavailable(_refresh_error[1])
        if _refreshed is not None and time.monotonic() - _refreshed < 60:
            return dict(
                info(), notice="Checked within the last minute. Showing the latest validated data."
            )
        db = archive()
        now = datetime.now(UTC)
        last = feed.latest(now)
        previous = date.fromisoformat(max(db["days"]))
        start = max(
            feed.FIRST, max(last - timedelta(days=6), min(previous + timedelta(days=1), last))
        )
        try:
            rates = feed.funding()
            added = {}
            failed = []
            for offset in range((last - start).days + 1):
                day = start + timedelta(days=offset)
                try:
                    added[str(day)] = feed.download(day, rates)
                except KrakenUnavailable as error:
                    if error.status in (400, 404):
                        failed.append(str(day))
                    else:
                        # A transport denial or throttle applies to all requested days.
                        raise
                except (OSError, KeyError, ValueError, TypeError, IndexError):
                    failed.append(str(day))
            if not added:
                raise ValueError("No verified data.")
            updated = now.isoformat()
            merged = {**db["days"], **added}
            # Keep optional refreshes separate from the release snapshot.
            with gzip.open(CACHE.with_suffix(".tmp"), "wt") as f:
                json.dump(
                    dict(updated=updated, days=merged), f, separators=(",", ":"), allow_nan=False
                )
            CACHE.with_suffix(".tmp").replace(CACHE)
            db.update(days=merged, updated=updated)
            _refreshed = time.monotonic()
            _refresh_error = None
            _refresh_failures = 0
        except (OSError, KeyError, ValueError, TypeError, IndexError) as error:
            _refresh_failures += 1
            retry = backoff(_refresh_failures, minimum=10)
            message = "Kraken data could not be verified. The previous snapshot is still available."
            if isinstance(error, KrakenUnavailable):
                retry = max(retry, error.retry)
                message += " " + str(error)
            _refresh_error = (time.monotonic() + retry, message)
            raise RefreshUnavailable(message) from None
        msg = f"Checked {len(added)} complete session(s) with Kraken."
        if failed:
            msg += " Could not verify " + ", ".join(failed) + "."
        return dict(info(), notice=msg)


def signals(day, rows, keys):
    cfg = LabConfig()
    series = [
        Bar(
            day + "T" + hm + ":00+05:30",
            r["o"],
            r["h"],
            r["l"],
            r["c"],
            r["buy"] + r["sell"],
            r["buy"],
        )
        for hm, r in zip(GRID, rows, strict=True)
    ]
    streams = {k: Signals(cfg.signal_config(k)) for k in keys if k in PRICE_STRATEGIES}
    if "delta" in keys:
        streams["delta"] = Signals(
            Settings(
                strategy="delta",
                interval="5m",
                source="csv",
                market="Crypto",
                symbol=feed.SYMBOL,
                window=5,
                threshold=5,
            )
        )
    patterns = pattern_votes(series, cfg) if len(streams) < len(keys) else None
    view = []
    for i, b in enumerate(series):
        extra = next(patterns) if patterns else {}
        vals = []
        for k in keys:
            if k not in streams:
                vals.append(int(extra.get(k, 0)))
            else:
                score = streams[k].update(b)
                vals.append(0 if k == "ema" and streams[k].value == 0 else int(score))
        view.append(vals)
    return view


def funding_cost(rows, entry, delay_in, delay_out, sign, size):
    """Kraken's absolute hourly rate accrues while held, positive rates paid by longs."""
    cost = 0
    for i in range(entry, 73):
        length = (feed.STEP if i < 72 else delay_out) - (delay_in if i == entry else 0)
        cost += rows[i]["rate"] * length / feed.HOUR
    return sign * size * cost


def execute(rows, signal, direction, cfg):
    if signal is None:
        return dict(status="No signal")
    idx = signal + 1
    a, b = rows[idx], rows[-1]
    tape = cfg.model == "print"
    row = dict(signal=signal, entry=idx, sign=direction, thin=not (a["count"] and b["count"]))
    if tape and not a["count"]:
        return dict(row, status="Missing entry")
    enter = a["first"] if tape else a["o"]
    delay = a["delay"] if tape else 0
    entry = enter * (1 + direction * cfg.slip / 10000)
    row.update(price_in=entry, delay_in=delay)
    if tape and not b["count"]:
        return dict(row, status="Missing exit")
    leave = b["first"] if tape else b["o"]
    outdelay = b["delay"] if tape else 0
    exit_px = leave * (1 - direction * cfg.slip / 10000)
    fees = (entry + exit_px) * cfg.fee / 10000 * cfg.size
    funding = funding_cost(rows, idx, delay, outdelay, direction, cfg.size)
    gross = cfg.size * direction * (leave - enter)
    adjusted = cfg.size * direction * (exit_px - entry)
    return dict(
        row,
        status="Closed",
        price_out=exit_px,
        delay_out=outdelay,
        fees=fees,
        funding=funding,
        gross=gross,
        slippage=gross - adjusted,
        pnl=round(adjusted - fees - funding, 6),
    )


def day_result(day, bars, cfg):
    votes = signals(day, bars, cfg.rules)
    first = None
    sign = 0
    for i, v in enumerate(votes[:-2]):
        sign = consensus(v, cfg.required)
        if sign:
            first = i
            break
    return dict(day=day, bars=bars, votes=votes, trade=execute(bars, first, sign, cfg))


def run(cfg):
    data = archive()["days"]
    if cfg.end > date.fromisoformat(max(data)):
        raise ValueError("Refresh Kraken data or end the test by " + max(data) + ".")
    days = []
    gaps = []
    for offset in range((cfg.end - cfg.start).days + 1):
        day = cfg.start + timedelta(days=offset)
        if not cfg.weekends and day.weekday() >= 5:
            continue
        if str(day) not in data:
            gaps.append(str(day))
            continue
        days.append(day_result(str(day), data[str(day)], cfg))
    if not days:
        raise ValueError(
            "No complete sessions in this range. Try including weekends or expanding the dates."
        )
    balance = peak = CAPITAL
    worst = 0.0
    fills = wins = missed = 0
    for record in days:
        row = record["trade"]
        if row["status"] == "Closed":
            fills += 1
            wins += int(row["pnl"] > 0)
            balance += row["pnl"]
            peak = max(balance, peak)
            worst = max(worst, (peak - balance) / peak * 100)
        elif row["status"] != "No signal":
            missed += 1
        row["balance"] = round(balance, 6)
    return dict(
        days=days,
        config=cfg.model_dump(mode="json"),
        times=GRID,
        capital=CAPITAL,
        gaps=gaps,
        stats=dict(
            trades=fills, missed=missed, wins=wins, net=round(balance - CAPITAL, 6), dd=worst
        ),
    )
