#!/usr/bin/env python3
"""No-exposure smoke test for the forward-only VST adapter."""
from __future__ import annotations

import json
import os
from pathlib import Path

from bingx_execution.client import Credentials
from bingx_execution.forward_vst import ForwardVstClient, ForwardVstAdapter


def main() -> None:
    key = os.environ.get("BINGX_VST_API_KEY", "").strip()
    secret = os.environ.get("BINGX_VST_API_SECRET", "").strip()
    if not key or not secret:
        raise SystemExit("MISSING_BINGX_VST_CREDENTIALS")

    client = ForwardVstClient(Credentials(key=key, secret=secret), enable_orders=True)
    client.test_order_permission(symbol="BTC-USDT", quantity="0.001")
    adapter = ForwardVstAdapter(client)
    prepared = adapter.prepare_short_symbol("BTC-USDT", leverage=3)
    snap = adapter.account_snapshot()
    rules = adapter.symbol_rules("BTC-USDT")
    mark = adapter.mark_price("BTC-USDT")
    quote = adapter.best_bid_ask("BTC-USDT")
    orders = adapter.open_orders("BTC-USDT")
    active = []
    for row in snap.positions:
        if isinstance(row, dict) and row.get("symbol") == "BTC-USDT":
            try:
                amt = abs(float(row.get("positionAmt", 0) or 0))
            except (TypeError, ValueError):
                raise SystemExit("INVALID_POSITION_AMOUNT") from None
            if amt > 0:
                active.append(row)
    if orders or active:
        raise SystemExit("SMOKE_CREATED_OR_FOUND_EXPOSURE")

    report = {
        "environment": adapter.environment,
        "trade_permission_confirmed": snap.can_trade is True,
        "hedge_mode_confirmed": snap.hedge_mode is True,
        "prepared": prepared,
        "equity_positive": snap.equity > 0,
        "available_positive": snap.available > 0,
        "symbol_rules": {
            "tick_size": rules.tick_size,
            "step_size": rules.step_size,
            "min_qty": rules.min_qty,
            "min_notional": rules.min_notional,
            "tradable": rules.tradable,
        },
        "market": {"mark": mark.price, "bid": quote.bid, "ask": quote.ask},
        "active_positions": 0,
        "open_orders": 0,
        "ready": bool(snap.can_trade is True and snap.hedge_mode is True and prepared["margin_type"] == "ISOLATED" and prepared["short_leverage"] == 3 and rules.tradable),
    }
    out = Path("artifacts/forward_vst_adapter_smoke.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    print(json.dumps(report, indent=2, sort_keys=True))
    if not report["ready"]:
        raise SystemExit("FORWARD_VST_ADAPTER_NOT_READY")


if __name__ == "__main__":
    main()
