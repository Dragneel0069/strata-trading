"""Offline strategy discovery. Each stage receives only its own chronological dates."""

from datetime import date
from math import sqrt
from statistics import correlation, mean, stdev
from typing import Literal, get_args

from pydantic import Field, model_validator

from . import quant, research

Family = Literal["ema", "rsi", "channel", "bollinger"]


class Experiment(research.Strict):
    market: quant.Market = "NIFTY"
    start: date = Field(quant.START, ge=quant.START, le=quant.END)
    end: date = Field(quant.END, ge=quant.START, le=quant.END)
    families: list[Family] = Field(
        default_factory=lambda: list(get_args(Family)), min_length=1, max_length=4
    )
    rounds: int = Field(3, ge=1, le=4)
    folds: int = Field(4, ge=2, le=6)
    holdout: int = Field(45, ge=20, le=50)
    slip: float | None = Field(None, ge=0, le=100)
    stop_pct: float | None = Field(None, gt=0, lt=100)
    target_pct: float | None = Field(None, gt=0, lt=100)
    first_entry: str = "09:20"
    explore_exits: bool = False
    min_pf: float = Field(1.3, ge=1, le=20)
    min_sharpe: float = Field(1.5, ge=0, le=10)
    max_dd: float = Field(15, gt=0, le=100)
    min_coverage: float = Field(95, ge=50, le=100)
    min_trades: int = Field(100, ge=10, le=300)
    min_windows: float = Field(70, ge=50, le=100)
    stress: float = Field(2, gt=1, le=5)

    @model_validator(mode="after")
    def check(self):
        if self.start > self.end or self.first_entry not in quant.ENTRY_TIMES:
            raise ValueError("Choose ordered dates and an entry time between 09:20 and 15:10 IST.")
        if len(set(self.families)) != len(self.families):
            raise ValueError("Choose distinct signal families.")
        return self


def catalog():
    return dict(
        defaults=Experiment().model_dump(mode="json"),
        times=quant.ENTRY_TIMES,
        markets=list(get_args(quant.Market)),
    )


def metrics(days, rows, capital, stress):
    """Missing quotes break the curve. No signal is a genuine flat session."""
    equity = peak = capital
    dd = cost = 0.0
    pnl, returns, curve = [], [], []
    for day in days:
        row = rows.get(day)
        if row and row["status"] != "filled":
            curve.append(None)
            continue
        change = row["pnl"] if row else 0.0
        if row:
            pnl.append(change)
            cost += row["cost"]
        returns.append(change / capital)
        equity = round(equity + change, 2)
        peak = max(peak, equity)
        dd = max(dd, 100 * (peak - equity) / peak)
        curve.append(equity)
    gain = sum(p for p in pnl if p > 0)
    loss = -sum(p for p in pnl if p < 0)
    sd = stdev(returns) if len(returns) > 1 else 0
    net = round(equity - capital, 2)
    return dict(
        days=days,
        curve=curve,
        trades=len(pnl),
        attempts=len(rows),
        coverage=100 * len(pnl) / len(rows) if rows else 0,
        net=net,
        pct=100 * net / capital,
        dd=dd,
        cost=round(cost, 2),
        stress_net=round(net - (stress - 1) * cost, 2),
        pf=gain / loss if loss else None,
        no_losses=loss == 0 and gain > 0,
        sharpe=sqrt(252) * mean(returns) / sd if sd else None,
        win=100 * sum(p > 0 for p in pnl) / len(pnl) if pnl else None,
    )


# Small, reproducible starting populations. Pairs require both signals on the same bar.
SEEDS = {
    "ema": [dict(fast=a, slow=b) for a, b in [(3, 13), (5, 21), (8, 34)]],
    "rsi": [dict(period=n, lower=low, upper=100 - low) for n, low in [(7, 25), (14, 30), (21, 35)]],
    "channel": [dict(channel_period=n) for n in (8, 14, 24)],
    "bollinger": [dict(band_period=n, band_width=w) for n, w in [(10, 1.5), (14, 2), (20, 2)]],
}
NAMES = {"ema": "EMA", "channel": "Channel", "rsi": "RSI", "bollinger": "Bollinger"}
LOOKBACK = {"ema": "slow", "rsi": "period", "channel": "channel_period", "bollinger": "band_period"}


def seeds(request):
    for key in request.families:
        for params in SEEDS[key]:
            yield [key], params
    for a, b in [("ema", "channel"), ("rsi", "bollinger")]:
        if a in request.families and b in request.families:
            yield [a, b], SEEDS[a][1] | SEEDS[b][1]


def variants(parent, step):
    """Increase smoothing after cost drag, shorten sparse signals, else explore both sides."""
    params = parent["params"]
    shifts = {"Costs erased profit": (1, 2), "Too few fills": (-1, -2)}.get(
        parent["diagnosis"], (-1, 1)
    )
    for rule in parent["rules"]:
        key = LOOKBACK[rule]
        for delta in shifts:
            value = params[key] + delta * step
            if max(3, params.get("fast", 0) + 1) <= value <= 45:
                yield parent["rules"], params | {key: value}

    if parent["explore_exits"]:
        cfg = parent["config"]
        # Preserve the user's base rule and try the changes separately.
        first = quant.ENTRY_TIMES.index(cfg.first_entry)
        if first + 6 < len(quant.ENTRY_TIMES):
            yield parent["rules"], params | {"first_entry": quant.ENTRY_TIMES[first + 6]}
        if "stop_pct" not in params:
            risk = (20, 40) if cfg.market == "NIFTY" else (0.3, 0.6)
            if (cfg.stop_pct, cfg.target_pct) != risk:
                yield parent["rules"], params | {"stop_pct": risk[0], "target_pct": risk[1]}


def diagnose(row):
    if not row["eligible"]:
        return "Too few fills"
    if row["net"] <= 0:
        return "Costs erased profit" if row["net"] + row["cost"] > 0 else "Net loss"
    if row["dd"] >= row["pct"]:
        return "Drawdown exceeds return"
    return "Positive after drawdown"


def rank(candidates, days, histories):
    # Use the same dates for every candidate. Missing option prices never become zero P&L.
    gaps = set()
    for rows in histories:
        gaps.update(research.missing(rows))
    keep = [day for day in days if day not in gaps]
    if len(keep) < 8:
        raise ValueError(
            "Fewer than eight comparable sessions. Widen the range or change the exits."
        )
    ranking = []
    for trial, history in zip(candidates, histories, strict=True):
        stats = research.path(trial["config"], keep, history)
        row = dict(
            id=trial["id"],
            name=trial["name"],
            sessions=len(keep),
            eligible=stats["trades"] >= 8,
            score=round(stats["pct"] - stats["dd"], 3),
            **{k: stats[k] for k in ("net", "pct", "cost", "dd", "trades")},
        )
        ranking.append(row | {"diagnosis": diagnose(row)})
    ranking.sort(key=lambda r: (not r["eligible"], -r["score"], -r["net"], r["id"]))
    if not ranking[0]["eligible"]:
        raise ValueError(
            "No strategy reached eight training trades. Widen dates or try another signal."
        )
    return ranking


def discover(req, days):
    population, histories, rounds, seen = [], [], [], set()
    proposals = [(None, rules, params) for rules, params in seeds(req)]
    for number in range(1, req.rounds + 1):
        before = len(population)
        for parent, rules, params in proposals:
            identity = (tuple(rules), tuple(sorted(params.items())))
            if identity in seen:
                continue
            seen.add(identity)
            base = dict(
                first_entry=req.first_entry, stop_pct=req.stop_pct, target_pct=req.target_pct
            )
            config = quant.LabConfig(
                market=req.market,
                rules=rules,
                required=len(rules),
                start=req.start,
                end=req.end,
                slip=req.slip,
                **(base | params),
            )
            label = (
                " + ".join(NAMES[k] for k in rules)
                + " "
                + "/".join(f"{v:g}" for k, v in params.items() if k not in base)
            )
            if "first_entry" in params:
                label += " from " + config.first_entry
            if "stop_pct" in params:
                label += f" SL {config.stop_pct:g}% TP {config.target_pct:g}%"
            population.append(
                dict(
                    id=len(population) + 1,
                    name=label,
                    rules=rules,
                    params=params,
                    generation=number,
                    parent=parent,
                    config=config,
                )
            )
            histories.append(research.observe(config, days))
        if len(population) == before:
            break
        ranked = rank(population, days, histories)
        rounds.append(dict(number=number, added=len(population) - before, ranking=ranked))
        proposals = []
        for row in ranked[:3]:
            parent = population[row["id"] - 1] | row | {"explore_exits": req.explore_exits}
            for rules, params in variants(parent, max(1, 5 - number)):
                proposals.append((parent["id"], rules, params))
    return population, histories, rounds


def decay(cfg, days):
    """Time-series IC of first direction vs raw underlying returns on aligned sessions."""
    series = quant.session_series(cfg.market)
    settings = {key: cfg.signal_config(key) for key in cfg.rules}
    key = "combined" if len(cfg.rules) > 1 else cfg.rules[0]
    observations = []
    for day in days:
        bars, _ = series[day]
        hit = quant.decisions(bars, cfg, settings).get(key)
        if not hit:
            continue
        i, sign, _ = hit
        start = i + 1
        if start + 12 < len(bars):
            observations.append(
                (
                    sign,
                    [10000 * (bars[start + n].open / bars[start].open - 1) for n in (1, 3, 6, 12)],
                )
            )

    def ic(block):
        if (
            len(block) < 10
            or len(set(x for x, _ in block)) < 2
            or len(set(y for _, y in block)) < 2
        ):
            return None
        return correlation(*zip(*block))

    result = []
    for column, minutes in enumerate((5, 15, 30, 60)):
        pairs = [(sign, changes[column]) for sign, changes in observations]
        moves = [s * y for s, y in pairs]
        blocks = [ic(pairs[j : j + 20]) for j in range(0, len(pairs) - 19, 20)]
        scores = [v for v in blocks if v is not None]
        ratio = mean(scores) / stdev(scores) if len(scores) >= 3 and stdev(scores) > 0 else None
        result.append(
            dict(
                minutes=minutes,
                n=len(moves),
                bps=mean(moves) if moves else None,
                hit=100 * sum(v > 0 for v in moves) / len(moves) if moves else None,
                ic=ic(pairs),
                blocks=len(scores),
                icir=ratio,
            )
        )
    return result


def gates(req, test, windows):
    positive = 100 * sum(w["net"] > 0 for w in windows) / len(windows)
    coverage = min([test["coverage"]] + [w["coverage"] for w in windows])
    pf = test["pf"]
    sharpe = test["sharpe"]
    return [
        dict(
            label="Profit factor",
            value=pf,
            limit=req.min_pf,
            unit="",
            ok=test["no_losses"] or (pf is not None and pf >= req.min_pf),
        ),
        dict(
            label="Annualized Sharpe",
            value=sharpe,
            limit=req.min_sharpe,
            unit="",
            ok=sharpe is not None and sharpe >= req.min_sharpe,
        ),
        dict(
            label="Max drawdown",
            value=test["dd"],
            limit=req.max_dd,
            unit="%",
            ok=test["dd"] <= req.max_dd,
            comparison="≤",
        ),
        dict(
            label="Lowest price coverage",
            value=coverage,
            limit=req.min_coverage,
            unit="%",
            ok=coverage >= req.min_coverage,
        ),
        dict(
            label="Holdout trades",
            value=test["trades"],
            limit=req.min_trades,
            unit="",
            ok=test["trades"] >= req.min_trades,
        ),
        dict(
            label="Profitable windows",
            value=positive,
            limit=req.min_windows,
            unit="%",
            ok=positive >= req.min_windows,
        ),
        dict(
            label=f"Net at {req.stress:g}× costs",
            value=test["stress_net"],
            limit=0,
            unit="money",
            ok=test["cost"] > 0 and test["stress_net"] > 0,
            comparison=">",
        ),
    ]


def run(req):
    days = sorted(research.dates_for(req.market, req.start, req.end))
    if len(days) < 48:
        raise ValueError(f"Only {len(days)} archived sessions. Select at least 48 for research.")
    cut = len(days) * (100 - req.holdout) // 100
    initial = cut // 2
    development, holdout = days[:cut], days[cut:]
    population, histories, rounds = discover(req, days[:initial])
    capital = research.capital(req.market)
    windows = []
    for j in range(req.folds):
        left = initial + (cut - initial) * j // req.folds
        right = initial + (cut - initial) * (j + 1) // req.folds
        ranking = rank(population, days[:left], histories)
        best = ranking[0]
        index = best["id"] - 1
        block = days[left:right]
        # Select before appending any outcomes from this window.
        for i, trial in enumerate(population):
            rows = research.observe(trial["config"], block)
            histories[i].update(rows)
            if i == index:
                scored = metrics(block, rows, capital, req.stress)
        windows.append(
            dict(
                through=days[left - 1],
                start=block[0],
                end=block[-1],
                id=best["id"],
                name=best["name"],
                ranking=ranking,
                **{k: scored[k] for k in ("net", "trades", "coverage", "attempts")},
            )
        )

    final = rank(population, development, histories)
    trials = []
    for row in final:
        trial = population[row["id"] - 1]
        trials.append(row | {k: trial[k] for k in ("rules", "generation", "parent", "params")})
    chosen = population[final[0]["id"] - 1]["config"]
    # Exactly one strategy enters the final period. Nothing below can update the ranking.
    winner = quant.LabConfig.model_validate(
        chosen.model_dump() | {"start": holdout[0], "end": holdout[-1]}
    )
    rows = research.observe(winner, holdout)
    test = metrics(holdout, rows, capital, req.stress)
    checks = gates(req, test, windows)
    # A sensitivity check, not a statistical significance test.
    best_day = max((r["pnl"] for r in rows.values() if r["status"] == "filled"), default=0)
    test["net_without_best"] = round(test["net"] - max(0, best_day), 2)
    return dict(
        request=req.model_dump(mode="json"),
        capital=capital,
        training=dict(
            start=days[0],
            end=development[-1],
            sessions=cut,
            initial=initial,
            seed_end=days[initial - 1],
        ),
        winner=winner.model_dump(mode="json"),
        trials=trials,
        rounds=rounds,
        windows=windows,
        gates=checks,
        passed=all(g["ok"] for g in checks),
        checks_passed=sum(g["ok"] for g in checks),
        test=test,
        decay=decay(winner, holdout),
        missing=research.missing(rows),
        ledger=[r for r in rows.values() if r["status"] == "filled"],
    )


def forward(cfg):
    """Replay the locked configuration only beyond its research cutoff."""
    if cfg.halt:
        raise ValueError("Alpha monitoring requires uncensored sessions.")
    days = sorted(d for d in quant.session_series(cfg.market) if str(cfg.end) < d <= str(quant.END))
    if not days:
        raise ValueError("No new sessions in this archive. Record paper results manually.")
    rows = research.observe(cfg, days)
    summary = metrics(days, rows, research.capital(cfg.market), 2)
    return dict(
        summary=summary,
        missing=research.missing(rows),
        ledger=[r for r in rows.values() if r["status"] == "filled"],
    )
