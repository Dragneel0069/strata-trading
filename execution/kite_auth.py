"""Kite Connect v3 session exchange, preflight checks, and live NFO option lookup."""

import csv
import hashlib
import io
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

BASE_URL = "https://api.kite.trade"
LOGIN_URL = "https://kite.zerodha.com/connect/login"


def load_local_env(path: str | Path = ".env") -> int:
    """Load KEY=VALUE pairs from a local .gitignored .env file without overwriting os.environ."""
    p = Path(path)
    if not p.is_file():
        return 0
    loaded = 0
    for raw in p.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        v = v.strip().strip('"').strip("'")
        if k and k not in os.environ:
            os.environ[k] = v
            loaded += 1
    return loaded


def login_url(api_key: str) -> str:
    return f"{LOGIN_URL}?v=3&api_key={urllib.parse.quote(api_key)}"


def compute_checksum(api_key: str, request_token: str, api_secret: str) -> str:
    payload = f"{api_key}{request_token}{api_secret}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _http_json(method: str, url: str, headers: dict, data: dict | None = None) -> dict:
    body = urllib.parse.urlencode(data).encode("utf-8") if data is not None else None
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Kite API HTTP {exc.code}: {detail}") from exc


def exchange_request_token(
    api_key: str,
    api_secret: str,
    request_token: str,
    http_fn=None,
) -> dict:
    """Exchange a daily Kite request_token for an access_token (never logs secrets)."""
    if not api_key or not api_secret or not request_token:
        raise ValueError("api_key, api_secret, and request_token are all required.")
    fn = http_fn or _http_json
    checksum = compute_checksum(api_key, request_token, api_secret)
    resp = fn(
        "POST",
        f"{BASE_URL}/session/token",
        {"X-Kite-Version": "3", "Content-Type": "application/x-www-form-urlencoded"},
        {"api_key": api_key, "request_token": request_token, "checksum": checksum},
    )
    if resp.get("status") != "success" or "data" not in resp:
        raise RuntimeError(f"Token exchange failed: {resp.get('message', 'unknown error')}")
    return resp["data"]


def check_session(api_key: str, access_token: str, http_fn=None) -> dict:
    """Read-only preflight check: verify Kite session and return safe non-secret summary."""
    if not api_key or not access_token:
        raise ValueError("KITE_API_KEY and KITE_ACCESS_TOKEN are required.")
    fn = http_fn or _http_json
    headers = {
        "X-Kite-Version": "3",
        "Authorization": f"token {api_key}:{access_token}",
    }
    profile = fn("GET", f"{BASE_URL}/user/profile", headers, None)
    margins = fn("GET", f"{BASE_URL}/user/margins", headers, None)
    if profile.get("status") != "success":
        raise RuntimeError(f"Profile check failed: {profile.get('message', 'unknown error')}")
    pdata = profile.get("data", {})
    eq = margins.get("data", {}).get("equity", {}) if margins.get("status") == "success" else {}
    avail = eq.get("available", {})
    return {
        "ok": True,
        "user_type": pdata.get("user_type"),
        "exchanges": pdata.get("exchanges", []),
        "products": pdata.get("products", []),
        "order_types": pdata.get("order_types", []),
        "equity_available_cash": avail.get("cash"),
        "equity_live_balance": avail.get("live_balance"),
        "net_margin": eq.get("net"),
    }


def fetch_nfo_instruments(csv_text: str | None = None) -> list[dict]:
    """Fetch official public NFO instrument master CSV (no auth required)."""
    if csv_text is None:
        headers = {"X-Kite-Version": "3"}
        if os.getenv("KITE_API_KEY") and os.getenv("KITE_ACCESS_TOKEN"):
            headers["Authorization"] = (
                f"token {os.environ['KITE_API_KEY']}:{os.environ['KITE_ACCESS_TOKEN']}"
            )
        req = urllib.request.Request(f"{BASE_URL}/instruments/NFO", headers=headers, method="GET")
        with urllib.request.urlopen(req, timeout=20) as resp:
            csv_text = resp.read().decode("utf-8")
    return list(csv.DictReader(io.StringIO(csv_text)))


def resolve_nifty_option(
    expiry_iso: str,
    strike: float,
    side: str,
    instruments: list[dict] | None = None,
) -> dict:
    """Look up the exact NIFTY option contract from Kite's official NFO instrument master."""
    rows = instruments if instruments is not None else fetch_nfo_instruments()
    side_u = side.upper()
    target_strike = float(strike)
    for r in rows:
        if (
            r.get("name") == "NIFTY"
            and r.get("instrument_type") == side_u
            and r.get("expiry") == expiry_iso
            and abs(float(r.get("strike", -1)) - target_strike) < 1e-6
        ):
            return {
                "tradingsymbol": r["tradingsymbol"],
                "instrument_token": int(r["instrument_token"]),
                "expiry": r["expiry"],
                "strike": float(r["strike"]),
                "side": side_u,
                "lot_size": int(r["lot_size"]),
                "tick_size": float(r["tick_size"]),
                "exchange": r.get("exchange", "NFO"),
            }
    raise ValueError(f"No NIFTY {side_u} contract found for expiry={expiry_iso} strike={strike}.")


def list_nifty_expiries(instruments: list[dict] | None = None) -> list[str]:
    rows = instruments if instruments is not None else fetch_nfo_instruments()
    expiries = {
        r["expiry"]
        for r in rows
        if r.get("name") == "NIFTY" and r.get("instrument_type") in ("CE", "PE") and r.get("expiry")
    }
    return sorted(expiries)
