"""NIFTY 50 + matched option pair feeds. Never infer historical option prices from spot."""

import csv
import gzip
import io
import json
from dataclasses import replace
from datetime import date, datetime, timedelta
from functools import lru_cache
from math import exp, sin
from pathlib import Path
from time import sleep, time
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .engine import MAX_ROWS, Settings
from .feeds import INTERVALS, IST, kite_get
from .nifty import Frame, Premium

CACHE = Path(__file__).resolve().parents[1] / "history_cache"
DEMO_DAY = "2026-12-18"
DEMO_EXPIRY = "2026-12-22"


@lru_cache
def charts():
    path = CACHE / "nifty.json"
    return json.loads(path.read_text()) if path.is_file() else []


def catalogue(rows):
    pairs = {}
    for r in rows:
        key = (r["expiry"], r["strike"], r["lot_size"], r["tick_size"])
        pairs.setdefault(key, {})[r["right"]] = r
    return [
        dict(
            expiry=d,
            strike=k,
            lot_size=lot,
            tick_size=tick,
            ce=legs["CE"]["symbol"],
            pe=legs["PE"]["symbol"],
        )
        for (d, k, lot, tick), legs in sorted(pairs.items())
        if "CE" in legs and "PE" in legs
    ]


def options_init():
    available = catalogue(charts())
    session = charts()[0]["session"] if charts() else DEMO_DAY
    sample = [
        dict(expiry=DEMO_EXPIRY, strike=k, lot_size=65, tick_size=0.05)
        for k in range(25500, 25901, 50)
    ]
    primary = (available or sample)[0]
    cfg = Settings(
        market="NIFTY",
        symbol="NIFTY",
        source="nse_chart" if available else "sample",
        interval="5m",
        start=session,
        end=session,
        expiry=primary["expiry"],
        selection="atm",
        lot_size=primary["lot_size"],
        tick_size=primary["tick_size"],
        fast=5,
        slow=13,
        slip=5,
        allocation=100,
    )
    return dict(
        defaults=cfg.model_dump(mode="json"),
        nse_chart=available,
        sample=sample,
        session=session,
        demo=DEMO_DAY,
        today=datetime.now(IST).date().isoformat(),
    )


def contract(cfg, available):
    choices = [
        v
        for v in available
        if v["expiry"] == str(cfg.expiry) and (cfg.selection == "atm" or cfg.strike == v["strike"])
    ]
    if not choices:
        raise ValueError("No matching call and put pair. Check the expiry and strike.")
    if any((r["lot_size"], r["tick_size"]) != (cfg.lot_size, cfg.tick_size) for r in choices):
        raise ValueError(
            "Lot size or tick size differs from the contract data. Reload the contract."
        )
    return choices[0]


@lru_cache(maxsize=2)
def kite_contracts(trading_date, *, with_future=False):
    """Resolve both legs from the NFO instrument dump. Never reuse an expired token."""
    try:
        with urlopen(Request("https://api.kite.trade/instruments/NFO"), timeout=12) as resp:
            raw = resp.read()
        if raw.startswith(b"\x1f\x8b"):
            raw = gzip.decompress(raw)
        rows = []
        futures = []
        for r in csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))):
            if (
                with_future and r["name"] == "NIFTY"
                and r["segment"] == "NFO-FUT" and r["exchange"] == "NFO"
            ):
                if date.fromisoformat(r["expiry"]) >= trading_date:
                    futures.append((r["expiry"], r["tradingsymbol"]))
                continue
            if r["name"] != "NIFTY" or r["segment"] != "NFO-OPT" or r["exchange"] != "NFO":
                continue
            if (
                r["instrument_type"] not in ("CE", "PE")
                or date.fromisoformat(r["expiry"]) < trading_date
            ):
                continue
            rows.append(
                dict(
                    expiry=r["expiry"],
                    strike=int(float(r["strike"])),
                    lot_size=int(r["lot_size"]),
                    tick_size=float(r["tick_size"]),
                    right=r["instrument_type"],
                    symbol=r["tradingsymbol"],
                )
            )
        result = catalogue(rows)
        if not result:
            raise ValueError()
        if with_future:
            return result, min(futures)[1] if futures else None
        return result
    except Exception:
        raise ValueError(
            "Kite's current NFO contract list is unavailable. Retry or import a paired CSV."
        ) from None


def kite_pair(cfg):
    return contract(cfg, kite_contracts(datetime.now(IST).date()))


def _quotes(pair):
    names = ["NSE:NIFTY 50", "NFO:" + pair["ce"], "NFO:" + pair["pe"]]
    data = kite_get("quote?" + urlencode({"i": names}, doseq=True))
    if any(k not in data for k in names):
        raise ValueError("Kite did not return the index and both NFO contracts.")
    return [data[k] for k in names]


def kite_history(cfg):
    if cfg.interval not in ("1m", "5m", "15m") or (cfg.end - cfg.start).days > 59:
        raise ValueError("Use 1, 5 or 15 minute candles over at most 60 days.")
    period = {"1m": "minute", "5m": "5minute", "15m": "15minute"}[cfg.interval]
    streams = []
    for i, q in enumerate(_quotes(kite_pair(cfg))):
        if i:
            sleep(0.38)
        token = int(q["instrument_token"])
        params = urlencode({"from": f"{cfg.start} 09:15:00", "to": f"{cfg.end} 15:30:00"})
        series = kite_get(f"instruments/historical/{token}/{period}?{params}")["candles"]
        seen = {}
        for r in series:
            dt = datetime.fromisoformat(r[0]).astimezone(IST)
            if dt.timestamp() + INTERVALS[cfg.interval] > time():
                continue
            if not "09:15" <= dt.strftime("%H:%M") < "15:30":
                continue
            key = dt.replace(tzinfo=None).isoformat()
            seen[key] = (r[4], r[2], r[3], r[1]) if not i else Premium(r[1], r[4])
        streams.append(seen)
    idx, ce, pe = streams
    if any(t[:10] < cfg.start.isoformat() or t[:10] > cfg.end.isoformat() for t in idx):
        raise ValueError("Kite returned data outside the requested period.")
    if not idx or not ce or not pe:
        raise ValueError(
            "No index or option candles. Check the contract listing dates and Kite data access."
        )
    if idx.keys() != ce.keys() or idx.keys() != pe.keys():
        raise ValueError(
            "NIFTY and both option series need identical bar times. Narrow the date range or import aligned quotes."
        )
    return [
        Frame(
            t,
            idx[t][0],
            {(cfg.strike, "CE"): ce[t], (cfg.strike, "PE"): pe[t]},
            cfg.expiry,
            cfg.lot_size,
            high=idx[t][1],
            low=idx[t][2],
            opening=idx[t][3],
        )
        for t in sorted(idx)
    ]


def from_charts(cfg):
    available = options_init()
    contract(cfg, available["nse_chart"])
    records = {}
    ranges = {}
    path = CACHE / "index_ranges.json.gz"
    if path.is_file():
        with gzip.open(path, "rt") as f:
            ranges = json.load(f)
    for r in charts():
        if r["expiry"] != str(cfg.expiry) or (
            cfg.selection == "fixed" and r["strike"] != cfg.strike
        ):
            continue
        with gzip.open(CACHE / (r["symbol"] + ".json.gz"), "rt") as f:
            for t, o, _, _, p, index in json.load(f):
                if t not in records:
                    close, high, low = ranges.get(t, (index, None, None))
                    records[t] = Frame(t, close, {}, cfg.expiry, cfg.lot_size, high=high, low=low)
                frame = records[t]
                if frame.close != index:
                    raise ValueError("Mismatched index observations.")
                frame.legs[r["strike"], r["right"]] = Premium(o, p)
    return group_minutes([records[t] for t in sorted(records)], cfg.interval)


def sample(cfg):
    """Stylized offline exercise for the downloaded backtester, visibly labeled synthetic."""
    strikes = options_init()["sample"]
    contract(cfg, strikes)
    rows = []
    start = datetime.fromisoformat(DEMO_DAY + "T09:15:00")
    for i in range(375):
        t = (start + timedelta(minutes=i)).isoformat()
        spot = round(25660 + 90 * sin(i / 39) + 18 * sin(i / 7) + i * 0.23, 2)
        legs = {}
        for r in strikes:
            k = r["strike"]
            if cfg.selection == "fixed" and k != cfg.strike:
                continue
            for side, sign in (("CE", 1), ("PE", -1)):
                mark = (
                    round(
                        (
                            max(0, sign * (spot - k))
                            + 125 * exp(-abs(spot - k) / 240) * (1 - i / 1200)
                        )
                        * 20
                    )
                    / 20
                )
                legs[k, side] = Premium(rows[-1].legs[k, side].close if rows else mark, mark)
        rows.append(Frame(t, spot, legs, cfg.expiry, cfg.lot_size, opening=spot))
    return group_minutes(rows, cfg.interval)


def group_minutes(rows, interval):
    if interval not in ("1m", "5m", "15m"):
        raise ValueError("Choose 1, 5 or 15 minutes.")
    width = INTERVALS[interval] // 60
    grouped = []
    for i in range(0, len(rows), width):
        batch = rows[i : i + width]
        if len(batch) != width:
            continue
        start, end = batch[0], batch[-1]
        if datetime.fromisoformat(end.t) - datetime.fromisoformat(start.t) != timedelta(
            minutes=width - 1
        ):
            raise ValueError("Incomplete option interval.")
        grouped.append(
            Frame(
                start.t,
                end.close,
                {k: Premium(p.opening, end.legs[k].close) for k, p in start.legs.items()},
                start.expiry,
                start.lot_size,
                opening=start.opening,
                high=max(b.high or b.close for b in batch),
                low=min(b.low or b.close for b in batch),
            )
        )
    return grouped


def parse_csv(text):
    if len(text) > 8_000_000:
        raise ValueError("CSV exceeds 8 MB.")
    raw = csv.DictReader(io.StringIO(text.lstrip("\ufeff").strip()))
    raw.fieldnames = [k.lower().strip() for k in raw.fieldnames or []]
    fields = set(raw.fieldnames)
    req = {"timestamp", "index_close", "expiry", "strike", "lot_size"}
    if ("index_high" in fields) != ("index_low" in fields):
        raise ValueError("Include both index_high and index_low, or omit both.")
    depth = {"ce_bid", "ce_ask", "pe_bid", "pe_ask"} <= fields
    if not req <= fields or (
        not depth and not {"ce_open", "ce_close", "pe_open", "pe_close"} <= fields
    ):
        raise ValueError(
            "NIFTY CSV needs timestamp, index_close, expiry, strike, lot_size and both CE and PE open/close or bid/ask. See CSV guide."
        )
    frames = []
    for i, r in enumerate(raw, 2):
        if i > MAX_ROWS + 1:
            raise ValueError("Limit to 50,000 strike rows.")
        try:
            dt = datetime.fromisoformat(r["timestamp"])
            if dt.tzinfo:
                dt = dt.astimezone(IST).replace(tzinfo=None)
            t = dt.isoformat()
            expiry = date.fromisoformat(r["expiry"])
            lot = int(r["lot_size"])
            close = float(r["index_close"])
            opening = float(r["index_open"]) if "index_open" in fields else None
            high = float(r["index_high"]) if "index_high" in fields else None
            low = float(r["index_low"]) if "index_low" in fields else None
            strike = int(r["strike"])
            if not 0 < strike <= 1000000:
                raise ValueError("Invalid strike.")
            if frames and (
                frames[-1].expiry != expiry or frames[-1].lot_size != lot or frames[-1].t > t
            ):
                raise ValueError("Use ordered timestamps and one expiry and lot size per file.")
            if not frames or frames[-1].t != t:
                frames.append(Frame(t, close, {}, expiry, lot, high=high, low=low, opening=opening))
            f = frames[-1]
            if (f.opening, f.close, f.high, f.low) != (opening, close, high, low) or (
                strike, "CE"
            ) in f.legs:
                raise ValueError("Duplicate strike or inconsistent index at this time.")
            for s in ("ce", "pe"):
                f.legs[strike, s.upper()] = (
                    Premium.quote(float(r[s + "_bid"]), float(r[s + "_ask"]))
                    if depth
                    else Premium(float(r[s + "_open"]), float(r[s + "_close"]))
                )
        except (TypeError, KeyError, ValueError, OverflowError) as exc:
            raise ValueError(f"Check NIFTY CSV row {i}. {str(exc)[:130]}") from None
    if not frames:
        raise ValueError("No NIFTY data found.")
    if any(row.legs.keys() != frames[0].legs.keys() for row in frames):
        raise ValueError("Provide both premiums for the same strikes at each timestamp.")
    return frames


def csv_info(rows):
    first = rows[0]
    return dict(
        nifty=True,
        ranges=first.high is not None,
        start=first.t[:10],
        end=rows[-1].t[:10],
        count=len(rows),
        quotes=next(iter(first.legs.values())).ask is not None,
        pairs=[
            dict(expiry=first.expiry.isoformat(), strike=k, lot_size=first.lot_size, tick_size=0.05)
            for k, side in sorted(first.legs)
            if side == "CE"
        ],
    )


def export(rows):
    quotes = next(iter(rows[0].legs.values())).ask is not None
    opens = all(r.opening is not None for r in rows)
    ranges = all(r.high is not None for r in rows)
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(
        ["timestamp", "index_close", "expiry", "strike", "lot_size"]
        + (["index_open"] if opens else [])
        + (["index_high", "index_low"] if ranges else [])
        + (
            ["ce_bid", "ce_ask", "pe_bid", "pe_ask"]
            if quotes
            else ["ce_open", "ce_close", "pe_open", "pe_close"]
        )
    )
    for f in rows:
        for k, side in sorted(f.legs):
            if side != "CE":
                continue
            a, b = f.legs[k, "CE"], f.legs[k, "PE"]
            writer.writerow(
                [f.t, f.close, f.expiry, k, f.lot_size]
                + ([f.opening] if opens else [])
                + ([f.high, f.low] if ranges else [])
                + (
                    [a.bid, a.ask, b.bid, b.ask]
                    if quotes
                    else [a.opening, a.close, b.opening, b.close]
                )
            )
    return output.getvalue()


def history(cfg, csv_rows):
    if cfg.source == "csv":
        if not csv_rows or not isinstance(csv_rows[0], Frame):
            raise ValueError("Import the NIFTY 50 index and both option premiums in one CSV.")
        info = csv_info(csv_rows)
        contract(cfg, info["pairs"])
        rows, name = csv_rows, "NIFTY CSV"
    elif cfg.source == "nse_chart":
        rows, name = from_charts(cfg), "NSE chart + Yahoo Finance"
    elif cfg.source == "sample":
        rows, name = sample(cfg), "Synthetic options"
    else:
        rows, name = kite_history(cfg), "Zerodha NFO"
    rows = [
        replace(r, session_end=False) for r in rows if str(cfg.start) <= r.t[:10] <= str(cfg.end)
    ]
    if not rows:
        raise ValueError("No matching NIFTY sessions for these dates.")
    if cfg.source == "csv" and cfg.interval != "tick":
        width = INTERVALS[cfg.interval]
        for prev, cur in zip(rows, rows[1:]):
            if (
                prev.t[:10] == cur.t[:10]
                and (datetime.fromisoformat(cur.t) - datetime.fromisoformat(prev.t)).total_seconds()
                != width
            ):
                raise ValueError(
                    "CSV spacing does not match the selected timeframe. Check for gaps or use Snapshot for irregular quotes."
                )
    for i, r in enumerate(rows):
        r.session_end = i == len(rows) - 1 or rows[i + 1].t[:10] != r.t[:10]
    if cfg.selection == "atm" and len({k for k, side in rows[0].legs}) < 2:
        raise ValueError("ATM selection requires a chain. Use a fixed strike for one pair.")

    return rows, name
