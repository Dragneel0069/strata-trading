"""Broker adapters for Dry-Run, Zerodha Kite Connect v3, and Vantage MetaTrader 5."""

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from abc import ABC, abstractmethod
from datetime import UTC, datetime
from math import floor
from uuid import uuid4

from core.nifty import fill_price as adverse_fill

from .models import OrderRequest, OrderResult

MAX_KITE_SLICES = 10
NIFTY_FREEZE_QTY = 1800


class BrokerAdapter(ABC):
    name: str

    @abstractmethod
    def is_connected(self) -> bool: ...

    @abstractmethod
    def place_order(self, req: OrderRequest) -> OrderResult: ...

    @abstractmethod
    def cancel_order(self, order_id: str) -> OrderResult: ...

    @abstractmethod
    def get_positions(self) -> list[dict]: ...


class DryRunAdapter(BrokerAdapter):
    """Realistic offline fill simulator (never contacts any broker or network)."""

    def __init__(self, name: str = "dry_run", slip_bps: float = 5.0, tick: float = 0.05):
        self.name = name
        self.slip_bps = slip_bps
        self.tick = tick

    def is_connected(self) -> bool:
        return True

    def place_order(self, req: OrderRequest) -> OrderResult:
        ref = req.price if req.price is not None else req.reference_price
        if ref is None or ref <= 0:
            return OrderResult(False, "REJECTED", message="Dry-run requires positive price or reference_price.")
        is_buy = req.side.upper() == "BUY"
        if self.tick > 0:
            px = adverse_fill(ref, is_buy, self.slip_bps, self.tick)
        else:
            mult = 1.0 + (self.slip_bps / 10000.0) * (1 if is_buy else -1)
            px = round(ref * mult, 5)
        oid = f"DRY-{self.name.upper()}-{uuid4().hex[:10]}"
        return OrderResult(
            accepted=True,
            status="FILLED",
            order_id=oid,
            fill_price=px,
            filled_qty=req.quantity,
            fees=0.0,
            message=f"Simulated {req.side} {req.quantity} {req.symbol} @ {px}",
            raw={"simulated": True, "reference": ref, "slip_bps": self.slip_bps},
        )

    def cancel_order(self, order_id: str) -> OrderResult:
        return OrderResult(True, "SUBMITTED", order_id=order_id, message="Simulated cancel.")

    def get_positions(self) -> list[dict]:
        return []


def slice_quantity(qty: int, freeze_qty: int = NIFTY_FREEZE_QTY, max_slices: int = MAX_KITE_SLICES) -> list[int]:
    """Split large NFO orders into <= max_slices chunks respecting freeze quantity."""
    if qty <= 0:
        raise ValueError("Quantity must be positive.")
    if qty <= freeze_qty:
        return [qty]
    slices = []
    remaining = qty
    while remaining > 0:
        chunk = min(remaining, freeze_qty)
        slices.append(chunk)
        remaining -= chunk
    if len(slices) > max_slices:
        raise ValueError(
            f"Order qty {qty} requires {len(slices)} slices (> SEBI cap of {max_slices})."
        )
    return slices


def build_kite_option_symbol(expiry_iso: str, strike: int, side: str, monthly: bool = False) -> str:
    """Format a NIFTY NFO tradingsymbol (weekly: NIFTY{YY}{M}{DD}{STRIKE}{CE/PE}, monthly: NIFTY{YY}{MMM}{STRIKE}{CE/PE})."""
    dt = datetime.fromisoformat(expiry_iso)
    yy = dt.strftime("%y")
    side_u = side.upper()
    if side_u not in ("CE", "PE"):
        raise ValueError("side must be 'CE' or 'PE'")
    if monthly:
        mmm = dt.strftime("%b").upper()
        return f"NIFTY{yy}{mmm}{int(strike)}{side_u}"
    # Kite weekly month codes: 1-9, O (Oct), N (Nov), D (Dec)
    month_code = {10: "O", 11: "N", 12: "D"}.get(dt.month, str(dt.month))
    dd = dt.strftime("%d")
    return f"NIFTY{yy}{month_code}{dd}{int(strike)}{side_u}"


def _default_kite_http(method: str, url: str, headers: dict, data: dict | None = None) -> dict:
    body = urllib.parse.urlencode(data).encode("utf-8") if data is not None else None
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Kite API HTTP {exc.code}: {detail}") from exc


class ZerodhaKiteAdapter(BrokerAdapter):
    """Kite Connect REST API v3 adapter (requires whitelisted static IP for live orders)."""

    name = "zerodha"
    BASE_URL = "https://api.kite.trade"

    def __init__(
        self,
        api_key: str | None = None,
        access_token: str | None = None,
        http_fn=None,
        freeze_qty: int = NIFTY_FREEZE_QTY,
    ):
        self.api_key = api_key if api_key is not None else os.getenv("KITE_API_KEY", "")
        self.access_token = (
            access_token if access_token is not None else os.getenv("KITE_ACCESS_TOKEN", "")
        )
        self._http = http_fn or _default_kite_http
        self.freeze_qty = freeze_qty

    def _headers(self) -> dict:
        return {
            "X-Kite-Version": "3",
            "Authorization": f"token {self.api_key}:{self.access_token}",
            "Content-Type": "application/x-www-form-urlencoded",
        }

    def is_connected(self) -> bool:
        return bool(self.api_key and self.access_token)

    def _build_payload(self, req: OrderRequest, qty: int) -> dict:
        payload = {
            "exchange": req.exchange,
            "tradingsymbol": req.symbol,
            "transaction_type": req.side.upper(),
            "quantity": int(qty),
            "order_type": req.order_type.upper(),
            "product": req.product,
            "validity": "DAY",
            "tag": req.tag[:20],
        }
        if req.order_type.upper() == "LIMIT":
            if req.price is None or req.price <= 0:
                raise ValueError("LIMIT order requires a positive price.")
            payload["price"] = round(round(req.price / 0.05) * 0.05, 2)
        elif req.order_type.upper() in ("MARKET", "SL-M"):
            if not (req.market_protection_pct and req.market_protection_pct > 0):
                raise ValueError("Zerodha MARKET/SL-M orders require market_protection_pct > 0.")
            payload["market_protection"] = req.market_protection_pct
        return payload

    def place_order(self, req: OrderRequest) -> OrderResult:
        if not self.is_connected():
            return OrderResult(
                False,
                "ERROR",
                message="Zerodha credentials missing. Set KITE_API_KEY and KITE_ACCESS_TOKEN.",
            )
        if req.quantity != int(req.quantity) or req.quantity <= 0:
            return OrderResult(False, "REJECTED", message="Zerodha quantity must be a positive integer.")
        try:
            chunks = slice_quantity(int(req.quantity), self.freeze_qty, MAX_KITE_SLICES)
        except ValueError as exc:
            return OrderResult(False, "REJECTED", message=str(exc))

        order_ids = []
        last_raw = {}
        try:
            for chunk in chunks:
                payload = self._build_payload(req, chunk)
                resp = self._http(
                    "POST", f"{self.BASE_URL}/orders/regular", self._headers(), payload
                )
                last_raw = resp
                if resp.get("status") != "success":
                    return OrderResult(
                        False,
                        "ERROR",
                        order_id=",".join(order_ids) or None,
                        message=str(resp.get("message", "Kite order rejected")),
                        raw=resp,
                    )
                order_ids.append(str(resp["data"]["order_id"]))
        except Exception as exc:
            return OrderResult(
                False,
                "ERROR",
                order_id=",".join(order_ids) or None,
                message=str(exc),
                raw=last_raw,
            )
        return OrderResult(
            accepted=True,
            status="SUBMITTED",
            order_id=",".join(order_ids),
            fill_price=req.price or req.reference_price,
            filled_qty=float(req.quantity),
            message=f"Submitted {len(order_ids)} Kite order(s)",
            raw={"order_ids": order_ids, "slices": chunks},
        )

    def cancel_order(self, order_id: str) -> OrderResult:
        if not self.is_connected():
            return OrderResult(False, "ERROR", message="Zerodha credentials missing.")
        try:
            resp = self._http(
                "DELETE",
                f"{self.BASE_URL}/orders/regular/{order_id}",
                self._headers(),
                None,
            )
            ok = resp.get("status") == "success"
            return OrderResult(ok, "SUBMITTED" if ok else "ERROR", order_id=order_id, raw=resp)
        except Exception as exc:
            return OrderResult(False, "ERROR", order_id=order_id, message=str(exc))

    def get_positions(self) -> list[dict]:
        if not self.is_connected():
            return []
        resp = self._http("GET", f"{self.BASE_URL}/portfolio/positions", self._headers(), None)
        return resp.get("data", {}).get("net", []) if resp.get("status") == "success" else []


def normalize_mt5_volume(volume: float, vol_min: float, vol_max: float, vol_step: float) -> float:
    """Round volume down to broker step and clamp inside [vol_min, vol_max]."""
    if vol_step <= 0:
        raise ValueError("Invalid MT5 volume_step.")
    steps = floor((volume + 1e-12) / vol_step)
    norm = round(steps * vol_step, 8)
    if norm < vol_min:
        raise ValueError(f"Volume {volume} below broker minimum {vol_min}.")
    return min(norm, vol_max)


class VantageMT5Adapter(BrokerAdapter):
    """MetaTrader 5 adapter for Vantage Markets (Forex & XAUUSD on Windows)."""

    name = "vantage_mt5"

    def __init__(self, mt5_client=None, deviation: int = 20):
        self._mt5 = mt5_client
        self.deviation = deviation

    def _client(self):
        if self._mt5 is not None:
            return self._mt5
        if os.getenv("ENABLE_MT5") != "1":
            raise RuntimeError("MT5 disabled. Set ENABLE_MT5=1 on Windows with Vantage MT5 running.")
        import MetaTrader5 as mt5  # type: ignore

        if not mt5.initialize():
            raise RuntimeError(f"MT5 initialize() failed: {mt5.last_error()}")
        self._mt5 = mt5
        return mt5

    def is_connected(self) -> bool:
        try:
            mt5 = self._client()
            info = mt5.terminal_info()
            return bool(info is not None and getattr(info, "connected", True))
        except Exception:
            return False

    def place_order(self, req: OrderRequest) -> OrderResult:
        try:
            mt5 = self._client()
            term = mt5.terminal_info()
            if term is None or not getattr(term, "trade_allowed", False):
                return OrderResult(
                    False,
                    "REJECTED",
                    message="MT5 Algo Trading is disabled in the terminal (enable toolbar button).",
                )
            if not mt5.symbol_select(req.symbol, True):
                return OrderResult(False, "REJECTED", message=f"Symbol {req.symbol} unavailable in MT5.")
            sinfo = mt5.symbol_info(req.symbol)
            tick = mt5.symbol_info_tick(req.symbol)
            if sinfo is None or tick is None:
                return OrderResult(False, "ERROR", message=f"Could not read tick/info for {req.symbol}.")

            volume = normalize_mt5_volume(
                req.quantity, sinfo.volume_min, sinfo.volume_max, sinfo.volume_step
            )
            is_buy = req.side.upper() == "BUY"
            price = float(tick.ask if is_buy else tick.bid)
            digits = int(getattr(sinfo, "digits", 5))
            sl = req.sl_price
            tp = req.tp_price
            if sl is None and req.sl_bps:
                sl = round(price * (1.0 - (1 if is_buy else -1) * req.sl_bps / 10000.0), digits)
            if tp is None and req.tp_bps:
                tp = round(price * (1.0 + (1 if is_buy else -1) * req.tp_bps / 10000.0), digits)

            mt5_req = {
                "action": mt5.TRADE_ACTION_DEAL,
                "symbol": req.symbol,
                "volume": volume,
                "type": mt5.ORDER_TYPE_BUY if is_buy else mt5.ORDER_TYPE_SELL,
                "price": price,
                "deviation": self.deviation,
                "magic": int(req.magic),
                "comment": req.strategy_id[:31],
                "type_time": mt5.ORDER_TIME_GTC,
                "type_filling": mt5.ORDER_FILLING_IOC,
            }
            if sl is not None:
                mt5_req["sl"] = sl
            if tp is not None:
                mt5_req["tp"] = tp

            res = mt5.order_send(mt5_req)
            if res is None:
                return OrderResult(False, "ERROR", message=f"MT5 order_send returned None: {mt5.last_error()}")
            ok = res.retcode == mt5.TRADE_RETCODE_DONE
            return OrderResult(
                accepted=ok,
                status="FILLED" if ok else "REJECTED",
                order_id=str(getattr(res, "order", "")) or None,
                fill_price=float(getattr(res, "price", price)),
                filled_qty=volume if ok else 0.0,
                message=f"retcode={res.retcode} {getattr(res, 'comment', '')}".strip(),
                raw={"retcode": res.retcode, "request": mt5_req},
            )
        except Exception as exc:
            return OrderResult(False, "ERROR", message=str(exc))

    def cancel_order(self, order_id: str) -> OrderResult:
        try:
            mt5 = self._client()
            res = mt5.order_send({"action": mt5.TRADE_ACTION_REMOVE, "order": int(order_id)})
            ok = res is not None and res.retcode == mt5.TRADE_RETCODE_DONE
            return OrderResult(ok, "SUBMITTED" if ok else "ERROR", order_id=order_id)
        except Exception as exc:
            return OrderResult(False, "ERROR", order_id=order_id, message=str(exc))

    def get_positions(self) -> list[dict]:
        try:
            mt5 = self._client()
            positions = mt5.positions_get() or []
            return [p._asdict() if hasattr(p, "_asdict") else dict(p) for p in positions]
        except Exception:
            return []

    def fetch_bars(self, symbol: str, timeframe: str = "M5", count: int = 2000) -> list[dict]:
        """Pull historical 24-hour bars from Vantage MT5 for London/NY overlap research."""
        mt5 = self._client()
        if timeframe not in ("M1", "M5", "M15", "H1"):
            raise ValueError(f"Unsupported timeframe: {timeframe}")
        tf = getattr(mt5, f"TIMEFRAME_{timeframe}")
        if not mt5.symbol_select(symbol, True):
            raise ValueError(f"Symbol {symbol} unavailable in MT5.")
        rates = mt5.copy_rates_from_pos(symbol, tf, 0, int(count))
        if rates is None:
            raise RuntimeError(f"MT5 copy_rates_from_pos failed: {mt5.last_error()}")
        out = []
        for r in rates:
            ts = datetime.fromtimestamp(int(r["time"]), tz=UTC).isoformat()
            out.append(
                {
                    "timestamp": ts,
                    "open": float(r["open"]),
                    "high": float(r["high"]),
                    "low": float(r["low"]),
                    "close": float(r["close"]),
                    "volume": float(r["tick_volume"]),
                }
            )
        return out
