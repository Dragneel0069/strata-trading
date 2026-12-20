"""Five-minute, first-signal research on the archived NIFTY and spot FX sessions."""

import csv
import gzip
from datetime import date, datetime, timedelta
from functools import lru_cache
from math import floor, isfinite
from pathlib import Path
from typing import Literal

from pydantic import ConfigDict, Field, model_validator

from .engine import Bar, Settings, Signals
from .nifty import fill_price
from .patterns import pattern_votes
from .strategies import PRICE_STRATEGIES, PriceStrategy, QuantParameters

ROOT = Path(__file__).resolve().parent.parent
START, END = date(2025, 12, 19), date(2026, 12, 18)
Market = Literal[
    "NIFTY",
    "XAUUSD",
    "EURUSD",
    "GBPUSD",
    "AUDUSD",
    "NZDUSD",
    "USDJPY",
    "USDCHF",
    "USDCAD",
    "USDINR",
]
Pattern = Literal["nr7", "squeeze", "adx", "sweep", "follow", "bos", "fvg", "block"]
ENTRY_TIMES = tuple(f"{i // 60:02d}:{i % 60:02d}" for i in range(560, 915, 5))


class LabConfig(QuantParameters):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    market: Market = "NIFTY"
    rules: list[PriceStrategy | Pattern] = Field(
        default_factory=lambda: ["rsi", "bollinger"], min_length=1, max_length=3
    )
    required: int = Field(2, ge=1, le=3)
    start: date = Field(START, ge=START, le=END)
    end: date = Field(END, ge=START, le=END)
    first_entry: str = "09:20"
    last_entry: str = "15:10"
    expiry: Literal["nearest", "mixed"] = "nearest"
    slip: float | None = Field(None, ge=0, le=100)
    stop_pct: float | None = Field(None, gt=0, lt=100)
    target_pct: float | None = Field(None, gt=0, lt=100)
    coverage: Literal["available", "common"] = "available"
    halt: float = Field(0, ge=0, le=100)
    fast: int = Field(5, ge=2, le=499)
    slow: int = Field(13, ge=3, le=500)
    period: int = Field(14, ge=2, le=500)
    lower: float = Field(30, ge=1, le=99)
    upper: float = Field(65, ge=1, le=99)
    nr_length: int = Field(7, ge=2, le=50)
    adx_floor: float = Field(25, ge=1, le=99)
    squeeze_bars: int = Field(3, ge=1, le=40)

    def signal_config(self, key):
        params = {k: getattr(self, k) for k in QuantParameters.model_fields}
        # Use the same 09:15 opening window for both index and FX signals.
        return Settings(
            **params,
            strategy=key,
            market="NIFTY",
            symbol="NIFTY",
            expiry=self.end,
            source="csv",
            interval="5m",
            start=self.start,
            end=self.end,
            fast=self.fast,
            slow=self.slow,
            period=self.period,
            lower=self.lower,
            upper=self.upper,
        )

    @model_validator(mode="after")
    def check(self):
        if len(set(self.rules)) != len(self.rules):
            raise ValueError("Choose different signals so each one has a single vote.")
        if self.required > len(self.rules):
            raise ValueError("Reduce the vote requirement or add another signal.")
        if self.start > self.end:
            raise ValueError("Start date must be on or before end date.")
        if (
            self.first_entry not in ENTRY_TIMES
            or self.last_entry not in ENTRY_TIMES
            or self.first_entry > self.last_entry
        ):
            raise ValueError("Select ordered five-minute entry times between 09:20 and 15:10 IST.")
        pattern_lookbacks = {
            "nr7": self.nr_length + 1,
            "adx": 27,
            "squeeze": 20 + self.squeeze_bars,
            "sweep": 3,
            "follow": 3,
            "fvg": 4,
            "bos": 10,
            "block": 7,
        }
        for key in self.rules:
            needed = (
                self.signal_config(key).warmup
                if key in PRICE_STRATEGIES
                else pattern_lookbacks[key]
            )
            if needed > ENTRY_TIMES.index(self.last_entry) + 1:
                raise ValueError(
                    f"Too few bars for {key}. Shorten the lookback or set the last entry to {ENTRY_TIMES[needed - 1]} IST or later."
                    if needed <= len(ENTRY_TIMES)
                    else f"Too few bars in one session for {key}. Shorten its lookback."
                )
        return self


def options():
    return dict(defaults=LabConfig().model_dump(mode="json"), times=ENTRY_TIMES)


@lru_cache(maxsize=1)
def history():
    sessions = {}
    with (ROOT / "web/intraday/signal_bars.csv").open(encoding="utf-8-sig", newline="") as fh:
        rows = csv.reader(fh)
        next(rows)
        for market, day, hm, o, h, l, c, source in rows:
            bars, _ = sessions.setdefault(market, {}).setdefault(day, ([], source))
            bars.append(Bar(day + "T" + hm + ":00+05:30", float(o), float(h), float(l), float(c)))
    times = ("09:15", *ENTRY_TIMES, "15:15")
    for market in sessions.values():
        for bars, _ in market.values():
            if tuple(b.t[11:16] for b in bars) != times:
                raise ValueError("Incomplete or out-of-order session in the five-minute archive.")
    return sessions


@lru_cache(maxsize=1)
def premiums():
    prices = {}
    with gzip.open(ROOT / "data/entries.csv.gz", "rt", newline="") as f:
        for r in csv.DictReader(f):
            key = (r["day"], r["hm"], r["side"], r["fallback"] == "True")
            if key in prices:
                raise ValueError("Duplicate contract in the options archive.")
            if (
                r["hm"] not in ENTRY_TIMES
                or r["side"] not in ("CE", "PE")
                or r["fallback"] not in ("True", "False")
                or date.fromisoformat(r["expiry"]) < date.fromisoformat(r["day"])
                or int(r["lot"]) <= 0
                or int(r["strike"]) <= 0
                or not r["token"].strip()
                or any(
                    not (isfinite(float(r[f])) and float(r[f]) > 0)
                    for f in ("in_open", "out_open")
                    if r[f]
                )
            ):
                raise ValueError(f"Invalid option premium or contract at {key}")
            prices[key] = r
    return prices


def consensus(votes, required):
    up, down = votes.count(1), votes.count(-1)
    if up == down or max(up, down) < required:
        return 0
    return 1 if up > down else -1


def decisions(bars, cfg, settings, *, closed_only=False):
    """Record only the first eligible signal. Never consult premiums in this step."""
    streams = {k: Signals(v) for k, v in settings.items()}
    patterns = pattern_votes(bars, cfg) if len(streams) < len(cfg.rules) else None
    hits = {}
    count = len(cfg.rules) + int(len(cfg.rules) > 1)
    for i, b in enumerate(bars if closed_only else bars[:-2]):
        entry = (
            (datetime.fromisoformat(b.t) + timedelta(minutes=5)).strftime("%H:%M")
            if closed_only
            else bars[i + 1].t[11:16]
        )
        if entry > cfg.last_entry:
            break
        extra = next(patterns) if patterns else {}
        values = []
        for k in cfg.rules:
            if k in streams:
                vote = streams[k].update(b)
                if k == "ema" and streams[k].value == 0:
                    vote = 0
            else:
                vote = extra.get(k, 0)
            values.append(int(vote))
        if entry < cfg.first_entry:
            continue
        votes = dict(zip(cfg.rules, values))
        if len(cfg.rules) > 1:
            votes["combined"] = consensus(values, cfg.required)
        for k, v in votes.items():
            if v and k not in hits:
                hits[k] = (i, v, values)
        if len(hits) == count:
            break
    return hits


def option_cost(value, buy, day):
    stt = 0.001 if day < "2026-04-01" else 0.0015
    return round((20 + value * 0.0003563) * 1.18 + value * (0.00003 if buy else stt), 2)


def price(day, hit, bars, source, cfg):
    i, sign, values = hit
    ts = bars[i + 1].t[11:16]
    opt = cfg.market == "NIFTY"
    slip = cfg.slip if cfg.slip is not None else 5 if opt else 1
    row = dict(
        day=day,
        signal_bar=bars[i].t[11:16],
        signal_close=bars[i].close,
        entry=ts,
        exit="15:15",
        votes=values,
        source=source,
        status="filled",
        fallback=False,
    )
    if opt:
        side = "CE" if sign > 0 else "PE"
        q = premiums().get((day, ts, side, False))
        # Only an absent entry qualifies for fallback. Never replace a missing exit.
        if cfg.expiry == "mixed" and (not q or not q["in_open"]):
            other = premiums().get((day, ts, side, True))
            if other and other["in_open"]:
                q = other
                row["fallback"] = True
        row.update(side=side, source="")
        if not q:
            return dict(row, status="missing entry")
        row.update(
            expiry=q["expiry"], strike=int(q["strike"]), token=q["token"], source=q["in_source"]
        )
        if not row["fallback"] and row["strike"] != 50 * int((bars[i].close + 25) / 50):
            raise ValueError("Strike and signal price are misaligned.")
        if not q["in_open"]:
            return dict(row, status="missing entry")
        if not q["out_open"]:
            return dict(row, status="missing exit")
        if q["in_source"] == "ticks":
            row.update(entry_print=q["in_print"], exit_print=q["out_print"])
        a, b, qty = float(q["in_open"]), float(q["out_open"]), int(q["lot"])
        entry = fill_price(a, True, slip, 0.05)
        if cfg.stop_pct or cfg.target_pct or cfg.coverage == "common":
            from .walkforward import option_path, resolve_sl_tp_long

            seq, problem = option_path(day, ts, side, q)
            if problem:
                return dict(row, status=problem)
            ref = fill_price(b, False, slip, 0.05)
            baseline_fees = round(
                option_cost(qty * entry, True, day) + option_cost(qty * ref, False, day), 2
            )
            row["baseline_pnl"] = round((ref - entry) * qty - baseline_fees, 2)
            row["exit"], b, row["reason"] = resolve_sl_tp_long(
                seq, entry, cfg.stop_pct, cfg.target_pct
            )
            if row["reason"] != "time":
                row.pop("exit_print", None)
        exit_price = fill_price(b, False, slip, 0.05)
        fees = round(
            option_cost(qty * entry, True, day) + option_cost(qty * exit_price, False, day), 2
        )
        pnl = round((exit_price - entry) * qty - fees, 2)
        gross = round((b - a) * qty, 2)
    else:
        row["side"] = "Long" if sign > 0 else "Short"
        a, b = bars[i + 1].open, bars[-1].open
        usd_base = cfg.market.startswith("USD")
        qty = 1 if cfg.market == "XAUUSD" else 9500 if usd_base else floor(9500 / a)
        entry = a * (1 + sign * slip / 10000)
        if cfg.stop_pct or cfg.target_pct:
            from .walkforward import resolve_sl_tp_directional

            row["baseline_pnl"] = round(
                sign * (b * (1 - sign * slip / 10000) - entry) * qty / (b if usd_base else 1), 2
            )
            seq = [(x.t[11:16], x.open, x.high, x.low) for x in bars[i + 1 :]]
            row["exit"], b, row["reason"] = resolve_sl_tp_directional(
                seq, sign, entry, (cfg.stop_pct or 0) * 100, (cfg.target_pct or 0) * 100
            )
        exit_price = b * (1 - sign * slip / 10000)
        fees = 0
        pnl = round(sign * (exit_price - entry) * qty / (b if usd_base else 1), 2)
        gross = round(sign * (b - a) * qty / (b if usd_base else 1), 2)
    row.setdefault("baseline_pnl", pnl)
    row.setdefault("reason", "time")
    return dict(
        row,
        raw_entry=a,
        raw_exit=b,
        buy=round(entry, 10),
        sell=round(exit_price, 10),
        qty=qty,
        fees=fees,
        cost=round(gross - pnl, 2),
        pnl=pnl,
    )


def simulate_path(key, days, hits, capital, cfg):
    equity = peak = capital
    worst = cost = 0
    curve = []
    ledger = []
    halt = None
    for d in days:
        if not halt and key in hits[d]:
            row = hits[d][key]
            if row["status"] == "filled":
                equity = round(equity + row["pnl"], 2)
                cost += row["cost"]
                peak = max(equity, peak)
                worst = max(worst, 100 * (1 - equity / peak))
                if cfg.halt and worst + 1e-10 >= cfg.halt:
                    halt = d
            ledger.append(dict(row, equity=equity))
        curve.append(equity)
    pnl = [r["pnl"] for r in ledger if r["status"] == "filled"]
    count = len(pnl)
    baseline = round(
        sum(r.get("baseline_pnl", r.get("pnl", 0)) for r in ledger if r["status"] == "filled"), 2
    )
    return dict(
        matched_net=baseline,
        risk_delta=round(sum(pnl) - baseline, 2),
        stopped=sum(r.get("reason") == "sl" for r in ledger if r["status"] == "filled"),
        targets=sum(r.get("reason") == "tp" for r in ledger if r["status"] == "filled"),
        key=key,
        net=round(equity - capital, 2),
        pct=round(100 * (equity / capital - 1), 3),
        dd=round(worst, 2),
        win=round(100 * sum(v > 0 for v in pnl) / count, 2) if count else None,
        trades=count,
        missed=len(ledger) - count,
        fallback=sum(t["fallback"] for t in ledger if t["status"] == "filled"),
        cost=round(cost, 2),
        halt=halt,
        curve=curve,
        ledger=ledger,
    )


def session_series(market):
    if market == "XAUUSD":
        from .walkforward import spot_gold_sessions

        return {day: (bars, "xau") for day, bars in spot_gold_sessions().items()}
    return history()[market]


def evaluate(cfg):
    series = session_series(cfg.market)
    days = sorted(d for d in series if cfg.start.isoformat() <= d <= cfg.end.isoformat())
    if not days:
        raise ValueError(
            f"No complete sessions in those dates. This archive covers {min(series)} to {max(series)}."
        )
    settings = {k: cfg.signal_config(k) for k in cfg.rules if k in PRICE_STRATEGIES}
    keys = (["combined"] if len(cfg.rules) > 1 else []) + cfg.rules
    hits = {}
    for d in days:
        bars, source = series[d]
        hits[d] = {
            k: price(d, hit, bars, source, cfg) for k, hit in decisions(bars, cfg, settings).items()
        }
    capital = 100000 if cfg.market == "NIFTY" else 10000
    missing = {
        d: {k: r["status"] for k, r in rows.items() if r["status"] != "filled"}
        for d, rows in hits.items()
    }
    missing = {d: reasons for d, reasons in missing.items() if reasons}
    validation = forward_report(cfg, keys, days, hits, missing, capital)
    if cfg.coverage == "common":
        for d in missing:
            for k, r in hits[d].items():
                if r["status"] == "filled":
                    hits[d][k] = {
                        **{
                            f: r[f]
                            for f in (
                                "day",
                                "side",
                                "source",
                                "signal_bar",
                                "signal_close",
                                "entry",
                                "votes",
                                "fallback",
                            )
                        },
                        "exit": "15:15",
                        "status": "excluded by common dates",
                    }
    return dict(
        excluded=missing,
        validation=validation,
        config=cfg.model_dump(mode="json"),
        capital=capital,
        days=days,
        results=[simulate_path(k, days, hits, capital, cfg) for k in keys],
    )


def forward_report(cfg, keys, days, hits, missing, capital):
    from .walkforward import chronological_folds, score_windows

    if cfg.halt:
        return {
            "unavailable": "Turn off the drawdown halt for independent training and test windows."
        }
    if len(days) < 4:
        return {"unavailable": "Select at least four sessions for walk-forward testing."}
    scores = [
        {
            d: rows[k]["pnl"]
            for d, rows in hits.items()
            if k in rows and rows[k]["status"] == "filled"
        }
        for k in keys
    ]
    try:
        return score_windows(
            cfg.market, keys, chronological_folds(days, 4), scores, missing, capital
        )
    except ValueError:
        return {"unavailable": "A window has no comparable dates. Widen the date range."}
