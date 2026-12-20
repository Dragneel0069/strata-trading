"""Pre-trade risk checks, SEBI compliance guards, and sliding-window rate limiter."""

import os
import threading
import time
from collections import deque
from dataclasses import dataclass

from .ledger import TradeLedger
from .models import ExecutionMode, OrderRequest, RiskLimits


@dataclass(frozen=True)
class RiskDecision:
    allowed: bool
    reason: str = ""


class SlidingWindowRateLimiter:
    """Enforces max_per_sec orders within a rolling 1.0-second window."""

    def __init__(self, max_per_sec: int, clock=time.monotonic):
        self.max_per_sec = max_per_sec
        self.clock = clock
        self._hits: deque[float] = deque()
        self._lock = threading.Lock()

    def allow(self) -> bool:
        with self._lock:
            now = self.clock()
            while self._hits and now - self._hits[0] >= 1.0:
                self._hits.popleft()
            if len(self._hits) >= self.max_per_sec:
                return False
            self._hits.append(now)
            return True


class RiskGuard:
    def __init__(
        self,
        ledger: TradeLedger,
        limits: RiskLimits | None = None,
        clock=time.monotonic,
    ):
        self.ledger = ledger
        self.limits = limits or RiskLimits()
        self.rate_limiter = SlidingWindowRateLimiter(self.limits.max_orders_per_sec, clock=clock)

    def check_entry(
        self,
        req: OrderRequest,
        mode: ExecutionMode,
        trade_date: str | None = None,
    ) -> RiskDecision:
        if self.ledger.has_idempotency_key(req.idempotency_key):
            return RiskDecision(False, f"Duplicate idempotency key: {req.idempotency_key}")

        ks = self.ledger.kill_switch_reason()
        if ks:
            return RiskDecision(False, f"Kill switch active: {ks}")

        if req.quantity <= 0 or req.quantity > self.limits.max_order_qty:
            return RiskDecision(
                False,
                f"Order quantity {req.quantity} exceeds allowed range (0, {self.limits.max_order_qty}].",
            )

        daily_pnl = self.ledger.daily_realized_pnl(req.broker, trade_date)
        if daily_pnl <= -abs(self.limits.max_daily_loss):
            reason = f"Daily loss limit reached on {req.broker}: {daily_pnl:.2f} <= -{self.limits.max_daily_loss:.2f}"
            self.ledger.trigger_kill_switch(reason)
            return RiskDecision(False, reason)

        open_count = len(self.ledger.list_open_positions(req.broker))
        if open_count >= self.limits.max_open_positions:
            return RiskDecision(
                False,
                f"Max open positions reached on {req.broker}: {open_count} >= {self.limits.max_open_positions}",
            )

        daily_orders = self.ledger.daily_order_count(req.broker, trade_date)
        if daily_orders >= self.limits.max_orders_per_day:
            return RiskDecision(
                False,
                f"Max daily orders reached on {req.broker}: {daily_orders} >= {self.limits.max_orders_per_day}",
            )

        # SEBI retail algo rules (April 2026): no unprotected MARKET/SL-M orders,
        # and static IP required for live Zerodha order endpoints.
        if req.broker == "zerodha":
            if (
                self.limits.require_market_protection
                and req.order_type.upper() in ("MARKET", "SL-M")
                and not (req.market_protection_pct and req.market_protection_pct > 0)
            ):
                return RiskDecision(
                    False,
                    "Zerodha requires market_protection_pct > 0 or LIMIT order under SEBI rules.",
                )
            if (
                mode == ExecutionMode.LIVE
                and self.limits.require_static_ip_env
                and os.getenv("KITE_STATIC_IP_CONFIRMED") != "1"
            ):
                return RiskDecision(
                    False,
                    "Live Zerodha orders blocked: set KITE_STATIC_IP_CONFIRMED=1 after whitelisting your static IP.",
                )

        if not self.rate_limiter.allow():
            return RiskDecision(
                False,
                f"Rate limit exceeded ({self.limits.max_orders_per_sec} orders/sec).",
            )

        return RiskDecision(True, "ok")

    def check_exit(self, req: OrderRequest) -> RiskDecision:
        """Exits bypass daily-loss / max-position blocks so open risk can always be closed."""
        if self.ledger.has_idempotency_key(req.idempotency_key):
            return RiskDecision(False, f"Duplicate idempotency key: {req.idempotency_key}")
        if req.broker == "zerodha" and (
            self.limits.require_market_protection
            and req.order_type.upper() in ("MARKET", "SL-M")
            and not (req.market_protection_pct and req.market_protection_pct > 0)
        ):
            return RiskDecision(
                False,
                "Zerodha exit requires market_protection_pct > 0 or LIMIT order.",
            )
        if not self.rate_limiter.allow():
            return RiskDecision(
                False,
                f"Rate limit exceeded ({self.limits.max_orders_per_sec} orders/sec).",
            )
        return RiskDecision(True, "ok")
