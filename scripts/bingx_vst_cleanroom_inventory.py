#!/usr/bin/env python3
"""Read-only BingX VST account inventory for forward-paper cleanroom.

Never enables order mutation. Refuses non-VST origin via BingXVstClient.
Credentials are read only from environment and are never printed.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from bingx_execution.adapter import BingXVstAdapter
from bingx_execution.client import BingXVstClient, Credentials, VST_ORIGIN


def main() -> None:
    key = os.environ.get("BINGX_VST_API_KEY", "").strip()
    secret = os.environ.get("BINGX_VST_API_SECRET", "").strip()
    if not key or not secret:
        raise SystemExit("MISSING_BINGX_VST_CREDENTIALS")

    client = BingXVstClient(
        Credentials(key=key, secret=secret),
        enable_orders=False,
        origin=VST_ORIGIN,
    )
    adapter = BingXVstAdapter(client)
    snap = adapter.account_snapshot()

    positions = list(snap.positions)
    orders = list(snap.open_orders)
    report = {
        "environment": adapter.environment,
        "account_fingerprint_prefix": adapter.account_fingerprint[:12],
        "observed_ms": snap.observed_ms,
        "equity": snap.equity,
        "available": snap.available,
        "positions_count": len(positions),
        "open_orders_count": len(orders),
        "positions": positions,
        "open_orders": orders,
        "clean_for_new_forward_paper": len(positions) == 0 and len(orders) == 0,
        "mutation_enabled": False,
    }

    out = Path("artifacts/bingx_vst_cleanroom_inventory.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    print(json.dumps(report, indent=2, sort_keys=True))

    if not report["clean_for_new_forward_paper"]:
        raise SystemExit("ACCOUNT_NOT_CLEAN: existing VST positions/open orders found")


if __name__ == "__main__":
    main()
