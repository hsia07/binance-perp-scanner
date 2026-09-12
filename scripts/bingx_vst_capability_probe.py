#!/usr/bin/env python3
"""Zero-exposure BingX VST capability/configuration probe.

Hardcoded to the VST demo origin. Never places a real order. It may configure
position mode to hedge and BTC-USDT margin mode to isolated, but only after
proving the account has zero active positions and zero open orders. Trading
permission is probed only through BingX's /order/test endpoint.

Credentials are read from environment and never printed or persisted.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError

ORIGIN = "https://open-api-vst.bingx.com"
SYMBOL = "BTC-USDT"

KEY = os.environ.get("BINGX_VST_API_KEY", "").strip()
SECRET = os.environ.get("BINGX_VST_API_SECRET", "").strip()
if not KEY or not SECRET:
    raise SystemExit("MISSING_BINGX_VST_CREDENTIALS")

_clock_offset_ms = None


def _raw(method: str, path: str, params: dict | None = None, *, signed: bool = True) -> dict:
    global _clock_offset_ms
    params = dict(params or {})
    if signed:
        if _clock_offset_ms is None:
            _sync_clock()
        params["timestamp"] = int(time.time() * 1000 + _clock_offset_ms)
        encoded = urlencode(sorted(params.items()))
        params = dict(sorted(params.items()))
        params["signature"] = hmac.new(SECRET.encode(), encoded.encode(), hashlib.sha256).hexdigest()
    query = urlencode(params)
    url = ORIGIN + path
    data = None
    if method == "GET" and query:
        url += "?" + query
    elif method == "POST":
        data = query.encode()
    headers = {"Content-Type": "application/x-www-form-urlencoded"}
    if signed:
        headers["X-BX-APIKEY"] = KEY
    req = Request(url, data=data, headers=headers, method=method)
    try:
        with urlopen(req, timeout=10) as resp:
            body = json.load(resp)
    except HTTPError as exc:
        try:
            body = json.loads(exc.read().decode("utf-8", "replace"))
        except Exception:
            body = {"code": exc.code, "msg": "HTTP_ERROR"}
        raise RuntimeError(f"BINGX_HTTP_{exc.code}_CODE_{body.get('code')}") from None
    except (URLError, TimeoutError, OSError) as exc:
        raise RuntimeError(f"BINGX_TRANSPORT_{type(exc).__name__}") from None
    if not isinstance(body, dict) or body.get("code") != 0:
        raise RuntimeError(f"BINGX_CODE_{body.get('code') if isinstance(body, dict) else 'INVALID'}")
    return body


def _sync_clock() -> None:
    global _clock_offset_ms
    before = int(time.time() * 1000)
    body = _raw("GET", "/openApi/swap/v2/server/time", signed=False)
    server = (body.get("data") or {}).get("serverTime")
    after = int(time.time() * 1000)
    if not isinstance(server, (int, float)):
        raise RuntimeError("INVALID_SERVER_TIME")
    _clock_offset_ms = int(server - (before + after) / 2)


def _active_positions(body: dict) -> list[dict]:
    rows = body.get("data")
    if not isinstance(rows, list):
        raise RuntimeError("UNEXPECTED_POSITIONS_SHAPE")
    active = []
    for row in rows:
        if not isinstance(row, dict):
            raise RuntimeError("UNEXPECTED_POSITION_ROW")
        try:
            amount = abs(float(row.get("positionAmt", 0) or 0))
        except (TypeError, ValueError):
            raise RuntimeError("INVALID_POSITION_AMOUNT") from None
        if amount > 0:
            active.append({
                "symbol": row.get("symbol"),
                "positionSide": row.get("positionSide"),
                "positionAmt": row.get("positionAmt"),
            })
    return active


def _open_orders(body: dict) -> list[dict]:
    data = body.get("data")
    rows = data.get("orders") if isinstance(data, dict) else data
    if rows is None:
        rows = []
    if not isinstance(rows, list):
        raise RuntimeError("UNEXPECTED_OPEN_ORDERS_SHAPE")
    return [{"symbol": r.get("symbol"), "orderId": str(r.get("orderId", "")), "status": r.get("status")} for r in rows if isinstance(r, dict)]


def _explicit_bool(value) -> bool:
    if type(value) is bool:
        return value
    if isinstance(value, str) and value.strip().lower() in {"true", "false"}:
        return value.strip().lower() == "true"
    raise RuntimeError("UNEXPECTED_BOOLEAN_VALUE")


def _dual_mode() -> bool:
    data = _raw("GET", "/openApi/swap/v1/positionSide/dual").get("data")
    if not isinstance(data, dict) or "dualSidePosition" not in data:
        raise RuntimeError("UNEXPECTED_POSITION_MODE_SHAPE")
    return _explicit_bool(data["dualSidePosition"])


def _margin_mode() -> str:
    data = _raw("GET", "/openApi/swap/v2/trade/marginType", {"symbol": SYMBOL}).get("data")
    if not isinstance(data, dict):
        raise RuntimeError("UNEXPECTED_MARGIN_MODE_SHAPE")
    mode = str(data.get("marginType", "")).upper()
    if mode not in {"ISOLATED", "CROSSED", "SEPARATE_ISOLATED"}:
        raise RuntimeError("UNEXPECTED_MARGIN_MODE_SHAPE")
    return mode


def main() -> None:
    positions0 = _active_positions(_raw("GET", "/openApi/swap/v2/user/positions"))
    orders0 = _open_orders(_raw("GET", "/openApi/swap/v2/trade/openOrders"))
    if positions0 or orders0:
        raise SystemExit("ACCOUNT_NOT_CLEAN_FOR_MODE_CONFIGURATION")

    dual_before = _dual_mode()
    if not dual_before:
        _raw("POST", "/openApi/swap/v1/positionSide/dual", {"dualSidePosition": "true"})
    dual_after = _dual_mode()
    if not dual_after:
        raise SystemExit("HEDGE_MODE_CONFIGURATION_FAILED")

    margin_before = _margin_mode()
    if margin_before != "ISOLATED":
        _raw("POST", "/openApi/swap/v2/trade/marginType", {"symbol": SYMBOL, "marginType": "ISOLATED"})
    margin_after = _margin_mode()
    if margin_after != "ISOLATED":
        raise SystemExit("ISOLATED_MARGIN_CONFIGURATION_FAILED")

    # No actual order is created. This only validates order parameters/auth/permission.
    _raw("POST", "/openApi/swap/v2/trade/order/test", {
        "symbol": SYMBOL,
        "side": "SELL",
        "positionSide": "SHORT",
        "type": "MARKET",
        "quantity": "0.001",
    })

    leverage_data = _raw("GET", "/openApi/swap/v2/trade/leverage", {"symbol": SYMBOL}).get("data")
    positions1 = _active_positions(_raw("GET", "/openApi/swap/v2/user/positions"))
    orders1 = _open_orders(_raw("GET", "/openApi/swap/v2/trade/openOrders"))
    if positions1 or orders1:
        raise SystemExit("INTEGRITY_FAILURE_TEST_ORDER_CREATED_EXPOSURE")

    report = {
        "environment": "BINGX_VST",
        "symbol_probed": SYMBOL,
        "credentials_present": True,
        "account_clean_before": True,
        "hedge_mode_before": dual_before,
        "hedge_mode_after": dual_after,
        "margin_mode_before": margin_before,
        "margin_mode_after": margin_after,
        "test_order_permission_ok": True,
        "test_order_created_exposure": False,
        "active_positions_after": 0,
        "open_orders_after": 0,
        "leverage_snapshot": leverage_data if isinstance(leverage_data, dict) else None,
        "ready_for_vst_execution": bool(dual_after and margin_after == "ISOLATED"),
        "checked_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    out = Path("artifacts/bingx_vst_capability_probe.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
