#!/usr/bin/env python3
"""Smoke-test Binance official public USD-M Futures monthly 15m kline archives.

This test uses only historical development months and does not access the locked
Final Holdout. It proves whether GitHub-hosted runners can obtain the same public
kline family as /fapi/v1/klines without depending on the blocked Futures REST API.
"""
from __future__ import annotations

import csv
import io
import json
import urllib.request
import zipfile
from pathlib import Path

OUT = Path("backtest_results/universal_factor_zoo_v14_binance_vision_smoke")
BASE = "https://data.binance.vision/data/futures/um/monthly/klines"
CASES = [
    ("BTCUSDT", "2024-01"),
    ("WLDUSDT", "2024-01"),
]


def load(symbol, ym):
    name = f"{symbol}-15m-{ym}.zip"
    url = f"{BASE}/{symbol}/15m/{name}"
    req = urllib.request.Request(url, headers={"User-Agent": "v14-binance-vision-smoke/1.0"})
    with urllib.request.urlopen(req, timeout=60) as r:
        raw = r.read()
        status = getattr(r, "status", 200)
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        members = zf.namelist()
        if len(members) != 1:
            raise RuntimeError(f"unexpected zip members for {name}: {members}")
        text = zf.read(members[0]).decode("utf-8")
    rows = list(csv.reader(io.StringIO(text)))
    # Some archive generations include a header and some do not.
    data = rows[1:] if rows and rows[0] and not rows[0][0].isdigit() else rows
    opens = [int(float(r[0])) for r in data if r and r[0]]
    return {
        "symbol": symbol,
        "month": ym,
        "url": url,
        "http_status": status,
        "zip_bytes": len(raw),
        "rows": len(data),
        "first_open_t": min(opens) if opens else None,
        "last_open_t": max(opens) if opens else None,
        "columns_first_row": len(data[0]) if data else 0,
    }


def main():
    results = []
    errors = []
    for sym, ym in CASES:
        try:
            results.append(load(sym, ym))
        except Exception as e:
            errors.append({"symbol": sym, "month": ym, "error": repr(e)})
    summary = {
        "version": "v14_binance_vision_smoke_v1",
        "research_only": True,
        "final_holdout_read": False,
        "source_family": "Binance official public data archive / USD-M Futures monthly klines / 15m",
        "cases": results,
        "errors": errors,
        "status": "PASS" if len(results) == len(CASES) and not errors and all(x["rows"] > 1000 for x in results) else "FAIL",
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True), encoding="utf-8")
    print(json.dumps(summary, indent=2, sort_keys=True), flush=True)
    if summary["status"] != "PASS":
        raise SystemExit(2)


if __name__ == "__main__":
    main()
