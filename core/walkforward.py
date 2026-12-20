"""Walk-forward evaluation with conservative intrabar SL/TP and session filters."""

import csv
import io
import zipfile
from datetime import date
from functools import lru_cache
from math import floor
from pathlib import Path

from .engine import Bar
from .nifty import fill_price
from .quant import (
    ENTRY_TIMES,
    LabConfig,
    decisions,
    history,
    option_cost,
    premiums,
)
from .strategies import PRICE_STRATEGIES

ROOT = Path(__file__).resolve().parent.parent


@lru_cache(maxsize=1)
def option_bars_index():
    """Load 5-minute NIFTY option OHLC bars keyed by (day, expiry, strike_int, side) -> {hm: bar}."""
    index = {}
    path = ROOT / "web" / "intraday" / "option_bars.csv"
    with path.open(encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            key = (row["day"], row["expiry"], int(float(row["strike"])), row["side"])
            index.setdefault(key, {})[row["hm"]] = (
                float(row["open"]),
                float(row["high"]),
                float(row["low"]),
                float(row["close"]),
            )
    return index


@lru_cache(maxsize=1)
def spot_gold_sessions():
    """Load archived spot XAU/USD 5-minute sessions from web/intraday/xau-study.zip."""
    import pandas as pd

    sessions = {}
    with zipfile.ZipFile(ROOT / "web" / "intraday" / "xau-study.zip") as zf:
        df = pd.read_parquet(io.BytesIO(zf.read("Gold/xau.parquet")))
    for ts, row in df.iterrows():
        iso = ts.isoformat()
        day = iso[:10]
        hm = iso[11:16]
        sessions.setdefault(day, []).append(
            Bar(iso, float(row["open"]), float(row["high"]), float(row["low"]), float(row["close"]))
        )
    times = ("09:15", *ENTRY_TIMES, "15:15")
    return {
        d: bars
        for d, bars in sessions.items()
        if tuple(b.t[11:16] for b in bars) == times
    }


def resolve_sl_tp_long(bars_after_entry, entry_ref, sl_pct=None, tp_pct=None):
    """Find earliest conservative exit for a long option position.

    Checks SL before TP inside the same 5-minute candle.
    Gap-through fills use the bar open (adverse to the holder).
    Returns (exit_hm, raw_exit_price, reason).
    """
    sl_lvl = entry_ref * (1.0 - sl_pct / 100.0) if sl_pct else None
    tp_lvl = entry_ref * (1.0 + tp_pct / 100.0) if tp_pct else None
    for hm, o, h, l, _c in bars_after_entry:
        if sl_lvl is not None and o <= sl_lvl:
            return hm, o, "sl"
        if tp_lvl is not None and o >= tp_lvl:
            return hm, o, "tp"
        if sl_lvl is not None and l <= sl_lvl:
            return hm, sl_lvl, "sl"
        if tp_lvl is not None and h >= tp_lvl:
            return hm, tp_lvl, "tp"
    last_hm, last_o, _h, _l, _c = bars_after_entry[-1]
    return last_hm, last_o, "time"


def resolve_sl_tp_directional(bars_after_entry, sign, entry_ref, sl_bps=None, tp_bps=None):
    """Find earliest conservative exit for a long (+1) or short (-1) FX/gold position.

    Checks SL before TP inside the same 5-minute candle.
    Gap-through fills use the bar open.
    Returns (exit_hm, raw_exit_price, reason).
    """
    sl_lvl = entry_ref * (1.0 - sign * sl_bps / 10000.0) if sl_bps else None
    tp_lvl = entry_ref * (1.0 + sign * tp_bps / 10000.0) if tp_bps else None
    for hm, o, h, l in bars_after_entry:
        if sign > 0:
            if sl_lvl is not None and o <= sl_lvl:
                return hm, o, "sl"
            if tp_lvl is not None and o >= tp_lvl:
                return hm, o, "tp"
            if sl_lvl is not None and l <= sl_lvl:
                return hm, sl_lvl, "sl"
            if tp_lvl is not None and h >= tp_lvl:
                return hm, tp_lvl, "tp"
        else:
            if sl_lvl is not None and o >= sl_lvl:
                return hm, o, "sl"
            if tp_lvl is not None and o <= tp_lvl:
                return hm, o, "tp"
            if sl_lvl is not None and h >= sl_lvl:
                return hm, sl_lvl, "sl"
            if tp_lvl is not None and l <= tp_lvl:
                return hm, tp_lvl, "tp"
    last_hm, last_o, _h, _l = bars_after_entry[-1]
    return last_hm, last_o, "time"


def chronological_folds(days, n_folds=4):
    """Split sorted session dates into n non-overlapping chronological folds."""
    ordered = sorted(days)
    size = len(ordered)
    if n_folds < 1 or size < n_folds:
        raise ValueError("Not enough sessions for the requested number of folds.")
    folds = []
    for k in range(n_folds):
        lo = (k * size) // n_folds
        hi = ((k + 1) * size) // n_folds
        folds.append(ordered[lo:hi])
    return folds


def summarize_trades(pnls, capital=100000.0, reasons=None):
    """Compute net P&L, win rate, max drawdown %, profit factor, and exit counts."""
    equity = peak = float(capital)
    worst_dd = 0.0
    wins = losses = 0
    gross_win = gross_loss = 0.0
    for p in pnls:
        equity += p
        peak = max(peak, equity)
        worst_dd = max(worst_dd, 100.0 * (1.0 - equity / peak))
        if p > 0:
            wins += 1
            gross_win += p
        elif p < 0:
            losses += 1
            gross_loss += abs(p)
    n = len(pnls)
    pf = round(gross_win / gross_loss, 2) if gross_loss > 0 else (None if gross_win == 0 else float("inf"))
    out = dict(
        trades=n,
        net=round(equity - capital, 2),
        win=round(100.0 * wins / n, 1) if n else None,
        dd=round(worst_dd, 2),
        pf=pf,
    )
    if reasons is not None:
        out["sl"] = reasons.count("sl")
        out["tp"] = reasons.count("tp")
        out["time"] = reasons.count("time")
    return out


def evaluate_nifty_sl_tp(
    rules,
    required,
    sl_pct=None,
    tp_pct=None,
    first_entry="09:20",
    last_entry="15:10",
    exit_time="15:15",
    slip=5.0,
    start=date(2025, 12, 19),
    end=date(2026, 12, 18),
    n_folds=4,
    capital=100000.0,
):
    """Evaluate a NIFTY option rule/combo with real 5-min option-bar SL/TP."""
    cfg = LabConfig(
        market="NIFTY",
        rules=list(rules),
        required=required,
        start=start,
        end=end,
        first_entry=first_entry,
        last_entry=last_entry,
        slip=slip,
    )
    key = "combined" if len(rules) > 1 else rules[0]
    series = history()["NIFTY"]
    days = sorted(d for d in series if start.isoformat() <= d <= end.isoformat())
    settings = {k: cfg.signal_config(k) for k in cfg.rules if k in PRICE_STRATEGIES}
    ob = option_bars_index()
    prem = premiums()
    folds = chronological_folds(days, n_folds)

    use_bars = sl_pct is not None or tp_pct is not None or exit_time != "15:15"
    all_pnls = []
    all_reasons = []
    by_day = {}
    missed_entry = 0
    missing_bars = 0

    for d in days:
        bars, _ = series[d]
        hits = decisions(bars, cfg, settings)
        if key not in hits:
            continue
        i, sign, _ = hits[key]
        entry_hm = bars[i + 1].t[11:16]
        side = "CE" if sign > 0 else "PE"
        q = prem.get((d, entry_hm, side, False))
        if not q or not q["in_open"]:
            missed_entry += 1
            continue
        expiry = q["expiry"]
        strike = int(q["strike"])
        qty = int(q["lot"])
        raw_entry = float(q["in_open"])
        if use_bars:
            contract = ob.get((d, expiry, strike, side))
            if not contract:
                missing_bars += 1
                continue
            seq = [
                (hm, *contract[hm])
                for hm in sorted(contract)
                if entry_hm <= hm <= exit_time
            ]
            if not seq or seq[-1][0] < exit_time and len(seq) < 2:
                missing_bars += 1
                continue
            exit_hm, raw_exit, reason = resolve_sl_tp_long(seq, raw_entry, sl_pct, tp_pct)
        else:
            if not q["out_open"]:
                missed_entry += 1
                continue
            raw_exit = float(q["out_open"])
            exit_hm, reason = "15:15", "time"

        buy = fill_price(raw_entry, True, slip, 0.05)
        sell = fill_price(raw_exit, False, slip, 0.05)
        fees = round(option_cost(qty * buy, True, d) + option_cost(qty * sell, False, d), 2)
        pnl = round((sell - buy) * qty - fees, 2)
        all_pnls.append(pnl)
        all_reasons.append(reason)
        by_day[d] = (pnl, reason)

    fold_stats = []
    for fdays in folds:
        fpnls = [by_day[d][0] for d in fdays if d in by_day]
        freasons = [by_day[d][1] for d in fdays if d in by_day]
        s = summarize_trades(fpnls, capital, freasons)
        s["range"] = f"{fdays[0]}..{fdays[-1]}"
        fold_stats.append(s)

    return dict(
        market="NIFTY",
        rules=list(rules),
        required=required,
        sl_pct=sl_pct,
        tp_pct=tp_pct,
        overall=summarize_trades(all_pnls, capital, all_reasons),
        folds=fold_stats,
        missed_entry=missed_entry,
        missing_bars=missing_bars,
        pos_folds=sum(1 for f in fold_stats if f["net"] > 0),
    )


def evaluate_spot_sl_tp(
    market,
    rules,
    required,
    sl_bps=None,
    tp_bps=None,
    first_entry="09:20",
    last_entry="15:10",
    exit_time="15:15",
    slip=1.0,
    start=date(2025, 12, 19),
    end=date(2026, 12, 18),
    n_folds=4,
    capital=10000.0,
    position_usd=9500.0,
):
    """Evaluate FX or archived spot XAUUSD with session window and bps SL/TP."""
    is_gold = market == "XAUUSD"
    series = (
        {d: (bars, "xau") for d, bars in spot_gold_sessions().items()}
        if is_gold
        else history()[market]
    )
    cfg = LabConfig(
        market="EURUSD" if is_gold else market,
        rules=list(rules),
        required=required,
        start=start,
        end=end,
        first_entry=first_entry,
        last_entry=last_entry,
        slip=slip,
    )
    key = "combined" if len(rules) > 1 else rules[0]
    days = sorted(d for d in series if start.isoformat() <= d <= end.isoformat())
    settings = {k: cfg.signal_config(k) for k in cfg.rules if k in PRICE_STRATEGIES}
    folds = chronological_folds(days, n_folds)
    usd_base = (not is_gold) and market.startswith("USD")

    all_pnls = []
    all_reasons = []
    by_day = {}
    for d in days:
        bars, _ = series[d]
        hits = decisions(bars, cfg, settings)
        if key not in hits:
            continue
        i, sign, _ = hits[key]
        entry_idx = i + 1
        entry_hm = bars[entry_idx].t[11:16]
        if entry_hm >= exit_time:
            continue
        raw_entry = bars[entry_idx].open
        seq = [
            (b.t[11:16], b.open, b.high, b.low)
            for b in bars[entry_idx:]
            if b.t[11:16] <= exit_time
        ]
        if not seq:
            continue
        _, raw_exit, reason = resolve_sl_tp_directional(seq, sign, raw_entry, sl_bps, tp_bps)
        qty = 1.0 if is_gold else (position_usd if usd_base else floor(position_usd / raw_entry))
        buy_or_sell = raw_entry * (1.0 + sign * slip / 10000.0)
        close_px = raw_exit * (1.0 - sign * slip / 10000.0)
        pnl = round(sign * (close_px - buy_or_sell) * qty / (raw_exit if usd_base else 1.0), 2)
        all_pnls.append(pnl)
        all_reasons.append(reason)
        by_day[d] = (pnl, reason)

    fold_stats = []
    for fdays in folds:
        fpnls = [by_day[d][0] for d in fdays if d in by_day]
        freasons = [by_day[d][1] for d in fdays if d in by_day]
        s = summarize_trades(fpnls, capital, freasons)
        s["range"] = f"{fdays[0]}..{fdays[-1]}"
        fold_stats.append(s)

    return dict(
        market=market,
        rules=list(rules),
        required=required,
        sl_bps=sl_bps,
        tp_bps=tp_bps,
        session=f"{first_entry}-{last_entry}->{exit_time}",
        overall=summarize_trades(all_pnls, capital, all_reasons),
        folds=fold_stats,
        pos_folds=sum(1 for f in fold_stats if f["net"] > 0),
    )
