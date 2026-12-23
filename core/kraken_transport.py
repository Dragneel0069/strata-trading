"""Verified public Kraken HTTP transport with actionable, safe error details."""

import json
import re
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


def retry_after(headers):
    value = headers.get("Retry-After") if headers else None
    if value:
        try:
            return max(0, int(value))
        except ValueError:
            try:
                return max(0, (parsedate_to_datetime(value) - datetime.now(UTC)).total_seconds())
            except (TypeError, ValueError, OverflowError):
                pass
    return 0


class KrakenUnavailable(OSError):
    def __init__(self, message, retry=0, status=None):
        super().__init__(message)
        self.retry = retry
        self.status = status


def public_error(error, host):
    """Distinguish proxy status from venue status without returning raw exceptions."""
    if isinstance(error, KrakenUnavailable):
        return error
    response = getattr(error, "response", None)
    if response is not None and hasattr(response, "status_code"):
        status = response.status_code
        if type(error).__name__ == "InvalidProxyStatus":
            return KrakenUnavailable(f"Proxy CONNECT HTTP {status} for {host}.", retry_after(response.headers))
        return KrakenUnavailable(f"{host} WebSocket upgrade returned HTTP {status}.", retry_after(response.headers))
    if isinstance(error, HTTPError):
        return KrakenUnavailable(f"{host} returned HTTP {error.code}.", retry_after(error.headers), status=error.code)
    if isinstance(error, URLError):
        match = re.search(r"Tunnel connection failed: (\d{3})\b", str(error.reason))
        if match:
            return KrakenUnavailable(f"Proxy CONNECT HTTP {match[1]} for {host}.")
    if isinstance(error, TimeoutError):
        return KrakenUnavailable(f"Connection or data timed out for {host}.")
    return KrakenUnavailable(f"Public market data unavailable from {host}.")


def get_json(host, path, timeout=8):
    req = Request(
        "https://" + host + path,
        headers={"User-Agent": "Strata-Research/1.0", "Accept": "application/json"},
    )
    try:
        with urlopen(req, timeout=timeout) as response:
            return json.load(response), response.headers
    except (OSError, ValueError) as error:
        raise public_error(error, host) from None
