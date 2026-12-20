"""Walk-forward evaluation with conservative intrabar SL/TP and session filters."""

import csv
import io
import zipfile
from collections import Counter
from datetime import date
from functools import lru_cache
from math import floor, isfinite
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


def index_options(rows):
    """No last-row-wins duplicates, invalid OHLC or cross-contract splicing."""
    index = {}
    identities = {}
    valid_times = {"09:15", *ENTRY_TIMES, "15:15", "15:20", "15:25"}
    for row in rows:
        strike = float(row["strike"])
        lot = int(row["lot"])
        if (
            not strike.is_integer()
            or strike <= 0
            or lot <= 0
            or not row["token"].strip()
            or row["side"] not in {"CE", "PE"}
        ):
            raise ValueError("Invalid option identity.")
        key = (row["day"], row["expiry"], int(strike), row["side"])
        hm = row["hm"]
        if hm not in valid_times or row["expiry"] < row["day"]:
            raise ValueError(f"Invalid option time or expired contract at {key} {hm}")
        contract = index.setdefault(key, {})
        identity = (row["token"], lot)
        if identities.setdefault(key, identity) != identity or hm in contract:
            raise ValueError(f"Duplicate or inconsistent contract at {key} {hm}")
        o, h, l, c = (float(row[n]) for n in ("open", "high", "low", "close"))
        if not (all(map(isfinite, (o, h, l, c))) and 0 < l <= min(o, c) <= max(o, c) <= h):
            raise ValueError(f"Invalid option OHLC at {key} {hm}")
        contract[hm] = (o, h, l, c)
    return index, identities


@lru_cache(maxsize=1)
def option_archive():
    with (ROOT / "web/intraday/option_bars.csv").open(encoding="utf-8-sig", newline="") as f:
        return index_options(csv.DictReader(f))


def option_bars_index():
    return option_archive()[0]


def option_path(day, entry, side, q, exit_time="15:15"):
    """Verify the same expiry, strike, token, lot and entire holding window."""
    key = (day, q["expiry"], int(q["strike"]), side)
    grid = (*ENTRY_TIMES, "15:15")
    needed = grid[grid.index(entry) : grid.index(exit_time) + 1]
    index, identity = option_archive()
    path = index.get(key)
    if not path:
        return None, "no contract candles"
    if identity[key] != (q["token"], int(q["lot"])):
        return None, "contract identity mismatch"
    for hm in needed:
        if hm not in path:
            return None, "missing candle " + hm
    if path[entry][0] != float(q["in_open"]) or (
        exit_time == "15:15" and (not q["out_open"] or path[exit_time][0] != float(q["out_open"]))
    ):
        return None, "inconsistent boundary price"
    return [(hm, *path[hm]) for hm in needed], None


def audit_nifty(by_month=False):
    """Account for each possible front-expiry entry once, even absent records."""
    sessions = history()["NIFTY"]
    book = premiums()
    totals = Counter()
    months = {}
    for day in sorted(sessions):
        bars, _ = sessions[day]
        month = months.setdefault(day[:7], Counter())
        for i, hm in enumerate(ENTRY_TIMES):
            for side in ("CE", "PE"):
                q = book.get((day, hm, side, False))
                if not q or not q["in_open"]:
                    problem = "missing entry"
                elif not q["out_open"]:
                    problem = "missing exit"
                elif int(q["strike"]) != 50 * int((bars[i].close + 25) / 50):
                    problem = "strike mismatch"
                else:
                    _, problem = option_path(day, hm, side, q)
                category = problem or "complete"
                if problem and problem.startswith("missing candle "):
                    category = "missing candle"
                totals[category] += 1
                month[category] += 1
    result = dict(
        index_sessions=len(sessions),
        possible_entries=totals.total(),
        priced_entries=totals.total() - totals["missing entry"] - totals["missing exit"],
        complete_paths=totals["complete"],
        coverage=totals,
    )
    if by_month:
        result["months"] = months
    return result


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
        sessions.setdefault(day, []).append(
            Bar(iso, float(row["open"]), float(row["high"]), float(row["low"]), float(row["close"]))
        )
    times = ("09:15", *ENTRY_TIMES, "15:15")
    return {d: bars for d, bars in sessions.items() if tuple(b.t[11:16] for b in bars) == times}


def resolve_sl_tp_long(bars_after_entry, entry_ref, sl_pct=None, tp_pct=None, *, exit_time="15:15"):
    """Find earliest conservative exit for a long option position.

    Checks SL before TP inside the same 5-minute candle.
    Gap-through fills use the bar open (adverse to the holder).
    Returns (exit_hm, raw_exit_price, reason).
    """
    sl_lvl = entry_ref * (1.0 - sl_pct / 100.0) if sl_pct else None
    tp_lvl = entry_ref * (1.0 + tp_pct / 100.0) if tp_pct else None
    for hm, o, h, l, _c in bars_after_entry:
        # At the scheduled boundary only the opening print is knowable.
        if hm == exit_time:
            return hm, o, "time"
        if hm > exit_time:
            raise ValueError("Missing scheduled exit print.")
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


def resolve_sl_tp_directional(
    bars_after_entry, sign, entry_ref, sl_bps=None, tp_bps=None, *, exit_time="15:15"
):
    """Find earliest conservative exit for a long (+1) or short (-1) FX/gold position.

    Checks SL before TP inside the same 5-minute candle.
    Gap-through fills use the bar open.
    Returns (exit_hm, raw_exit_price, reason).
    """
    sl_lvl = entry_ref * (1.0 - sign * sl_bps / 10000.0) if sl_bps else None
    tp_lvl = entry_ref * (1.0 + sign * tp_bps / 10000.0) if tp_bps else None
    for hm, o, h, l in bars_after_entry:
        # At the scheduled boundary only the opening print is knowable.
        if hm == exit_time:
            return hm, o, "time"
        if hm > exit_time:
            raise ValueError("Missing scheduled exit print.")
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
    pf = (
        round(gross_win / gross_loss, 2)
        if gross_loss > 0
        else (None if gross_win == 0 else float("inf"))
    )
    out = dict(
        trades=n,
        net=round(equity - capital, 2),
        win=round(100.0 * wins / n, 1) if n else None,
        dd=round(worst_dd, 2),
        pf=pf if pf is not None and isfinite(pf) else None,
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
    matched_coverage=False,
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
    prem = premiums()
    folds = chronological_folds(days, n_folds)

    use_bars = matched_coverage or sl_pct is not None or tp_pct is not None or exit_time != "15:15"
    all_pnls = []
    all_reasons = []
    by_day = {}
    baseline = []
    excluded = {}
    grid = (*ENTRY_TIMES, "15:15")
    if exit_time not in grid or exit_time <= first_entry:
        raise ValueError("Invalid exit window.")
    missed_entry = 0
    missing_bars = 0

    for d in days:
        bars, _ = series[d]
        hits = decisions(bars, cfg, settings)
        if key not in hits:
            continue
        i, sign, _ = hits[key]
        entry_hm = bars[i + 1].t[11:16]
        if entry_hm >= exit_time:
            continue
        side = "CE" if sign > 0 else "PE"
        q = prem.get((d, entry_hm, side, False))
        if not q or not q["in_open"]:
            missed_entry += 1
            excluded[d] = "missing entry"
            continue
        qty = int(q["lot"])
        raw_entry = float(q["in_open"])
        buy = fill_price(raw_entry, True, slip, 0.05)
        if use_bars:
            seq, problem = option_path(d, entry_hm, side, q, exit_time)
            if problem:
                missing_bars += 1
                excluded[d] = problem
                continue
            timed_exit = seq[-1][1]
            _, raw_exit, reason = resolve_sl_tp_long(seq, buy, sl_pct, tp_pct, exit_time=exit_time)
        else:
            if not q["out_open"]:
                missed_entry += 1
                excluded[d] = "missing exit"
                continue
            raw_exit = timed_exit = float(q["out_open"])
            reason = "time"
        ref = fill_price(timed_exit, False, slip, 0.05)
        costs = round(option_cost(qty * buy, True, d) + option_cost(qty * ref, False, d), 2)
        baseline.append(round((ref - buy) * qty - costs, 2))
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
        coverage="complete intraday bars" if use_bars else "entry and exit prices",
        excluded=excluded,
        daily={d: v[0] for d, v in by_day.items()},
        matched_baseline=summarize_trades(baseline, capital),
        delta_vs_matched=round(sum(all_pnls) - sum(baseline), 2),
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
    if exit_time not in (*ENTRY_TIMES, "15:15") or exit_time <= first_entry:
        raise ValueError("Invalid exit window.")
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
            (b.t[11:16], b.open, b.high, b.low) for b in bars[entry_idx:] if b.t[11:16] <= exit_time
        ]
        if not seq:
            continue
        entry_fill = raw_entry * (1 + sign * slip / 10000)
        _, raw_exit, reason = resolve_sl_tp_directional(
            seq, sign, entry_fill, sl_bps, tp_bps, exit_time=exit_time
        )
        qty = 1.0 if is_gold else (position_usd if usd_base else floor(position_usd / raw_entry))
        buy_or_sell = entry_fill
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
        daily={d: v[0] for d, v in by_day.items()},
        session=f"{first_entry}-{last_entry}->{exit_time}",
        overall=summarize_trades(all_pnls, capital, all_reasons),
        folds=fold_stats,
        pos_folds=sum(1 for f in fold_stats if f["net"] > 0),
    )


def walk_forward(
    market, candidates, *, n_folds=4, start=date(2025, 12, 19), end=date(2026, 12, 18), capital=None
):
    """Choose by net P&L on earlier folds. Score only on the next untouched fold.

    Candidates are dictionaries of strategy arguments. Keep timing, capital and
    transaction costs fixed across runs. Missing observations are removed from
    every candidate on the same date. A valid day without a trade contributes zero.
    """
    if n_folds < 2 or not candidates:
        raise ValueError("Supply candidates and at least two folds.")
    nifty = market == "NIFTY"
    allowed = {"rules", "required"} | ({"sl_pct", "tp_pct"} if nifty else {"sl_bps", "tp_bps"})
    capital = capital if capital is not None else (100000 if nifty else 10000)
    if capital <= 0:
        raise ValueError("Capital must be positive.")
    series = spot_gold_sessions() if market == "XAUUSD" else history()[market]
    days = sorted(d for d in series if str(start) <= d <= str(end))
    folds = chronological_folds(days, n_folds)
    scores = []
    missing = set()
    for candidate in candidates:
        if set(candidate) - allowed:
            raise ValueError("Vary only signals, required votes, stop and target.")
        args = dict(**candidate, start=start, end=end, n_folds=n_folds, capital=capital)
        result = (
            evaluate_nifty_sl_tp(**args, matched_coverage=True)
            if nifty
            else evaluate_spot_sl_tp(market, **args)
        )
        missing.update(result.get("excluded", {}))
        scores.append(result["daily"])
    return score_windows(market, candidates, folds, scores, missing, capital)


def score_windows(market, candidates, folds, scores, missing, capital):
    """Select on earlier folds. Score each winner on untouched common sessions."""
    trials = []
    past = []
    pnl = []
    for i, fold in enumerate(folds):
        usable = [d for d in fold if d not in missing]
        if not usable:
            raise ValueError("No common data in a fold. Reduce the candidate set.")
        if i:
            train = [round(sum(r.get(d, 0) for d in past), 2) for r in scores]
            winner = max(range(len(train)), key=train.__getitem__)
            test = [scores[winner][d] for d in usable if d in scores[winner]]
            pnl.extend(test)
            trials.append(
                dict(
                    train_start=past[0],
                    train_end=past[-1],
                    test_start=fold[0],
                    test_end=fold[-1],
                    available_sessions=len(fold),
                    test_sessions=len(usable),
                    selected=winner,
                    training_net=train,
                    results=summarize_trades(test, capital),
                )
            )
        past.extend(usable)
    return dict(
        market=market,
        candidates=candidates,
        excluded_dates=sorted(missing),
        folds=trials,
        out_of_sample=summarize_trades(pnl, capital),
    )
