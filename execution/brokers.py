"""Broker adapters for Dry-Run, Zerodha Kite Connect v3, and Vantage MetaTrader 5."""

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from abc import ABC, abstractmethod
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from math import ceil, floor, isfinite
from uuid import uuid4

from core.nifty import fill_price as adverse_fill

from .ledger import IST
from .models import OrderRequest, OrderResult

MAX_KITE_SLICES = 10
NIFTY_FREEZE_QTY = 1800


def entry_spread(bid, ask, maximum=None):
    if not (isfinite(bid) and isfinite(ask) and 0 < bid <= ask):
        raise ValueError("Missing or crossed order book.")
    spread = 200 * (ask - bid) / (ask + bid)
    if maximum is not None and (not isfinite(maximum) or maximum <= 0 or spread > maximum):
        raise ValueError("Spread exceeds configured limit.")
    return spread


def check_deadline(req):
    if req.valid_until and datetime.now(IST) >= datetime.fromisoformat(req.valid_until):
        raise ValueError("Signal expired before dispatch.")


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
            return OrderResult(
                False, "REJECTED", message="Dry-run requires positive price or reference_price."
            )
        is_buy = req.side.upper() == "BUY"
        if self.tick > 0:
            px = adverse_fill(ref, is_buy, self.slip_bps, self.tick)
        else:
            mult = 1.0 + (self.slip_bps / 10000.0) * (1 if is_buy else -1)
            px = round(ref * mult, 5)
        # Assume immediate execution at the stated limit. Never model a worse fill.
        if req.order_type == "LIMIT" and req.price is not None:
            px = min(px, req.price) if is_buy else max(px, req.price)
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


def slice_quantity(
    qty: int, freeze_qty: int = NIFTY_FREEZE_QTY, max_slices: int = MAX_KITE_SLICES
) -> list[int]:
    """Split large NFO orders into <= max_slices chunks respecting freeze quantity."""
    if qty <= 0 or freeze_qty <= 0 or qty > freeze_qty * max_slices:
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

    def _read(self, path):
        response = self._http("GET", self.BASE_URL + path, self._headers(), None)
        if response.get("status") != "success" or "data" not in response:
            raise RuntimeError("Kite read failed: " + path.split("?")[0])
        return response["data"]

    def account(self):
        expected = os.environ.get("KITE_USER_ID")
        if not expected or self._read("/user/profile").get("user_id") != expected:
            raise RuntimeError("Missing or mismatched KITE_USER_ID")
        return expected

    def validate_contract(self, req, day):
        row = next((r for r in contracts(day) if r["tradingsymbol"] == req.symbol), None)
        if (
            not row
            or row["name"] != "NIFTY"
            or row["expiry"] < day
            or req.quantity % int(row["lot_size"])
        ):
            raise ValueError("Invalid or expired NIFTY contract or lot size.")
        if req.quantity > self.freeze_qty:
            raise ValueError("Managed orders must fit a single exchange order.")
        if (
            req.price
            and abs(
                req.price / float(row["tick_size"]) - round(req.price / float(row["tick_size"]))
            )
            > 1e-6
        ):
            raise ValueError("Limit is off tick.")

    def book(self, symbol):
        key = "NFO:" + symbol
        result = self._read("/quote?" + urllib.parse.urlencode({"i": key}))[key]
        stamp = datetime.fromisoformat(result["timestamp"])
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=IST)
        if not -2 <= (datetime.now(IST) - stamp).total_seconds() <= 30:
            raise RuntimeError("Stale Kite quote")
        depth = result["depth"]
        if not depth["buy"] or not depth["sell"]:
            raise ValueError("No two-sided market.")
        buy, sell = depth["buy"][0], depth["sell"][0]
        bid, ask = float(buy["price"]), float(sell["price"])
        if not (0 < bid <= ask and isfinite(ask) and buy["quantity"] > 0 and sell["quantity"] > 0):
            raise ValueError("No valid two-sided market.")
        return bid, ask

    def quote(self, symbol):
        # NIFTY exposure is long premium. Monitor the executable side.
        return self.book(symbol)[0]

    def order_status(self, req, oid):
        rows = self._read("/orders")
        matched = [
            o for o in rows if (str(o["order_id"]) == oid if oid else o.get("tag") == req.tag)
        ]
        if len(matched) != 1:
            return None
        o = matched[0]
        if (
            o["tradingsymbol"] != req.symbol
            or o["transaction_type"] != req.side
            or o["quantity"] != req.quantity
            or o["product"] != req.product
            or o["exchange"] != req.exchange
        ):
            raise ValueError("Kite order identity mismatch.")
        qty = float(o["filled_quantity"])
        status = {"REJECTED": "REJECTED", "CANCELLED": "CANCELLED", "COMPLETE": "FILLED"}.get(
            o["status"], "PARTIAL" if qty else "SUBMITTED"
        )
        return OrderResult(
            status not in ("REJECTED", "CANCELLED"),
            status,
            str(o["order_id"]),
            float(o["average_price"]) if qty else None,
            qty,
        )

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
            ticks = req.price / 0.05
            payload["price"] = round(
                (floor(ticks + 1e-8) if req.side == "BUY" else ceil(ticks - 1e-8)) * 0.05, 2
            )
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
            return OrderResult(
                False, "REJECTED", message="Zerodha quantity must be a positive integer."
            )
        try:
            chunks = slice_quantity(int(req.quantity), self.freeze_qty, MAX_KITE_SLICES)
        except ValueError as exc:
            return OrderResult(False, "REJECTED", message=str(exc))

        # The account checks may have taken several seconds. A failed read
        # here cannot be an uncertain order because dispatch has not started.
        try:
            if req.max_spread_pct is not None:
                entry_spread(*self.book(req.symbol), req.max_spread_pct)
            check_deadline(req)
        except Exception as exc:
            message = str(exc) if isinstance(exc, ValueError) else "Unable to confirm spread."
            return OrderResult(False, "REJECTED", message=message)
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
            fill_price=None,
            filled_qty=0.0,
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
        rows = self._read("/portfolio/positions")["net"]
        return [
            dict(symbol=r["tradingsymbol"], qty=float(r["quantity"]), ticket=None)
            for r in rows
            if r["exchange"] == "NFO" and r["product"] == "MIS" and r["quantity"]
        ]

    def working_orders(self):
        return {
            str(o["order_id"])
            for o in self._read("/orders")
            if o["exchange"] == "NFO"
            and o["product"] == "MIS"
            and o["status"] not in ("COMPLETE", "CANCELLED", "REJECTED")
        }


@lru_cache(maxsize=1)
def contracts(day):
    from .kite_auth import fetch_nfo_instruments

    return fetch_nfo_instruments()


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
            raise RuntimeError(
                "MT5 disabled. Set ENABLE_MT5=1 on Windows with Vantage MT5 running."
            )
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

    def account(self):
        mt = self._client()
        acct = mt.account_info()
        expected = os.getenv("VANTAGE_LOGIN")
        server = os.getenv("VANTAGE_SERVER")
        if not (
            acct
            and expected
            and server
            and str(acct.login) == expected
            and acct.server == server
            and "vantage" in (acct.company + " " + server).lower()
            and acct.currency == "USD"
            and acct.trade_allowed
            and acct.trade_expert
        ):
            raise RuntimeError(
                "Verify Vantage account, USD currency, server, login and trading permissions."
            )
        return f"{server}/{expected}"

    def _tick(self, symbol):
        mt = self._client()
        if not mt.symbol_select(symbol, True):
            raise RuntimeError("MT5 symbol unavailable")
        tick = mt.symbol_info_tick(symbol)
        if (
            not tick
            or not -2 <= time.time() - tick.time <= 30
            or not 0 < tick.bid <= tick.ask
            or not isfinite(tick.ask)
        ):
            raise RuntimeError("Missing, invalid or stale MT5 quote")
        return tick

    def book(self, symbol):
        tick = self._tick(symbol)
        return float(tick.bid), float(tick.ask)

    def quote(self, symbol, side="BUY"):
        tick = self._tick(symbol)
        return float(tick.bid if side == "BUY" else tick.ask)

    def place_order(self, req):
        from .fills import compute_sl_tp

        mt = self._client()
        try:
            self.account()
            term = mt.terminal_info()
            if not term or not term.connected or not term.trade_allowed:
                raise ValueError("MT5 trading unavailable.")
            tick = self._tick(req.symbol)
            entry_spread(tick.bid, tick.ask, req.max_spread_pct)
            info = mt.symbol_info(req.symbol)
            if not info or info.trade_contract_size <= 0:
                raise ValueError("No contract specification.")
            volume = normalize_mt5_volume(
                req.quantity, info.volume_min, info.volume_max, info.volume_step
            )
            if volume != req.quantity:
                raise ValueError("Use an exact broker lot step within volume limits.")
            if req.side not in ("BUY", "SELL") or req.order_type not in ("LIMIT", "MARKET"):
                raise ValueError("Unsupported side or order type.")
            buy = req.side == "BUY"
            limit = req.order_type == "LIMIT"
            px = tick.ask if buy else tick.bid
            if limit:
                if (
                    not req.price
                    or not isfinite(req.price)
                    or req.price <= 0
                    or (req.price >= px if buy else req.price <= px)
                ):
                    raise ValueError("Specify a valid resting limit price.")
                px = req.price
            if round(px, info.digits) != px:
                raise ValueError("Price exceeds symbol precision.")
            if req.position_ticket:
                if limit:
                    raise ValueError("Ticket closes must use a deal.")
                matches = [p for p in self.get_positions() if p["ticket"] == req.position_ticket]
                if (
                    len(matches) != 1
                    or matches[0]["symbol"] != req.symbol
                    or (matches[0]["qty"] > 0) == buy
                    or abs(matches[0]["qty"]) < volume - 1e-8
                ):
                    raise ValueError("MT5 position no longer matches exit.")
            kind = (
                (mt.ORDER_TYPE_BUY_LIMIT if buy else mt.ORDER_TYPE_SELL_LIMIT)
                if limit
                else (mt.ORDER_TYPE_BUY if buy else mt.ORDER_TYPE_SELL)
            )
            payload = dict(
                action=mt.TRADE_ACTION_PENDING if limit else mt.TRADE_ACTION_DEAL,
                symbol=req.symbol,
                volume=volume,
                type=kind,
                price=px,
                deviation=self.deviation,
                magic=int(req.magic),
                comment=req.tag[:31],
                type_time=mt.ORDER_TIME_GTC,
                type_filling=mt.ORDER_FILLING_RETURN if limit else mt.ORDER_FILLING_IOC,
            )
            if req.position_ticket:
                payload["position"] = req.position_ticket
            sl, tp = compute_sl_tp(req, px, digits=info.digits)
            for key, value in (("sl", sl), ("tp", tp)):
                if value is not None:
                    if value <= 0 or (
                        (value - px) * (1 if buy else -1) * (1 if key == "tp" else -1) <= 0
                    ):
                        raise ValueError("Invalid protective price.")
                    payload[key] = value
            check_deadline(req)
        except (ValueError, RuntimeError) as exc:
            return OrderResult(False, "REJECTED", message=str(exc))

        result = mt.order_send(payload)
        if result is None:
            return OrderResult(False, "UNKNOWN", message="MT5 response unavailable")
        oid = str(result.order) if result.order else None
        code = result.retcode
        if code == 10008 or (limit and code == mt.TRADE_RETCODE_DONE):
            return OrderResult(True, "SUBMITTED", oid)
        if code not in (mt.TRADE_RETCODE_DONE, 10010):
            uncertain = code in (10011, 10012, 10031)
            return OrderResult(
                False, "UNKNOWN" if uncertain else "REJECTED", oid, message=f"MT5 retcode {code}"
            )
        # Prefer deal history for fees, conversion, actual volume and position identifier.
        if oid:
            try:
                report = self.order_status(req, oid)
                if report and report.filled_qty:
                    return report
            except Exception:
                pass
        qty = float(getattr(result, "volume", 0))
        if not qty or not result.price or req.position_ticket:
            return OrderResult(True, "SUBMITTED", oid, message="Awaiting MT5 deal history")
        # Never substitute the requested size or assume the order number is a position ticket.
        deal = mt.history_deals_get(ticket=result.deal) if getattr(result, "deal", 0) else None
        if (
            not deal
            or len(deal) != 1
            or str(deal[0].order) != oid
            or abs(deal[0].volume - qty) > 1e-8
        ):
            return OrderResult(True, "SUBMITTED", oid, message="Awaiting MT5 position identity")
        return OrderResult(
            True,
            "PARTIAL" if code == 10010 or qty < volume else "FILLED",
            oid,
            float(result.price),
            qty,
            fees=-float(deal[0].commission + deal[0].fee),
            position_ticket=int(deal[0].position_id),
            contract_size=info.trade_contract_size,
        )

    def order_status(self, req, oid):
        mt = self._client()
        start = datetime.now(UTC) - timedelta(days=7)
        end = datetime.now(UTC) + timedelta(minutes=1)
        active = mt.orders_get()
        history = mt.history_orders_get(start, end)
        if active is None or history is None:
            raise RuntimeError("MT5 order history unavailable")
        records = {
            str(o.ticket): o
            for o in (*active, *history)
            if (str(o.ticket) == oid if oid else (o.comment == req.tag and o.magic == req.magic))
        }
        if len(records) != 1:
            return None
        oid, o = next(iter(records.items()))
        if (
            o.symbol != req.symbol
            or o.magic != req.magic
            or abs(o.volume_initial - req.quantity) > 1e-8
        ):
            raise RuntimeError("MT5 order identity mismatch")
        history = mt.history_deals_get(start, end)
        if history is None:
            raise RuntimeError("MT5 deals unavailable")
        deals = [d for d in history if str(d.order) == oid and d.volume > 0]
        qty = round(sum(d.volume for d in deals), 8)
        expected = round(o.volume_initial - o.volume_current, 8)
        if qty + 1e-8 < expected and o.state not in (5,):
            return None
        # ORDER_STATE_CANCELED / FILLED / REJECTED / EXPIRED.
        status = {2: "CANCELLED", 4: "FILLED", 5: "REJECTED", 6: "CANCELLED"}.get(
            o.state, "PARTIAL" if qty else "SUBMITTED"
        )
        if status == "FILLED" and abs(qty - req.quantity) > 1e-8:
            return None
        if qty and (
            len({d.position_id for d in deals}) != 1
            or any(
                d.symbol != req.symbol or d.type != (0 if req.side == "BUY" else 1) for d in deals
            )
        ):
            raise RuntimeError("Inconsistent MT5 fills")
        if qty and req.position_ticket and deals[0].position_id != req.position_ticket:
            raise RuntimeError("Unexpected MT5 exit position")
        return OrderResult(
            status not in ("CANCELLED", "REJECTED"),
            status,
            oid,
            sum(d.volume * d.price for d in deals) / qty if qty else None,
            qty,
            -sum(d.commission + d.fee + d.swap for d in deals),
            position_ticket=int(deals[0].position_id) if qty else None,
            contract_size=mt.symbol_info(req.symbol).trade_contract_size,
            profit=sum(d.profit for d in deals),
        )

    def cancel_order(self, order_id):
        self.account()
        mt = self._client()
        result = mt.order_send({"action": mt.TRADE_ACTION_REMOVE, "order": int(order_id)})
        ok = result is not None and result.retcode == mt.TRADE_RETCODE_DONE
        return OrderResult(ok, "SUBMITTED" if ok else "UNKNOWN", order_id)

    def working_orders(self):
        orders = self._client().orders_get()
        if orders is None:
            raise RuntimeError("MT5 pending orders unavailable")
        return {str(o.ticket) for o in orders}

    def get_positions(self):
        rows = self._client().positions_get()
        if rows is None:
            raise RuntimeError("MT5 positions unavailable")
        return [
            dict(symbol=p.symbol, qty=p.volume if p.type == 0 else -p.volume, ticket=p.ticket)
            for p in rows
        ]

    def native_exit(self, pos):
        """Accept a server-side stop/target only with proof of full closure."""
        deals = self._client().history_deals_get(position=pos.position_ticket)
        if not deals:
            return None
        exits = [d for d in deals if d.entry == 1 and d.symbol == pos.symbol]
        qty = round(sum(d.volume for d in exits), 8)
        if not qty or abs(qty - pos.quantity) > 1e-8 or any(d.reason not in (4, 5) for d in exits):
            return None
        return OrderResult(
            True,
            "FILLED",
            str(exits[-1].order),
            sum(d.price * d.volume for d in exits) / qty,
            qty,
            -sum(d.commission + d.fee + d.swap for d in exits),
            position_ticket=pos.position_ticket,
            profit=sum(d.profit for d in exits),
        )

    def floating_profit(self, pos, close):
        mt = self._client()
        result = mt.order_calc_profit(
            mt.ORDER_TYPE_BUY if pos.side == "BUY" else mt.ORDER_TYPE_SELL,
            pos.symbol,
            pos.quantity,
            pos.entry_price,
            close,
        )
        if result is None or not isfinite(result):
            raise RuntimeError("Missing account-currency mark")
        return result
