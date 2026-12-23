"""Strata historical strategy backtester."""

import argparse
import io
import threading
import time
from collections import OrderedDict
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile

from fastapi import Depends, FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from core import alpha, kraken, live_feed, nifty_data, quant, research, structure, validation
from core.engine import Settings, simulate
from core.feeds import SYMBOLS, availability, history, read_csv
from core.market_data import MARKETS
from core.plans import PlanExport
from core.recorder import Recorder, Start
from core.strategies import PRICE_STRATEGIES, PriceStrategy
from execution.dashboard import dashboard
from execution.replay import Advance, PaperReplay, Rehearsal
from execution.replay import sessions as replay_sessions

ROOT = Path(__file__).resolve().parent


@dataclass
class Session:
    rehearsal: PaperReplay | None = None
    runs: OrderedDict = field(default_factory=OrderedDict)
    alpha_dates: dict = field(default_factory=dict)
    rows: list = field(default_factory=list)
    lock: object = field(default_factory=threading.RLock)
    accessed: float = field(default_factory=time.monotonic)


sessions = {}
sessions_lock = threading.Lock()


def session(x_workspace: str = Header(pattern=r"^[a-f0-9]{32}$")):
    with sessions_lock:
        now = time.monotonic()
        for key, item in list(sessions.items()):
            if now - item.accessed > 7200:
                if sessions[key].rehearsal:
                    sessions[key].rehearsal.db.close()
                del sessions[key]
        if x_workspace not in sessions and len(sessions) >= 32:
            raise ValueError("This local server is at session capacity.")
        obj = sessions.setdefault(x_workspace, Session())
        obj.accessed = now
        return obj


@asynccontextmanager
async def lifespan(_):
    def warm():
        try:
            history(Settings())
        except Exception:
            pass

    live_feed.start_spot()
    threading.Thread(target=warm, daemon=True).start()
    try:
        yield
    finally:
        recorder.stop.set()
        live_feed.stop_spot()


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
app.state.monitor_path = None
recorder = Recorder(ROOT / "data" / "market-recordings.sqlite3")
app.mount("/static", StaticFiles(directory=ROOT / "web"), name="static")
app.mount("/wickline", StaticFiles(directory=ROOT / "vendor/wickline", html=True), name="wickline")


@app.middleware("http")
async def headers(request: Request, call_next):
    if request.method == "POST" and int(request.headers.get("content-length", "0")) > 12_000_000:
        return JSONResponse({"error": "Upload a smaller file."}, status_code=413)
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; object-src 'none'; base-uri 'none'"
    )
    # Only Wickline's own page needs its static-site market connections. Its
    # bundled meta policy restricts page scripts, workers and WebSocket venues.
    if request.url.path in ("/wickline/", "/wickline/index.html"):
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; worker-src 'self'; "
            "style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
            "connect-src 'self' https: wss: http://localhost:* http://127.0.0.1:*; "
            "object-src 'none'; base-uri 'none'; form-action 'self'"
        )
    elif request.url.path == "/wickline/js/script-worker.js":
        # Upstream's isolated JS strategy worker. No outbound network access.
        response.headers["Content-Security-Policy"] = "default-src 'none'; script-src 'self' 'unsafe-eval'"
    elif request.url.path.startswith("/wickline/") and request.url.path.endswith(".mjs"):
        response.headers["Content-Type"] = "text/javascript"
    response.headers["Cache-Control"] = "no-store"
    return response


@app.exception_handler(RequestValidationError)
async def invalid(_, exc):
    err = exc.errors()[0]
    name = str(err["loc"][-1]).replace("_", " ").title()
    return JSONResponse(
        {
            "error": (name + " · " if name not in ("Body", "Config") else "")
            + err["msg"].replace("Value error, ", "")
        },
        422,
    )


@app.exception_handler(ValueError)
async def bad_value(_, exc):
    return JSONResponse({"error": str(exc)}, 400)


@app.get("/")
@app.get("/backtest")
def page():
    return FileResponse(ROOT / "web" / "index.html")


@app.get("/live")
def live_page():
    return FileResponse(ROOT / "web" / "live.html")


@app.get("/api/live/catalog")
def live_catalog():
    return live_feed.catalog()


@app.get("/api/live/candles")
def live_candles(symbol: str = "NIFTY", interval: str = "5m"):
    try:
        return live_feed.fetch_live_candles(symbol, interval)
    except live_feed.LiveFeedUnavailable as error:
        return JSONResponse({"error": str(error), "data_status": "DISCONNECTED"}, status_code=503)


@app.get("/api/live/backtest")
def live_quick_backtest(
    symbol: str = "NIFTY",
    interval: str = "5m",
    strategy: str = "ema",
    capital: float | None = None,
    snapshot: str | None = None,
):
    return live_feed.quick_backtest(symbol, interval, strategy, capital, snapshot=snapshot)


@app.get("/quant")
def quant_page():
    return FileResponse(ROOT / "web" / "quant.html")


@app.get("/flow")
def tape_page():
    return FileResponse(ROOT / "web" / "flow.html")


def local_tape(request: Request, x_workspace: str = Header(pattern=r"^[a-f0-9]{32}$")):
    if request.client.host not in ("127.0.0.1", "::1") or request.url.hostname not in (
        "127.0.0.1",
        "localhost",
        "::1",
    ):
        raise ValueError("Recordings require a local Strata server. Use replay here.")


@app.get("/api/flow")
def flow_sources():
    return MARKETS


@app.get("/api/flow/read", dependencies=[Depends(local_tape)])
def read_tape(key: int | None = None, offset: int | None = None):
    return recorder.read(key, offset)


@app.post("/api/flow/start", dependencies=[Depends(local_tape)])
def start_tape(config: Start):
    return {"key": recorder.begin(config)}


@app.post("/api/flow/stop/{key}", dependencies=[Depends(local_tape)])
def stop_tape(key: int):
    recorder.halt(key)
    return {"stopping": key}


@app.get("/api/flow/chain/{key}", dependencies=[Depends(local_tape)])
def chain_replay(key: int):
    return recorder.replay(key)


@app.get("/structure")
@app.get("/signals")
def structure_page():
    return FileResponse(ROOT / "web" / "structure.html")


@app.get("/api/structure")
def structure_archive(day: str | None = None):
    return structure.archive(day)


@app.post("/api/structure/kite")
def structure_kite(obj: Session = Depends(session)):
    with obj.lock:
        return structure.kite()


@app.get("/alpha")
def alpha_page():
    return FileResponse(ROOT / "web" / "alpha.html")


@app.get("/api/alpha")
def alpha_options():
    return alpha.catalog()


@app.get("/api/alpha/calendar/{market}")
def alpha_calendar(market: quant.Market):
    return sorted(quant.session_series(market))


@app.post("/api/alpha")
def alpha_run(request: alpha.Experiment, obj: Session = Depends(session)):
    with obj.lock:
        report = alpha.run(request)
        seen = obj.alpha_dates.setdefault(request.market, set())
        report["reused"] = len(seen.intersection(report["test"]["days"]))
        seen.update(research.dates_for(request.market, request.start, request.end))
        return report


@app.post("/api/alpha/forward")
def alpha_forward(config: quant.LabConfig, obj: Session = Depends(session)):
    with obj.lock:
        report = alpha.forward(config)
        days = report["summary"]["days"]
        seen = obj.alpha_dates.setdefault(config.market, set())
        report["reused"] = len(seen.intersection(days))
        seen.update(days)
        return report


@app.get("/research")
def research_page():
    return FileResponse(ROOT / "web" / "research.html")


@app.post("/api/research/optimize")
def optimize(request: research.Search, obj: Session = Depends(session)):
    with obj.lock:
        return research.optimize(request)


@app.post("/api/research/walk")
def walk(request: validation.Walk, obj: Session = Depends(session)):
    with obj.lock:
        return validation.walk(request)


@app.post("/api/research/simulate")
def simulate_risk(request: validation.Simulation, obj: Session = Depends(session)):
    with obj.lock:
        return validation.simulate(request)


@app.post("/api/research/portfolio")
def portfolio(request: research.Portfolio, obj: Session = Depends(session)):
    with obj.lock:
        return research.portfolio(request)


@app.get("/api/quant")
def quant_options():
    return quant.options()


@app.post("/api/quant")
def quant_run(config: quant.LabConfig, obj: Session = Depends(session)):
    with obj.lock:
        return quant.evaluate(config)


@app.post("/api/quant/paper-plan")
def export_plan(request: PlanExport, obj: Session = Depends(session)):
    return request.paper_plan().model_dump(mode="json", exclude_none=True)


@app.get("/monitor")
def monitor_page():
    return FileResponse(ROOT / "web" / "monitor.html")


@app.get("/api/monitor")
def monitor_status(
    request: Request,
    broker: str = "zerodha",
    mode: str = "dry_run",
    obj: Session = Depends(session),
):
    # No browser-supplied database path, account details, secrets or raw broker replies.
    if app.state.monitor_path and (
        not request.client
        or request.client.host not in ("127.0.0.1", "::1")
        or request.url.hostname not in ("localhost", "127.0.0.1", "::1")
        or request.headers.get("sec-fetch-site", "same-origin") != "same-origin"
    ):
        return JSONResponse({"error": "The ledger is available only from this computer."}, 403)
    return dashboard(app.state.monitor_path, broker, mode)


@app.post("/api/monitor/drill")
def monitor_drill(obj: Session = Depends(session)):
    from execution.drill import recovery_drill

    with obj.lock:
        return recovery_drill()


@app.get("/api/rehearsal")
def rehearsal_status(obj: Session = Depends(session)):
    from typing import get_args

    with obj.lock:
        return dict(
            state=obj.rehearsal.snapshot() if obj.rehearsal else None,
            dates={market: sorted(replay_sessions(market)) for market in get_args(quant.Market)},
        )


@app.post("/api/rehearsal")
def start_rehearsal(config: Rehearsal, obj: Session = Depends(session)):
    with obj.lock:
        new = PaperReplay(config)
        if obj.rehearsal:
            obj.rehearsal.db.close()
        obj.rehearsal = new
        return new.snapshot()


@app.post("/api/rehearsal/advance")
def advance_rehearsal(command: Advance, obj: Session = Depends(session)):
    with obj.lock:
        if not obj.rehearsal:
            raise ValueError("Load a paper session first.")
        return obj.rehearsal.advance(command)


@app.get("/kraken")
def kraken_replay():
    return FileResponse(ROOT / "web" / "kraken.html")


@app.get("/api/kraken")
def kraken_info():
    return kraken.info()


@app.post("/api/kraken")
def kraken_run(config: kraken.Replay, obj: Session = Depends(session)):
    with obj.lock:
        return kraken.run(config)


@app.post("/api/kraken/refresh")
def kraken_check(obj: Session = Depends(session)):
    with obj.lock:
        try:
            return kraken.refresh()
        except kraken.RefreshUnavailable as error:
            return JSONResponse({"error": str(error), "data_status": "REPLAY"}, status_code=503)


@app.get("/source.zip")
def download():
    buf = io.BytesIO()
    with ZipFile(buf, "w", ZIP_DEFLATED) as z:
        for mask in (
            "app.py",
            "requirements*.txt",
            "README.md",
            "core/*.py",
            "execution/*.py",
            "AUTOMATION.md",
            "tests/*.py",
            "qa/*.py",
            "qa/*.mjs",
            "qa/README.md",
            "web/*",
            "web/intraday/*",
            "vendor/wickline/index.html",
            "vendor/wickline/favicon.svg",
            "vendor/wickline/css/*.css",
            "vendor/wickline/data/*.json",
            "vendor/wickline/js/*.js",
            "vendor/wickline/js/lang/*.js",
            "vendor/wickline/vendor/*.mjs",
            "vendor/wickline/vendor/LICENSE*.txt",
            "data/entries.csv.gz",
            "data/kraken-xau.json.gz",
            "examples/*.csv",
            "LICENSES/*",
        ):
            for path in sorted(ROOT.glob(mask)):
                if path.is_file() and not path.name.startswith("."):
                    z.write(path, "Strata/" + path.relative_to(ROOT).as_posix())
    return Response(
        buf.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="Strata.zip"'},
    )


def run_list(obj):
    return [
        dict(id=k, config=v[0].model_dump(mode="json"), name=v[2], pct=v[3], at=v[4])
        for k, v in reversed(obj.runs.items())
    ]


@app.get("/api/init")
def init(obj: Session = Depends(session)):
    with obj.lock:
        return dict(
            defaults=nifty_data.options_init()["defaults"],
            options=nifty_data.options_init(),
            cash=Settings().model_dump(mode="json"),
            symbols=SYMBOLS,
            ready=availability(),
            cached=(ROOT / "history_cache").exists(),
            runs=run_list(obj),
            csv=csv_info(obj),
        )


@app.get("/api/nifty/example")
def example():
    return FileResponse(
        ROOT / "examples" / "nifty.csv", filename="nifty-example.csv", media_type="text/csv"
    )


@app.get("/api/nifty/contracts")
def contracts(obj: Session = Depends(session)):
    if not availability()["kite"]:
        raise ValueError("Enable Kite locally to load current NFO instruments.")
    return nifty_data.kite_contracts(datetime.now(nifty_data.IST).date())


def csv_info(obj):
    if not obj.rows:
        return None
    r = obj.rows
    if isinstance(r[0], nifty_data.Frame):
        return nifty_data.csv_info(r)
    return dict(
        start=r[0].t[:10],
        end=r[-1].t[:10],
        count=len(r),
        depth=r[0].bid_size is not None,
        flow=all(b.buy is not None for b in r),
    )


class Upload(BaseModel):
    text: str
    nifty: bool = False


@app.post("/api/import")
def load_csv(upload: Upload, obj: Session = Depends(session)):
    with obj.lock:
        obj.rows = nifty_data.parse_csv(upload.text) if upload.nifty else read_csv(upload.text)
        return csv_info(obj)


def load(cfg, obj):
    try:
        return history(cfg, obj.rows)
    except (KeyError, IndexError, TypeError, AttributeError, OverflowError):
        raise ValueError(
            "Unexpected provider data. Check symbol and date range or choose CSV."
        ) from None


def save_run(obj, cfg, rows, name):
    result = simulate(cfg, rows)
    key = uuid4().hex
    obj.runs[key] = (cfg, rows, name, result["stats"]["pct"], datetime.now(UTC).isoformat())
    while len(obj.runs) > 8:
        obj.runs.popitem(last=False)
    return JSONResponse(dict(**result, id=key, name=name, runs=run_list(obj), csv=csv_info(obj)))


@app.post("/api/backtest")
def run(cfg: Settings, obj: Session = Depends(session)):
    with obj.lock:
        rows, name = load(cfg, obj)
        return save_run(obj, cfg, rows, name)


def get_run(obj, key):
    if key not in obj.runs:
        raise ValueError("Run expired. Run the backtest again.")
    return obj.runs[key][:3]


@app.get("/api/run/{key}/wickline")
def wickline_run(key: str, obj: Session = Depends(session)):
    """Chart a frozen run without restoring it or replacing the current CSV."""
    with obj.lock:
        cfg, rows, name = get_run(obj, key)
        if cfg.interval == "tick":
            raise ValueError("Wickline needs time-based bars. Select a candle interval in Strata.")
        if cfg.market == "NIFTY" and any(r.opening is None or r.high is None for r in rows):
            raise ValueError("Wickline needs index_open, index_high and index_low for NIFTY candles.")
        result = simulate(cfg, rows)
        return dict(
            symbol=cfg.symbol,
            market=cfg.market,
            interval=cfg.interval,
            strategy=cfg.strategy,
            source=name,
            offset=19800 if cfg.market == "NIFTY" else 0,
            bars=[
                [point[0], *point[4:8], getattr(row, "volume", None)]
                for point, row in zip(result["curve"], rows, strict=True)
            ],
            fills=[e for e in result["events"] if e["side"] in ("Buy", "Sell")],
        )


@app.get("/api/run/{key}")
def read_run(key: str, obj: Session = Depends(session)):
    with obj.lock:
        cfg, rows, name = get_run(obj, key)
        if cfg.source == "csv":
            obj.rows = rows
        return JSONResponse(
            dict(**simulate(cfg, rows), id=key, name=name, runs=run_list(obj), csv=csv_info(obj))
        )


def candidate(cfg, strategy):
    # Revalidate strategy-specific constraints, keeping all other run inputs frozen.
    return Settings.model_validate({**cfg.model_dump(), "strategy": strategy})


@app.get("/api/run/{key}/compare")
def compare(key: str, obj: Session = Depends(session)):
    with obj.lock:
        cfg, rows, _ = get_run(obj, key)
    # Only keep compact summaries. The frozen observations can reproduce a selected result.
    results = []
    for strategy in PRICE_STRATEGIES:
        if strategy == "orb" and cfg.market != "NIFTY":
            continue
        try:
            result = simulate(candidate(cfg, strategy), rows)
        except ValueError as exc:
            results.append(dict(strategy=strategy, error=str(exc).splitlines()[0]))
            continue
        if result.get("has_fill_window") is False:
            results.append(
                dict(
                    strategy=strategy,
                    error="No time to fill after warm-up. Use a shorter lookback or a longer session.",
                )
            )
            continue
        equity = result["curve"]
        points = [equity[round(i * (len(equity) - 1) / 47)][1] for i in range(48)]
        results.append(
            dict(
                strategy=strategy,
                stats=result["stats"],
                trades=len(result["trades"]),
                skipped=sum(e["side"] == "Skip" for e in result["events"]),
                halted=result["halted"],
                points=points,
            )
        )
    return dict(results=results, run_id=key)


@app.post("/api/run/{key}/strategy/{strategy}")
def apply_strategy(key: str, strategy: PriceStrategy, obj: Session = Depends(session)):
    with obj.lock:
        cfg, rows, name = get_run(obj, key)
        if cfg.source == "csv":
            obj.rows = rows
        return save_run(obj, candidate(cfg, strategy), rows, name)


if __name__ == "__main__":
    import uvicorn

    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=3000)
    parser.add_argument(
        "--monitor-db", type=Path, help="Read an existing local ledger on loopback only"
    )
    options = parser.parse_args()
    if options.monitor_db:
        if options.host not in ("127.0.0.1", "::1", "localhost"):
            parser.error("--monitor-db requires a loopback server")
        app.state.monitor_path = options.monitor_db.resolve()
    uvicorn.run(app, host=options.host, port=options.port, access_log=False)
