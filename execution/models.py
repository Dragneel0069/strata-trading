"""Typed domain models for automated order execution and risk controls."""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from math import isfinite


class ExecutionMode(StrEnum):
    DRY_RUN = "dry_run"
    LIVE = "live"


@dataclass(frozen=True)
class OrderRequest:
    broker: str  # "zerodha" | "vantage_mt5"
    symbol: str  # e.g. "NIFTY26DEC25600CE" or "XAUUSD"
    side: str  # "BUY" | "SELL"
    quantity: float  # option shares (lot * lot_size) for NIFTY, lots for MT5
    strategy_id: str
    idempotency_key: str
    order_type: str = "LIMIT"  # "LIMIT" | "MARKET"
    price: float | None = None
    reference_price: float | None = None
    sl_price: float | None = None
    tp_price: float | None = None
    sl_pct: float | None = None  # e.g. 30.0 for -30% option premium stop
    tp_pct: float | None = None  # e.g. None for uncapped options
    sl_bps: float | None = None  # e.g. 30.0 bps for spot XAUUSD / FX
    tp_bps: float | None = None  # e.g. 60.0 bps for spot XAUUSD / FX
    market_protection_pct: float | None = None  # required on Zerodha for MARKET orders
    exchange: str = "NFO"
    product: str = "MIS"
    exit_time_ist: str = "15:15"
    magic: int = 260101
    tag: str = "strata"
    position_ticket: int | None = None
    contract_size: float = 1.0
    valid_until: str | None = None
    created_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())
    max_spread_pct: float | None = None


@dataclass(frozen=True)
class OrderResult:
    accepted: bool
    status: str  # INTENT, SUBMITTED, PARTIAL, FILLED, CANCELLED, REJECTED, UNKNOWN or ERROR
    order_id: str | None = None
    fill_price: float | None = None
    filled_qty: float = 0.0
    fees: float = 0.0
    message: str = ""
    raw: dict = field(default_factory=dict)
    # Broker reports are cumulative over one order, including partial fills.
    position_ticket: int | None = None
    contract_size: float | None = None
    profit: float | None = None  # actual gross account-currency profit on exits


@dataclass(frozen=True)
class Position:
    position_id: str
    broker: str
    symbol: str
    side: str  # "BUY" | "SELL"
    quantity: float
    entry_price: float
    strategy_id: str
    opened_at: str
    sl_price: float | None = None
    tp_price: float | None = None
    exit_time_ist: str = "15:15"
    status: str = "OPEN"  # "OPEN" | "CLOSED"
    exit_price: float | None = None
    closed_at: str | None = None
    realized_pnl: float = 0.0
    exit_reason: str | None = None
    mode: str = "dry_run"
    trade_date: str = ""
    position_ticket: int | None = None
    contract_size: float = 1.0
    account: str = ""


@dataclass(frozen=True)
class RiskLimits:
    max_daily_loss: float = 10000.0  # currency of the broker (INR for Zerodha, USD for MT5)
    max_open_positions: int = 2
    max_orders_per_day: int = 10
    max_order_qty: float = 195.0  # e.g. 3 NIFTY lots * 65 shares (or small lots for MT5)
    max_orders_per_sec: int = 8  # headroom below SEBI's 10 orders/sec cap
    require_market_protection: bool = True
    require_static_ip_env: bool = True  # gate live Zerodha orders on KITE_STATIC_IP_CONFIRMED=1

    def __post_init__(self):
        for value in (
            self.max_daily_loss,
            self.max_order_qty,
            self.max_open_positions,
            self.max_orders_per_day,
            self.max_orders_per_sec,
        ):
            if not isfinite(value) or value <= 0:
                raise ValueError("Risk limits must be finite and positive.")
