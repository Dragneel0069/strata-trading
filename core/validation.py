"""Out-of-sample parameter selection and reproducible daily P&L bootstraps."""

from math import ceil
from random import Random
from typing import Literal

from pydantic import Field, model_validator

from . import research


class Walk(research.Search):
    train_pct: int = Field(50, ge=50, le=90)
    folds: int = Field(4, ge=2, le=8)
    window: Literal["expanding", "rolling"] = "expanding"


def walk(request: Walk):
    """Refit before each test window and stitch its fills into one continuous account."""
    cfg = request.config
    days = sorted(research.dates_for(cfg.market, cfg.start, cfg.end))
    initial = len(days) * request.train_pct // 100
    remaining = len(days) - initial
    if initial < 2 or remaining < 2 * request.folds:
        raise ValueError(
            "Allow at least two sessions per test window. Widen the dates or reduce windows."
        )
    candidates = list(request.candidates())
    cached = [{} for _ in candidates]
    stitched, gaps, folds = {}, {}, []
    seen = 0
    base = research.capital(cfg.market)
    for i in range(request.folds):
        start = initial + i * remaining // request.folds
        end = initial + (i + 1) * remaining // request.folds
        left = start - initial if request.window == "rolling" else 0
        train, test = days[left:start], days[start:end]
        # Only past dates enter the cache. Outcomes of other candidates on this
        # window are unavailable until the next training cutoff.
        for cache, (_, candidate) in zip(cached, candidates):
            cache.update(research.observe(candidate, days[seen:start]))
        seen = start
        history = [{d: cache[d] for d in train if d in cache} for cache in cached]
        try:
            ranking, excluded = research.rank_training(request, candidates, train, history)
        except ValueError as exc:
            raise ValueError(f"Window {i + 1} · {exc}") from None
        top = ranking[0]
        winner = candidates[top["id"] - 1][1]
        scored = research.observe(winner, test)
        missing = research.missing(scored)
        gaps.update(missing)
        for d, row in scored.items():
            if d not in missing:
                stitched[d] = dict(row, window=i + 1, candidate=top["id"])
        folds.append(
            dict(
                window=i + 1,
                train_start=train[0],
                train_end=train[-1],
                train_calendar=len(train),
                train_excluded=excluded,
                ranking=ranking,
                start=test[0],
                end=test[-1],
                calendar=len(test),
                sessions=len(test) - len(missing),
                winner=winner.model_dump(mode="json") | {"start": test[0], "end": test[-1]},
            )
        )
    valid = [d for d in days[initial:] if d not in gaps]
    if not valid:
        raise ValueError("No priced test sessions across the windows. Widen the dates.")
    result = research.path(cfg, valid, stitched)
    for fold in folds:
        fills = [r for r in result["ledger"] if r["window"] == fold["window"]]
        fold.update(
            trades=len(fills),
            net=round(sum(r["pnl"] for r in fills), 2) if fold["sessions"] else None,
            halted=bool(result["halt"] and result["halt"] < fold["start"]),
        )
    return dict(
        request=request.model_dump(mode="json"),
        capital=base,
        folds=folds,
        test=dict(
            **research.details(result, valid),
            excluded=gaps,
            calendar=remaining,
            days=valid,
            curve=result["curve"],
            ledger=result["ledger"],
        ),
    )


class Simulation(research.Strict):
    # Percentage points of original capital per included historical session.
    changes: list[float] = Field(min_length=10, max_length=300)
    paths: int = Field(1000, ge=100, le=5000)
    horizon: int = Field(60, ge=5, le=252)
    block: int = Field(5, ge=1, le=20)
    seed: int = Field(42, ge=0, le=2147483647)
    threshold: float = Field(20, gt=0, le=100)

    @model_validator(mode="after")
    def valid_sample(self):
        if self.block > min(len(self.changes), self.horizon):
            raise ValueError("Block length cannot exceed the sample or simulated horizon.")
        if any(abs(x) > 10000 for x in self.changes):
            raise ValueError("Daily changes must be within 10,000 percentage points.")
        if not any(self.changes):
            raise ValueError("No daily P&L to resample. Try a run with filled trades.")
        return self


def quantiles(values):
    """Linear interpolation at the 5th, 50th and 95th percentiles."""
    ordered = sorted(values)

    def percentile(p):
        h = (len(ordered) - 1) * p
        return round(ordered[int(h)] + (ordered[ceil(h)] - ordered[int(h)]) * (h - int(h)), 6)

    return {"p05": percentile(0.05), "p50": percentile(0.5), "p95": percentile(0.95)}


def simulate(request: Simulation):
    rng = Random(request.seed)
    n = len(request.changes)
    # Use fixed-size P&L, as in the backtests. The whole portfolio moves together.
    daily = [[] for _ in range(request.horizon)]
    paths = []
    for i in range(request.paths):
        balance = peak = 100.0
        worst = 0.0
        hit = depleted = None
        for d, values in enumerate(daily):
            if depleted is None:
                if d % request.block == 0:
                    start = rng.randrange(n)
                delta = request.changes[(start + d % request.block) % n]
                balance = round(balance + delta, 10)
                peak = max(peak, balance)
                worst = max(worst, 100 * (peak - balance) / peak)
                if hit is None and worst + 1e-10 >= request.threshold:
                    hit = d + 1
                if balance <= 0:
                    depleted = d + 1
            values.append(balance)
        paths.append(
            dict(
                path=i + 1,
                final=round(balance, 8),
                net_pct=round(balance - 100, 8),
                drawdown=round(worst, 6),
                breach_day=hit,
                depleted_day=depleted,
            )
        )

    def frequency(field):
        return round(100 * sum(field(p) for p in paths) / request.paths, 4)

    return dict(
        settings=request.model_dump(exclude={"changes"}),
        sample=n,
        loss_pct=frequency(lambda p: p["net_pct"] < 0),
        breach_pct=frequency(lambda p: p["breach_day"] is not None),
        depleted_pct=frequency(lambda p: p["depleted_day"] is not None),
        returns=quantiles([p["net_pct"] for p in paths]),
        drawdowns=quantiles([p["drawdown"] for p in paths]),
        bands=[dict(session=d + 1, **quantiles(values)) for d, values in enumerate(daily)],
        paths=paths,
    )
