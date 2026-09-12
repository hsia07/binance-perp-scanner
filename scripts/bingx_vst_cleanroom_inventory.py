#!/usr/bin/env python3
"""Standalone read-only BingX VST inventory.

Uses only GET endpoints on the hard-coded VST origin. Credentials are read
from environment and are never printed or persisted. The output is sanitized
and contains only account-state fields needed to establish a clean baseline.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.error import HTTPError, URLError

ORIGIN = "https://open-api-vst.bingx.com"


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _http_get(path: str, params: dict, key: str | None = None, secret: str | None = None):
    params = dict(params)
    headers = {"Content-Type": "application/x-www-form-urlencoded"}
    if key is not None and secret is not None:
        encoded = urlencode(sorted(params.items()))
        sig = hmac.new(secret.encode(), encoded.encode(), hashlib.sha256).hexdigest()
        params = dict(sorted(params.items()))
        params["signature"] = sig
        headers["X-BX-APIKEY"] = key
    query = urlencode(params)
    url = ORIGIN + path + (("?" + query) if query else "")
    try:
        with build_opener(NoRedirect()).open(Request(url, headers=headers, method="GET"), timeout=10) as r:
            body = json.load(r)
    except HTTPError as exc:
        try:
            body = json.loads(exc.read())
            code = body.get("code", exc.code) if isinstance(body, dict) else exc.code
            msg = body.get("msg") if isinstance(body, dict) else None
        except Exception:
            code, msg = exc.code, None
        raise RuntimeError(f"BINGX_HTTP_ERROR code={code} msg={msg!r}") from None
    except (URLError, TimeoutError, OSError) as exc:
        raise RuntimeError(f"BINGX_TRANSPORT_ERROR {type(exc).__name__}") from None
    code = body.get("code") if isinstance(body, dict) else None
    if code not in (None, 0, "0"):
        raise RuntimeError(f"BINGX_API_ERROR code={code} msg={body.get('msg')!r}")
    return body


def _server_time() -> int:
    body = _http_get("/openApi/swap/v2/server/time", {})
    data = body.get("data") if isinstance(body, dict) else None
    t = data.get("serverTime") if isinstance(data, dict) else None
    if not isinstance(t, (int, float)):
        raise RuntimeError("CLOCK_SYNC_FAILED")
    return int(t)


def _signed_get(path: str, key: str, secret: str):
    # Fresh exchange time for each private snapshot call; no caller-controlled recvWindow.
    return _http_get(path, {"timestamp": _server_time()}, key, secret)


def _rows_positions(body):
    rows = body.get("data") if isinstance(body, dict) else None
    if not isinstance(rows, list):
        raise RuntimeError("UNEXPECTED_POSITIONS_SHAPE")
    return rows


def _rows_orders(body):
    data = body.get("data") if isinstance(body, dict) else None
    if isinstance(data, dict):
        rows = data.get("orders")
    else:
        rows = data
    if not isinstance(rows, list):
        raise RuntimeError("UNEXPECTED_OPEN_ORDERS_SHAPE")
    return rows


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _is_active_position(row: dict) -> bool:
    # BingX position responses have used different amount field names over time.
    # Treat a row as active if any known position-size-like field is non-zero.
    for name in ("positionAmt", "positionAmount", "positionQty", "quantity", "size", "availableAmt"):
        if name in row:
            n = _num(row.get(name))
            if n is not None and abs(n) > 0:
                return True
    # If no recognized size field exists, fail closed by treating the row as active.
    return not any(name in row for name in ("positionAmt", "positionAmount", "positionQty", "quantity", "size", "availableAmt"))


def _sanitize_position(row: dict) -> dict:
    keep = (
        "symbol", "positionSide", "positionAmt", "positionAmount", "positionQty",
        "quantity", "size", "availableAmt", "avgPrice", "entryPrice", "markPrice",
        "unrealizedProfit", "unrealizedPnl", "leverage", "marginType",
    )
    return {k: row.get(k) for k in keep if k in row}


def _sanitize_order(row: dict) -> dict:
    keep = (
        "symbol", "orderId", "side", "positionSide", "type", "status", "price",
        "stopPrice", "origQty", "quantity", "executedQty", "avgPrice", "timeInForce",
    )
    return {k: row.get(k) for k in keep if k in row}


def main() -> None:
    key = os.environ.get("BINGX_VST_API_KEY", "").strip()
    secret = os.environ.get("BINGX_VST_API_SECRET", "").strip()
    if not key or not secret:
        raise SystemExit("MISSING_BINGX_VST_CREDENTIALS")

    fingerprint = hashlib.sha256(("bingx-vst:" + key).encode()).hexdigest()[:12]
    positions_raw = _rows_positions(_signed_get("/openApi/swap/v2/user/positions", key, secret))
    orders_raw = _rows_orders(_signed_get("/openApi/swap/v2/trade/openOrders", key, secret))
    active_positions = [r for r in positions_raw if isinstance(r, dict) and _is_active_position(r)]

    report = {
        "environment": "BINGX_VST",
        "account_fingerprint_prefix": fingerprint,
        "observed_ms": int(time.time() * 1000),
        "credentials_present": True,
        "mutation_enabled": False,
        "position_rows_returned": len(positions_raw),
        "active_positions_count": len(active_positions),
        "open_orders_count": len(orders_raw),
        "active_positions": [_sanitize_position(r) for r in active_positions],
        "open_orders": [_sanitize_order(r) for r in orders_raw if isinstance(r, dict)],
        "clean_for_new_forward_paper": len(active_positions) == 0 and len(orders_raw) == 0,
    }

    out = Path("artifacts/bingx_vst_cleanroom_inventory.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    print(json.dumps(report, indent=2, sort_keys=True))
    if not report["clean_for_new_forward_paper"]:
        raise SystemExit("ACCOUNT_NOT_CLEAN: existing VST positions/open orders found")


if __name__ == "__main__":
    main()
