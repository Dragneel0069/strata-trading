"""Shared, non-trading diagnostics. No credentials or raw provider responses in reports."""

import math
import os
from datetime import UTC, datetime

from .ledger import IST

ENTRY_SECONDS = 20
STALE_SECONDS = 30


def positive(value):
    return type(value) in (int, float) and math.isfinite(value) and value > 0


def heartbeat_age(heartbeat, now):
    try:
        stamp = datetime.fromisoformat(heartbeat["stamp"])
        if stamp.tzinfo is None:
            return None
        return (now - stamp).total_seconds()
    except (TypeError, KeyError, ValueError, OverflowError):
        return None


def monitor_matches(hb, now, max_loss, max_qty, max_positions):
    """The manual live order check is intentionally stricter than the status display."""
    age = heartbeat_age(hb, now)
    return (
        age is not None
        and 0 <= age <= ENTRY_SECONDS
        and hb.get("ok") is True
        and not hb.get("issues")
        and all(
            positive(x)
            for x in (
                max_loss,
                max_qty,
                max_positions,
                hb.get("max_loss"),
                hb.get("max_qty"),
                hb.get("max_positions"),
            )
        )
        and hb["max_loss"] == max_loss
        and max_qty <= hb["max_qty"]
        and max_positions <= hb["max_positions"]
    )


def check(code, label, level, reason, action=""):
    return dict(code=code, label=label, level=level, reason=reason, action=action)


def overall(items):
    return next(
        (level for level in ("Blocked", "Review") if any(i["level"] == level for i in items)),
        "Clear",
    )


def assess(data, now, age):
    """Evaluate one atomic ledger snapshot. Never treat a missing mark as zero exposure."""
    checks = []

    def add(*args):
        checks.append(check(*args))

    live = data["mode"] == "live"
    current = now.astimezone(IST)
    hm = current.strftime("%H:%M")
    currency = data["currency"]
    if data["health"] != "Healthy":
        add(
            "watch",
            "Monitor",
            "Blocked",
            data["health"] + " · no reliable heartbeat.",
            "Inspect the CLI and confirm positions at the broker before restarting.",
        )
    elif live and (age is None or not 0 <= age <= ENTRY_SECONDS):
        add(
            "watch",
            "Monitor",
            "Blocked",
            "Heartbeat exceeds the 20-second live entry limit.",
            "Wait for a fresh successful poll before submitting a new order.",
        )
    else:
        add("watch", "Monitor", "Pass", "Latest poll succeeded.")
    if data["halted"] or (live and data["legacy"]):
        add(
            "halt",
            "Entry protection",
            "Blocked",
            "Legacy records require audit." if live and data["legacy"] else "Kill switch active.",
            "Verify fills and exposure at the broker. Keep the halt until reconciliation is complete.",
        )
    else:
        add("halt", "Entry protection", "Pass", "No active halt for this mode.")

    pending = len(data["pending"])
    positions = data["positions"]
    overdue = sum(p["trade_date"] < data["day"] or hm >= p["exit_time_ist"] for p in positions)
    missing_stop = sum(not positive(p["sl_price"]) for p in positions)
    if pending:
        add(
            "pending",
            "Settlement",
            "Blocked",
            f"{pending} unresolved order(s).",
            "Verify each order and partial fill. A cancellation request is not a confirmed cancellation. Do not resubmit.",
        )
    else:
        add("pending", "Settlement", "Pass", "No pending orders.")
    if overdue or missing_stop:
        add(
            "exposure",
            "Open positions",
            "Blocked",
            f"{overdue} overdue · {missing_stop} without a stop.",
            "Check the broker’s open quantity and protection immediately. Verify any exit before recovery.",
        )
    elif not positive(data["max_positions"]):
        add(
            "exposure",
            "Open positions",
            "Blocked",
            "Position cap unavailable.",
            "Start a matching monitor and check the configured maximum positions.",
        )
    elif len(positions) >= data["max_positions"]:
        add(
            "exposure",
            "Open positions",
            "Blocked",
            "Position capacity reached.",
            "Wait for confirmed closures before taking more risk.",
        )
    else:
        add(
            "exposure",
            "Open positions",
            "Pass",
            f"{len(positions)} of {data['max_positions']} positions in use.",
        )

    n = data["order_count"]
    max_orders = data["max_orders"]
    if not positive(max_orders) or not positive(data["max_qty"]):
        add(
            "orders",
            "Order limits",
            "Blocked",
            "Incomplete order limits.",
            "Check the monitor version, daily order cap and maximum size.",
        )
    elif n >= max_orders:
        add(
            "orders",
            "Order limits",
            "Blocked",
            f"{n} of {max_orders} orders used.",
            "Wait for the next session. Protective exits remain available.",
        )
    else:
        unit = "units" if data["broker"] == "zerodha" else "lots"
        add(
            "orders",
            "Order limits",
            "Pass",
            f"{n} of {max_orders} today · max {data['max_qty']:g} {unit} per order.",
        )

    cap = data["max_loss"]
    floating = data["floating"] if positions else 0
    net = None if floating is None else round(data["realized"] + floating, 2)
    remaining = None if net is None or not positive(cap) else round(max(0, cap + min(net, 0)), 2)
    if positive(cap) and (data["realized"] <= -cap or remaining == 0):
        add(
            "loss",
            "Daily loss",
            "Blocked",
            "The loss limit has been reached.",
            "Keep entries halted. Verify fills, costs and any remaining exposure at the broker.",
        )
    elif remaining is None:
        add(
            "loss",
            "Daily loss",
            "Blocked",
            "A current mark or daily loss limit is missing.",
            "Restore the quote feed and confirm the loss limit. Unpriced exposure may still move.",
        )
    else:
        low = remaining <= 0.2 * cap
        add(
            "loss",
            "Daily loss",
            "Review" if low else "Pass",
            f"{currency} {remaining:,.2f} of {cap:,.2f} remaining.",
            "At least 80% of the loss budget has been used. Review exposure." if low else "",
        )
    if live:
        if current.weekday() > 4 or not "09:15" <= hm < "15:15":
            add(
                "hours",
                "Intraday window",
                "Blocked",
                "Outside weekday 09:15–15:15 IST.",
                "Wait for the next trading session. Verify holidays and broker availability.",
            )
        else:
            add(
                "hours",
                "Intraday window",
                "Pass",
                "Inside the IST window. Exchange holidays are not checked.",
            )
    if data["plan"] is None:
        add(
            "strategy",
            "Entry plan",
            "Review",
            "No automated entry plan reported.",
            "For automated entries, verify the selected plan and restart the CLI with the intended plan. Exit monitoring can run alone.",
        )
    else:
        add("strategy", "Entry plan", "Pass", "Strategy reported by the monitor.")
    return dict(status=overall(checks), checks=checks, marked=net, remaining=remaining)


def broker_check(broker, mode, probe=False, adapter=None):
    """Only the CLI can explicitly request an account and open-exposure enquiry."""
    if broker == "zerodha":
        required = ["KITE_API_KEY", "KITE_ACCESS_TOKEN"]
        if mode == "live" or probe:
            required.append("KITE_USER_ID")
    elif broker == "vantage_mt5":
        required = ["ENABLE_MT5"]
        if mode == "live" or probe:
            required.extend(["VANTAGE_LOGIN", "VANTAGE_SERVER"])
    else:
        raise ValueError("Unknown broker.")
    missing = [
        k
        for k in required
        if not os.getenv(k, "").strip() or (k == "ENABLE_MT5" and os.getenv(k) != "1")
    ]
    if broker == "zerodha" and mode == "live" and os.getenv("KITE_STATIC_IP_CONFIRMED") != "1":
        missing.append("KITE_STATIC_IP_CONFIRMED")
    if missing:
        return check(
            "broker",
            "Broker access",
            "Blocked",
            "Missing configuration: " + ", ".join(missing),
            "Configure the broker locally. Keep keys and account IDs out of logs and plan files.",
        )
    if not probe:
        return check(
            "broker",
            "Broker access",
            "Review",
            "Local settings present. No broker enquiry made.",
            "Use --probe for read-only account and exposure checks.",
        )
    if adapter is None:
        from .brokers import VantageMT5Adapter, ZerodhaKiteAdapter

        adapter = ZerodhaKiteAdapter() if broker == "zerodha" else VantageMT5Adapter()
    try:
        identity = adapter.account()
        positions = adapter.get_positions()
        working = adapter.working_orders()
        if not identity or identity != adapter.account():
            raise ValueError("Account changed")
        if positions or working:
            return check(
                "broker",
                "Broker access",
                "Review",
                f"Verified account · {len(positions)} position(s) · {len(working)} working order(s).",
                "Compare positions and orders with the live ledger before taking new risk.",
            )
        return check(
            "broker",
            "Broker access",
            "Pass",
            "Verified account. No open exposure returned by the adapter.",
        )
    except Exception:
        return check(
            "broker",
            "Broker access",
            "Blocked",
            "Account or exposure verification failed.",
            "Check the session, expected account, permissions and connection. No orders were sent.",
        )


def preflight(path, broker, mode, probe=False, now=None):
    from .dashboard import dashboard

    now = now or datetime.now(UTC)
    try:
        data = dashboard(path, broker, mode, now)
        checks = list(data["safety"]["checks"])
    except (ValueError, KeyError):
        checks = [
            check(
                "ledger",
                "Local ledger",
                "Blocked",
                "Ledger unavailable.",
                "Select an existing, compatible ledger. This check never creates a database.",
            )
        ]
    checks.append(broker_check(broker, mode, probe))
    return dict(
        broker=broker, mode=mode, as_of=now.isoformat(), status=overall(checks), checks=checks
    )


# Persist only these codes for browser display. Source messages may identify an account.
INCIDENTS = {
    "started": "Monitor started.",
    "healthy": "A successful poll followed an issue. Verify any remaining exposure.",
    "halt": "Entry halt detected. Confirm outstanding exits and cancellations.",
    "issue": "Monitor reported a problem. Inspect the CLI before taking new risk.",
    "quote": "A reliable position mark is missing. Check the price feed.",
    "pending": "Order confirmation outstanding. Check broker status before retrying.",
    "stopped": "Monitor stopped. Orders can remain active at the broker.",
    "restarted": "Monitor resumed after an expired heartbeat. Check for missed events.",
    "entry": "Entry submitted to the execution engine. Check the order status.",
    "exit": "Exit submitted to the execution engine. Check the order status.",
}


def alert_snapshot(path, broker, mode, now=None):
    """A separate reader can still raise an alarm when the execution process dies."""
    from .dashboard import dashboard

    now = now or datetime.now(UTC)
    try:
        data = dashboard(path, broker, mode, now)
        checks = data["safety"]["checks"]
        health = data["health"]
    except (ValueError, KeyError):
        checks = [
            check(
                "ledger",
                "Local ledger",
                "Blocked",
                "Ledger unavailable.",
                "Check the selected file and access. Verify exposure directly at the broker.",
            )
        ]
        health = "Unavailable"
    active = [item for item in checks if item["level"] != "Pass"]
    return dict(
        as_of=now.isoformat(),
        broker=broker,
        mode=mode,
        health=health,
        status=overall(active),
        alerts=active,
    )


def changes(previous, current):
    """Suppress repeated polls and small P&L differences within the same severity band."""

    def state(item):
        return (
            item["code"],
            item["level"],
            None if item["code"] == "loss" and item["level"] == "Review" else item["reason"],
        )

    if (
        previous is not None
        and previous["health"] == current["health"]
        and ([state(i) for i in previous["alerts"]] == [state(i) for i in current["alerts"]])
    ):
        return None
    old = {i["code"] for i in previous["alerts"]} if previous else set()
    new = {i["code"] for i in current["alerts"]}
    # A failed read must never claim that an outstanding incident was resolved.
    cleared = [] if current["health"] == "Unavailable" else sorted(old - new)
    return dict(**current, cleared=cleared)
