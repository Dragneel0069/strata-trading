"""Chronological grid search and fixed-weight, multi-strategy return attribution."""

from datetime import date
from itertools import product
from math import fsum, prod
from statistics import StatisticsError, correlation
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from .quant import (
    END,
    START,
    LabConfig,
    decisions,
    price,
    session_series,
    simulate_path,
)
from .strategies import PRICE_STRATEGIES

# Only parameters actually used by the active signal can vary.
PARAMETERS = {
    "ema": ("fast", "slow"),
    "macd": ("macd_fast", "macd_slow", "macd_signal"),
    "rsi": ("period", "lower", "upper"),
    "channel": ("channel_period", "channel_buffer"),
    "bollinger": ("band_period", "band_width"),
    "orb": ("opening_minutes", "opening_buffer"),
    "keltner": ("kc_period", "kc_width"),
    "supertrend": ("atr_period", "atr_factor"),
    "regression": ("regression_period", "min_r2"),
    "roc": ("roc_period", "roc_percent"),
    "cusum": ("vol_period", "cusum_limit", "cusum_drift"),
    "efficiency": ("er_period", "er_threshold"),
    "nr7": ("nr_length",),
    "adx": ("adx_floor",),
    "squeeze": ("squeeze_bars",),
}
RISK_FIELDS = ("stop_pct", "target_pct")


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Search(Strict):
    config: LabConfig
    axes: dict[str, list[float]] = Field(min_length=1, max_length=2)
    train_pct: int = Field(default=70, ge=50, le=90)
    min_trades: int = Field(default=10, ge=1, le=300)
    objective: Literal["profit", "adjusted", "drawdown"] = "profit"

    @model_validator(mode="after")
    def grid(self):
        valid = set(RISK_FIELDS)
        for k in self.config.rules:
            valid.update(PARAMETERS.get(k, ()))
        if not valid.issuperset(self.axes):
            raise ValueError(
                "Tune a parameter belonging to the selected rules, a stop or a target."
            )
        for values in self.axes.values():
            if not values or len(set(values)) != len(values):
                raise ValueError("Each parameter needs a list of distinct values.")
        if not 2 <= prod(map(len, self.axes.values())) <= 36:
            raise ValueError("Choose between 2 and 36 distinct combinations.")
        return self

    def candidates(self):
        original = self.config.model_dump()
        for point in product(*self.axes.values()):
            params = dict(zip(self.axes, point))
            # A zero in a risk grid explicitly disables that protective level.
            overrides = {k: None if k in RISK_FIELDS and v == 0 else v for k, v in params.items()}
            try:
                yield params, LabConfig.model_validate(original | overrides)
            except ValidationError as exc:
                detail = exc.errors()[0]["msg"].removeprefix("Value error, ")
                label = ", ".join(f"{k}={v:g}" for k, v in params.items())
                raise ValueError(f"Invalid combination ({label}). {detail}") from None


def dates_for(market, start, end):
    return {d for d in session_series(market) if str(start) <= d <= str(end)}


def observe(cfg, days):
    """Select and price only the configured vote, including an explicit missing outcome."""
    series = session_series(cfg.market)
    settings = {k: cfg.signal_config(k) for k in cfg.rules if k in PRICE_STRATEGIES}
    key = "combined" if len(cfg.rules) > 1 else cfg.rules[0]
    rows = {}
    for day in days:
        bars, source = series[day]
        votes = decisions(bars, cfg, settings)
        if key == "combined" and cfg.coverage == "common":
            # Match the Lab's common-date filter for every constituent of a vote.
            missing_components = {}
            for component, signal in votes.items():
                if component != key:
                    status = price(day, signal, bars, source, cfg)["status"]
                    if status != "filled":
                        missing_components[component] = status
            if missing_components:
                rows[day] = {"status": ", ".join(f"{k} {v}" for k, v in missing_components.items())}
                continue
        hit = votes.get(key)
        if hit:
            rows[day] = price(day, hit, bars, source, cfg)
    return rows


def capital(market):
    return 100000 if market == "NIFTY" else 10000


def missing(rows):
    return {d: r["status"] for d, r in rows.items() if r["status"] != "filled"}


def path(cfg, days, rows):
    return simulate_path(
        "signal",
        days,
        {d: {"signal": rows[d]} if d in rows else {} for d in days},
        capital(cfg.market),
        cfg,
    )


def details(stats, days):
    return dict(
        start=days[0],
        end=days[-1],
        sessions=len(days),
        **{k: stats[k] for k in ("net", "pct", "dd", "trades", "win", "cost", "halt")},
    )


def rank_training(request, candidates, train, train_rows):
    """Rank only the supplied historical window. Never score future rows."""
    excluded = {}
    for i, rows in enumerate(train_rows, 1):
        for day, reason in missing(rows).items():
            excluded.setdefault(day, {})[str(i)] = reason
    comparable = [d for d in train if d not in excluded]
    if len(comparable) < request.min_trades:
        raise ValueError(
            "Too few comparable training sessions. Lower the minimum trades or widen the dates."
        )
    ranking = []
    for i, ((params, c), rows) in enumerate(zip(candidates, train_rows), 1):
        stats = path(c, comparable, rows)
        pct, dd = stats["pct"], stats["dd"]
        score = {"profit": pct, "adjusted": pct - dd, "drawdown": -dd}[request.objective]
        ranking.append(
            dict(
                id=i,
                params=params,
                eligible=stats["trades"] >= request.min_trades,
                score=round(score, 3),
                **details(stats, comparable),
            )
        )
    ranking.sort(key=lambda r: (not r["eligible"], -r["score"], -r["net"], r["dd"], r["id"]))
    best = ranking[0]
    if not best["eligible"]:
        raise ValueError(
            "No combination reached the minimum number of trades on the shared training dates."
        )
    return ranking, excluded


def optimize(request):
    cfg = request.config
    days = sorted(dates_for(cfg.market, cfg.start, cfg.end))
    cut = len(days) * request.train_pct // 100
    train, test = days[:cut], days[cut:]
    if min(len(train), len(test)) < 2:
        raise ValueError("Widen the range to include at least two training and two test sessions.")
    candidates = list(request.candidates())
    train_rows = [observe(c, train) for _, c in candidates]
    ranking, excluded = rank_training(request, candidates, train, train_rows)
    best = ranking[0]
    base = capital(cfg.market)
    # No holdout session is evaluated until the training winner is locked.
    _, winner = candidates[best["id"] - 1]
    scored = observe(winner, test)
    gaps = missing(scored)
    valid = [d for d in test if d not in gaps]
    if not valid:
        raise ValueError("All test signals are unpriced. Widen the date range.")
    result = path(winner, valid, scored)
    winner_config = winner.model_dump(mode="json") | {"start": test[0], "end": test[-1]}
    return dict(
        request=request.model_dump(mode="json"),
        capital=base,
        ranking=ranking,
        training=dict(start=train[0], end=train[-1], sessions=len(train), excluded=excluded),
        winner=winner_config,
        test=dict(
            **details(result, valid),
            excluded=gaps,
            calendar=len(test),
            days=valid,
            curve=result["curve"],
            ledger=result["ledger"],
        ),
    )


class Allocation(Strict):
    name: str = Field(min_length=1, max_length=80)
    config: LabConfig
    weight: float = Field(gt=0, le=100)
    trained_through: date | None = None


class Portfolio(Strict):
    start: date = Field(default=START, ge=START, le=END)
    end: date = Field(default=END, ge=START, le=END)
    legs: list[Allocation] = Field(min_length=2, max_length=6)
    halt: float = Field(default=0, ge=0, le=100)

    @model_validator(mode="after")
    def allocation(self):
        if self.start > self.end:
            raise ValueError("Choose dates in order.")
        if abs(fsum(leg.weight for leg in self.legs) - 100) > 1e-7:
            raise ValueError("Portfolio weights must add up to 100%.")
        names = {leg.name.strip().casefold() for leg in self.legs}
        if "" in names or len(names) != len(self.legs):
            raise ValueError("Give each strategy a distinct name.")
        if any(leg.trained_through and self.start <= leg.trained_through for leg in self.legs):
            raise ValueError("Start after every optimized strategy’s training period.")
        return self


def corr(a, b):
    try:
        return round(correlation(a, b), 3)
    except StatisticsError:
        return None


def portfolio(request):
    legs = request.legs
    calendars = [dates_for(leg.config.market, request.start, request.end) for leg in legs]
    shared = sorted(set.intersection(*calendars))
    if not shared:
        raise ValueError("No common archived sessions. Change markets or dates.")
    # A strategy's dates are overridden by the portfolio window, never its signal settings.
    configs = [
        LabConfig.model_validate(
            leg.config.model_dump() | {"start": request.start, "end": request.end}
        )
        for leg in legs
    ]
    series = [observe(c, shared) for c in configs]
    excluded = {}
    for leg, rows in zip(legs, series):
        for day, reason in missing(rows).items():
            excluded.setdefault(day, {})[leg.name] = reason
    days = [day for day in shared if day not in excluded]
    if len(days) < 2:
        raise ValueError(
            "Fewer than two comparable sessions remain after excluding missing prices."
        )
    histories = [path(c, days, rows) for c, rows in zip(configs, series)]
    index = peak = 100.0
    worst = 0
    halt = None
    daily = []
    # Fixed starting weights. One percentage point of capital equals one index point.
    signals = [{r["day"]: r for r in h["ledger"]} for h in histories]
    contributions = [[] for _ in legs]
    trades = []
    for day in days:
        changes = []
        active = halt is None
        for j, leg in enumerate(legs):
            row = signals[j].get(day) if active else None
            change = 0.0
            if row:
                change = row["pnl"] * leg.weight / capital(leg.config.market)
                trades.append(
                    dict(leg=j + 1, market=leg.config.market, **row, contribution=round(change, 8))
                )
            changes.append(change)
            contributions[j].append(change)
        index = round(index + fsum(changes), 10)
        peak = max(index, peak)
        dd = 100 * (1 - index / peak)
        worst = max(worst, dd)
        if active and ((request.halt and dd + 1e-10 >= request.halt) or index <= 0):
            halt = day
        daily.append(
            dict(
                day=day,
                index=round(index, 8),
                drawdown=round(dd, 6),
                active=active,
                contributions=[round(v, 8) for v in changes],
            )
        )
    summary = []
    for i, (leg, h) in enumerate(zip(legs, histories)):
        fills = [t for t in trades if t["leg"] == i + 1]
        net = round(fsum(t["pnl"] for t in fills), 2)
        summary.append(
            dict(
                name=leg.name,
                weight=leg.weight,
                market=leg.config.market,
                trades=len(fills),
                net=net,
                cost=round(fsum(t["cost"] for t in fills), 2),
                pct=round(100 * net / capital(leg.config.market), 6),
                contribution=round(fsum(contributions[i]), 8),
                halted=h["halt"] if not halt or (h["halt"] and h["halt"] <= halt) else None,
            )
        )
    n = sum(d["active"] for d in daily)
    return dict(
        request=request.model_dump(mode="json"),
        legs=summary,
        daily=daily,
        ledger=trades,
        excluded=excluded,
        unshared=sorted(set.union(*calendars) - set(shared)),
        shared=len(shared),
        correlation=[[corr(a[:n], b[:n]) for b in contributions] for a in contributions],
        pct=round(index - 100, 6),
        dd=round(worst, 4),
        end_index=round(index, 8),
        halt=halt,
        active_days=n,
    )
