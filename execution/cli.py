"""CLI runner for Strata automated execution, ledger inspection, and dry-run demos."""

import argparse
import csv
import json
import os
import time
from datetime import UTC, date, datetime
from pathlib import Path

from core.quant import history, premiums
from core.walkforward import (
    audit_nifty,
    option_path,
    resolve_sl_tp_directional,
    resolve_sl_tp_long,
    spot_gold_sessions,
)

from .brokers import VantageMT5Adapter, ZerodhaKiteAdapter, build_kite_option_symbol
from .engine import ExecutionEngine, signal_from_bars
from .kite_auth import (
    check_session,
    exchange_request_token,
    list_nifty_expiries,
    load_local_env,
    login_url,
    resolve_nifty_option,
)
from .ledger import TradeLedger
from .models import ExecutionMode, OrderRequest, RiskLimits
from .safety import alert_snapshot, changes, monitor_matches, preflight

LIVE_CONFIRM_TOKEN = "I_UNDERSTAND_LIVE_RISK"
DEFAULT_DB = Path("data/strata_ledger.sqlite3")


def _env_readiness() -> dict:
    return {
        "zerodha_api_key_set": bool(os.getenv("KITE_API_KEY")),
        "zerodha_access_token_set": bool(os.getenv("KITE_ACCESS_TOKEN")),
        "zerodha_static_ip_confirmed": os.getenv("KITE_STATIC_IP_CONFIRMED") == "1",
        "mt5_enabled": os.getenv("ENABLE_MT5") == "1",
    }


def cmd_status(args) -> int:
    ledger = TradeLedger(args.db)
    try:
        out = {
            "ledger": ledger.summary(),
            "open_positions": [p.__dict__ for p in ledger.list_open_positions()],
            "recent_orders": ledger.recent_orders(10),
            "env": _env_readiness(),
        }
        print(json.dumps(out, indent=2))
    finally:
        ledger.close()
    return 0


def cmd_kill(args) -> int:
    ledger = TradeLedger(args.db)
    try:
        ledger.trigger_kill_switch(args.reason)
        print(f"Kill switch activated: {args.reason}")
    finally:
        ledger.close()
    return 0


def cmd_reset_kill(args) -> int:
    ledger = TradeLedger(args.db)
    try:
        ledger.reset_kill_switch()
        print("Kill switch reset.")
    finally:
        ledger.close()
    return 0


def cmd_demo_run(args) -> int:
    """Replay one real archived NIFTY and/or XAUUSD session end-to-end in DRY-RUN mode."""
    ledger = TradeLedger(args.db)
    try:
        # 1. NIFTY: sweep+fvg+bos (2/3), SL -30%, no TP cap, 15:15 exit
        nifty_limits = RiskLimits(max_daily_loss=10000.0, max_order_qty=195.0, max_open_positions=1)
        nifty_engine = ExecutionEngine(ledger, limits=nifty_limits, mode=ExecutionMode.DRY_RUN)
        nifty_series = history()["NIFTY"]
        prem = premiums()

        target_nifty = None
        for d in sorted(nifty_series, reverse=True):
            if args.date and d != args.date:
                continue
            bars, _ = nifty_series[d]
            hit = signal_from_bars(
                bars, "NIFTY", ["sweep", "fvg", "bos"], 2, day=date.fromisoformat(d), replay=True
            )
            if hit:
                i, sign, _ = hit
                entry_hm = bars[i + 1].t[11:16]
                side = "CE" if sign > 0 else "PE"
                q = prem.get((d, entry_hm, side, False))
                if not q or not q["in_open"]:
                    continue
                seq, problem = option_path(d, entry_hm, side, q)
                if not problem:
                    target_nifty = (d, side, q, seq)
                    break

        if target_nifty:
            d, side, q, seq = target_nifty
            symbol = build_kite_option_symbol(q["expiry"], int(q["strike"]), side)
            raw_entry = float(q["in_open"])
            qty = float(q["lot"])
            req = OrderRequest(
                broker="zerodha",
                symbol=symbol,
                side="BUY",
                quantity=qty,
                strategy_id="nifty_sweep_fvg_bos_2of3",
                idempotency_key=f"demo:nifty:{d}:{symbol}",
                order_type="MARKET",
                market_protection_pct=1.0,
                reference_price=raw_entry,
                sl_pct=30.0,
                tp_pct=None,
                exchange="NFO",
            )
            res = nifty_engine.submit_entry(req, trade_date=d)
            print(f"[NIFTY {d}] ENTRY -> accepted={res.accepted} {res.message}")
            if res.accepted:
                exit_hm, raw_exit, reason = resolve_sl_tp_long(
                    seq, res.fill_price, sl_pct=30.0, tp_pct=None
                )
                pos = ledger.list_open_positions("zerodha", ExecutionMode.DRY_RUN)[-1]
                cres = nifty_engine.close_position(pos, raw_exit, reason, trade_date=d)
                print(
                    f"[NIFTY {d}] EXIT ({reason} @ {exit_hm}) -> accepted={cres.accepted} {cres.message}"
                )
        else:
            print("[NIFTY] No eligible archived demo session found.")

        # 2. XAUUSD: channel (1/1), SL 30 bps / TP 60 bps, 15:15 exit
        gold_limits = RiskLimits(max_daily_loss=500.0, max_order_qty=2.0, max_open_positions=1)
        gold_engine = ExecutionEngine(ledger, limits=gold_limits, mode=ExecutionMode.DRY_RUN)
        gold_series = spot_gold_sessions()
        target_gold = None
        for d in sorted(gold_series, reverse=True):
            if args.date and d != args.date:
                continue
            bars = gold_series[d]
            hit = signal_from_bars(
                bars, "XAUUSD", ["channel"], 1, day=date.fromisoformat(d), replay=True
            )
            if hit:
                target_gold = (d, bars, hit)
                break
        if target_gold:
            d, bars, (i, sign, _) = target_gold
            entry_idx = i + 1
            raw_entry = bars[entry_idx].open
            side = "BUY" if sign > 0 else "SELL"
            req = OrderRequest(
                broker="vantage_mt5",
                symbol="XAUUSD",
                side=side,
                quantity=0.01,
                contract_size=100.0,
                strategy_id="xauusd_channel_sl30_tp60",
                idempotency_key=f"demo:xauusd:{d}:{side}",
                order_type="MARKET",
                reference_price=raw_entry,
                sl_bps=30.0,
                tp_bps=60.0,
                exchange="MT5",
            )
            res = gold_engine.submit_entry(req, trade_date=d)
            print(f"[XAUUSD {d}] ENTRY -> accepted={res.accepted} {res.message}")
            if res.accepted:
                seq = [(b.t[11:16], b.open, b.high, b.low) for b in bars[entry_idx:]]
                exit_hm, raw_exit, reason = resolve_sl_tp_directional(
                    seq, sign, res.fill_price, 30.0, 60.0
                )
                pos = ledger.list_open_positions("vantage_mt5", ExecutionMode.DRY_RUN)[-1]
                cres = gold_engine.close_position(pos, raw_exit, reason, trade_date=d)
                print(
                    f"[XAUUSD {d}] EXIT ({reason} @ {exit_hm}) -> accepted={cres.accepted} {cres.message}"
                )

        print("\n=== LEDGER SUMMARY ===")
        print(json.dumps(ledger.summary(), indent=2))
    finally:
        ledger.close()
    return 0


def cmd_fetch_mt5(args) -> int:
    adapter = VantageMT5Adapter()
    bars = adapter.fetch_bars(args.symbol, timeframe=args.timeframe, count=args.count)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["timestamp", "open", "high", "low", "close", "volume"])
        w.writeheader()
        w.writerows(bars)
    print(f"Saved {len(bars)} {args.timeframe} bars for {args.symbol} -> {out}")
    return 0


def cmd_preflight(args):
    status = preflight(
        args.db, args.broker, "live" if args.mode == "live" else "dry_run", args.probe
    )
    print(json.dumps(status, indent=2))
    return {"Clear": 0, "Review": 2, "Blocked": 1}[status["status"]]


def cmd_alerts(args):
    mode = "live" if args.mode == "live" else "dry_run"
    previous = None
    try:
        while True:
            snapshot = alert_snapshot(args.db, args.broker, mode)
            event = changes(previous, snapshot)
            if event:
                print(json.dumps(event), flush=True)
            if not args.watch:
                return {"Clear": 0, "Review": 2, "Blocked": 1}[snapshot["status"]]
            previous = snapshot
            time.sleep(3)
    except KeyboardInterrupt:
        return 0


def cmd_drill(args):
    from .drill import recovery_drill

    print(json.dumps(recovery_drill(), indent=2))
    return 0


def cmd_forward_report(args):
    from .dashboard import dashboard

    # Never instruct a monitor or request broker access.
    print(json.dumps(dashboard(args.db, args.broker, "dry_run"), indent=2))
    return 0


def cmd_audit_nifty(args):
    print(json.dumps(audit_nifty(args.by_month), indent=2))
    return 0


def cmd_validate_plan(args):
    """Validate without contacting a terminal, opening an account or creating a ledger."""
    from .strategy import Plan, Strategy

    plan = Plan.model_validate_json(Path(args.plan).read_text(encoding="utf-8"))
    broker = "zerodha" if plan.market == "NIFTY" else "vantage_mt5"
    Strategy(plan, broker)
    print(json.dumps(dict(broker=broker, plan=plan.model_dump(mode="json")), indent=2))
    return 0


def cmd_monitor(args):
    from .monitor import Monitor
    from .strategy import Plan, Strategy

    if args.live and args.confirm_live != LIVE_CONFIRM_TOKEN:
        raise SystemExit("Missing explicit live confirmation.")
    if args.live and args.paper_quotes:
        raise SystemExit("A live monitor cannot use offline prices.")
    if args.plan and (args.paper_quotes or args.once):
        raise SystemExit("Automated entries require a continuous monitor with broker quotes.")
    if args.live and (args.max_qty is None or args.max_daily_loss is None):
        raise SystemExit("Explicit live size and loss limits are required.")
    limits = RiskLimits(
        max_daily_loss=args.max_daily_loss if args.max_daily_loss is not None else 10000,
        max_order_qty=args.max_qty if args.max_qty is not None else 195,
        max_open_positions=args.max_positions,
    )
    mode = ExecutionMode.LIVE if args.live else ExecutionMode.DRY_RUN
    plan = (
        Strategy(Plan.model_validate_json(Path(args.plan).read_text()), args.broker)
        if args.plan
        else None
    )

    if plan and args.live and plan.plan.paper_only:
        raise SystemExit("Paper-only plan. No live orders are permitted.")

    def paper(symbol):
        return float(json.loads(Path(args.paper_quotes).read_text())[symbol])

    ledger = TradeLedger(args.db)
    try:
        adapters = {"zerodha": ZerodhaKiteAdapter(), "vantage_mt5": VantageMT5Adapter()}
        engine = ExecutionEngine(ledger, adapters, limits, mode)
        runner = Monitor(
            engine, args.broker, paper_quotes=paper if args.paper_quotes else None, plan=plan
        )
        return runner.run(args.interval, args.once)
    except KeyboardInterrupt:
        print("Monitor stopped. Check outstanding exposure directly with the broker.")
        return 130
    finally:
        ledger.close()


def cmd_place_order(args) -> int:
    mode = ExecutionMode.LIVE if args.live else ExecutionMode.DRY_RUN
    if mode == ExecutionMode.LIVE and args.confirm_live != LIVE_CONFIRM_TOKEN:
        raise SystemExit(f"Refusing live execution without --confirm-live {LIVE_CONFIRM_TOKEN}")
    if args.broker == "vantage_mt5" and not args.live and not args.contract_size:
        raise SystemExit("Specify --contract-size for the USD-quoted paper instrument.")
    ledger = TradeLedger(args.db)
    try:
        if args.live:
            try:
                heartbeat = json.loads(ledger.state("watch:live:" + args.broker) or "{}")
            except ValueError:
                heartbeat = {}
            if not monitor_matches(
                heartbeat, datetime.now(UTC), args.max_daily_loss, args.max_qty, args.max_positions
            ):
                raise SystemExit(
                    "Start a healthy, matching live monitor for this broker and ledger first."
                )
        adapters = {"zerodha": ZerodhaKiteAdapter(), "vantage_mt5": VantageMT5Adapter()}
        limits = RiskLimits(
            max_daily_loss=args.max_daily_loss,
            max_order_qty=args.max_qty,
            max_open_positions=args.max_positions,
        )
        engine = ExecutionEngine(ledger, adapters=adapters, limits=limits, mode=mode)
        req = OrderRequest(
            broker=args.broker,
            symbol=args.symbol,
            side=args.side.upper(),
            quantity=args.qty,
            contract_size=args.contract_size if args.contract_size is not None else 1,
            strategy_id=args.strategy,
            idempotency_key=args.idempotency_key,
            order_type=args.order_type.upper(),
            price=args.price,
            reference_price=args.price,
            sl_pct=args.sl_pct,
            tp_pct=args.tp_pct,
            sl_bps=args.sl_bps,
            tp_bps=args.tp_bps,
            market_protection_pct=args.market_protection_pct,
            exchange="NFO" if args.broker == "zerodha" else "MT5",
        )
        res = engine.submit_entry(req)
        print(json.dumps(res.__dict__, indent=2))
        return 0 if res.accepted else 1
    finally:
        ledger.close()


def cmd_kite_login(args) -> int:
    """Interactive daily Kite session login using masked prompts (writes only to .gitignored .env if requested)."""
    import getpass
    import urllib.parse

    api_key = (os.getenv("KITE_API_KEY") or input("Kite API key (from developers.kite.trade -> My Apps): ")).strip().strip('"').strip("'")
    if not api_key:
        raise SystemExit("API key is required.")
    print("\n1. Open this URL in your browser and log in to Zerodha:")
    print(f"   {login_url(api_key)}")
    print("2. Copy the `request_token` (or the ENTIRE redirect URL) from your browser address bar.\n")
    raw_token = getpass.getpass("request_token or full redirect URL (hidden): ").strip().strip('"').strip("'")
    if "request_token=" in raw_token:
        parsed = urllib.parse.urlparse(raw_token)
        qs = urllib.parse.parse_qs(parsed.query)
        request_token = (qs.get("request_token") or [""])[0].strip()
    else:
        request_token = raw_token.split("&", 1)[0].strip()
    api_secret = getpass.getpass("Kite API secret (hidden): ").strip().strip('"').strip("'")
    if not request_token or not api_secret:
        raise SystemExit("Both request_token and api_secret are required.")
    print(
        f"Checking token exchange (lengths only — api_key={len(api_key)}, "
        f"request_token={len(request_token)}, api_secret={len(api_secret)})..."
    )
    data = exchange_request_token(api_key, api_secret, request_token)
    access_token = data["access_token"]
    print(f"Authenticated cleanly. Login time: {data.get('login_time')}")
    if args.save_env:
        env_path = Path(args.save_env)
        existing = {}
        if env_path.is_file():
            for raw in env_path.read_text(encoding="utf-8").splitlines():
                if "=" in raw and not raw.lstrip().startswith("#"):
                    k, v = raw.split("=", 1)
                    existing[k.strip()] = v.strip()
        existing["KITE_API_KEY"] = api_key
        existing["KITE_ACCESS_TOKEN"] = access_token
        content = "\n".join(f"{k}={v}" for k, v in existing.items()) + "\n"
        env_path.write_text(content, encoding="utf-8")
        print(f"Saved KITE_API_KEY and KITE_ACCESS_TOKEN to {env_path} (.gitignored).")
    else:
        print(
            "Set in your current PowerShell session using masked Read-Host (do not paste in chat)."
        )
    return 0


def cmd_kite_check(args) -> int:
    api_key = os.getenv("KITE_API_KEY", "")
    access_token = os.getenv("KITE_ACCESS_TOKEN", "")
    info = check_session(api_key, access_token)
    info["static_ip_confirmed"] = os.getenv("KITE_STATIC_IP_CONFIRMED") == "1"
    print(json.dumps(info, indent=2))
    return 0


def cmd_kite_resolve(args) -> int:
    if args.list_expiries:
        print(json.dumps(list_nifty_expiries()[:12], indent=2))
        return 0
    if not args.expiry or args.strike is None or not args.side:
        raise SystemExit("Provide --expiry, --strike, and --side (or --list-expiries).")
    contract = resolve_nifty_option(args.expiry, args.strike, args.side)
    print(json.dumps(contract, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Strata execution engine CLI (dry-run by default)")
    p.add_argument("--db", default=str(DEFAULT_DB), help="Path to SQLite trade ledger DB")
    sub = p.add_subparsers(dest="command", required=True)

    sub.add_parser("status", help="Show ledger summary, open positions, and env readiness")

    pkill = sub.add_parser("kill", help="Activate persistent kill switch")
    pkill.add_argument("--reason", default="Manual kill switch triggered via CLI")

    sub.add_parser("kite-check", help="Verify live Zerodha Kite session & margin (read-only)")

    pkl = sub.add_parser(
        "kite-login", help="Exchange daily Kite request_token using masked prompts"
    )
    pkl.add_argument(
        "--save-env", default=".env", help="Path to .gitignored .env file (empty to skip)"
    )

    pkr = sub.add_parser(
        "kite-resolve", help="Look up official NIFTY option symbol from public NFO master"
    )
    pkr.add_argument("--list-expiries", action="store_true")
    pkr.add_argument("--expiry", default=None, help="YYYY-MM-DD")
    pkr.add_argument("--strike", type=float, default=None)
    pkr.add_argument("--side", default=None, choices=["CE", "PE"])

    sub.add_parser("reset-kill", help="Clear persistent kill switch")

    pdemo = sub.add_parser("demo-run", help="Run dry-run NIFTY & XAUUSD replay into SQLite ledger")
    pdemo.add_argument("--date", default=None, help="Optional YYYY-MM-DD session date")

    pfetch = sub.add_parser("fetch-mt5", help="Fetch 24-hour bars from Vantage MT5 to CSV")
    pfetch.add_argument("--symbol", required=True)
    pfetch.add_argument("--timeframe", default="M5", choices=["M1", "M5", "M15", "H1"])
    pfetch.add_argument("--count", type=int, default=5000)
    pfetch.add_argument("--out", required=True)

    alerts = sub.add_parser("alerts", help="Print active local risk alerts as JSON lines")
    alerts.add_argument("--broker", choices=["zerodha", "vantage_mt5"], required=True)
    alerts.add_argument("--mode", choices=["paper", "live"], default="paper")
    alerts.add_argument(
        "--watch", action="store_true", help="Stay open and report changes every three seconds"
    )
    safety = sub.add_parser(
        "preflight",
        help="Check local controls and optionally verify broker access without placing orders",
    )
    safety.add_argument("--broker", choices=["zerodha", "vantage_mt5"], required=True)
    safety.add_argument("--mode", choices=["paper", "live"], default="paper")
    safety.add_argument(
        "--probe",
        action="store_true",
        help="Read the pinned broker account, open positions and working orders",
    )
    sub.add_parser(
        "recovery-drill", help="Run a disposable paper recovery exercise without broker access"
    )
    report = sub.add_parser(
        "forward-report", help="Read paper fills and daily results without broker access"
    )
    report.add_argument("--broker", choices=["zerodha", "vantage_mt5"], required=True)
    audit = sub.add_parser("audit-nifty", help="Check nearest-expiry five-minute archive coverage")
    audit.add_argument("--by-month", action="store_true")
    check = sub.add_parser("validate-plan", help="Check a plan locally without broker access")
    check.add_argument("--plan", required=True)
    watch = sub.add_parser(
        "monitor", help="Reconcile, manage exits and optionally follow a strategy plan"
    )
    watch.add_argument("--broker", choices=["zerodha", "vantage_mt5"], required=True)
    watch.add_argument("--plan", help="Explicit strategy plan JSON file, enables entries")
    watch.add_argument("--paper-quotes", help="Offline symbol-to-price JSON for dry runs")
    watch.add_argument("--interval", type=float, default=3)
    watch.add_argument("--once", action="store_true")
    watch.add_argument("--max-qty", type=float)
    watch.add_argument("--max-daily-loss", type=float)
    watch.add_argument("--max-positions", type=int, default=2)
    watch.add_argument("--live", action="store_true")
    watch.add_argument("--confirm-live", default="")

    pord = sub.add_parser("order", help="Submit a single order (dry-run unless --live confirmed)")
    pord.add_argument("--broker", required=True, choices=["zerodha", "vantage_mt5"])
    pord.add_argument("--symbol", required=True)
    pord.add_argument("--side", required=True, choices=["BUY", "SELL"])
    pord.add_argument("--qty", type=float, required=True)
    pord.add_argument("--contract-size", type=float, help="Paper underlying units per lot")
    pord.add_argument("--strategy", required=True)
    pord.add_argument("--idempotency-key", required=True)
    pord.add_argument("--order-type", default="LIMIT", choices=["LIMIT", "MARKET"])
    pord.add_argument("--price", type=float, default=None)
    pord.add_argument("--sl-pct", type=float, default=None)
    pord.add_argument("--tp-pct", type=float, default=None)
    pord.add_argument("--sl-bps", type=float, default=None)
    pord.add_argument("--tp-bps", type=float, default=None)
    pord.add_argument("--market-protection-pct", type=float, default=None)
    pord.add_argument("--max-daily-loss", type=float, default=10000.0)
    pord.add_argument("--max-qty", type=float, default=195.0)
    pord.add_argument("--max-positions", type=int, default=2)
    pord.add_argument("--live", action="store_true")
    pord.add_argument("--confirm-live", default="")

    return p


def main(argv=None) -> int:
    load_local_env(".env")
    args = build_parser().parse_args(argv)
    dispatch = {
        "status": cmd_status,
        "kill": cmd_kill,
        "reset-kill": cmd_reset_kill,
        "demo-run": cmd_demo_run,
        "fetch-mt5": cmd_fetch_mt5,
        "order": cmd_place_order,
        "monitor": cmd_monitor,
        "validate-plan": cmd_validate_plan,
        "audit-nifty": cmd_audit_nifty,
        "forward-report": cmd_forward_report,
        "preflight": cmd_preflight,
        "alerts": cmd_alerts,
        "recovery-drill": cmd_drill,
        "kite-login": cmd_kite_login,
        "kite-check": cmd_kite_check,
        "kite-resolve": cmd_kite_resolve,
    }
    return dispatch[args.command](args)


if __name__ == "__main__":
    raise SystemExit(main())
