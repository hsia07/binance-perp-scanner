#!/usr/bin/env python3
"""Sanitized public VST market-data shape probe. No credentials, no account access."""
from __future__ import annotations

import json
from urllib.parse import urlencode
from urllib.request import Request, urlopen

ORIGIN = "https://open-api-vst.bingx.com"
SYMBOL = "BTC-USDT"


def get(path: str, params: dict | None = None):
    q = urlencode(params or {})
    url = ORIGIN + path + (("?" + q) if q else "")
    req = Request(url, headers={"User-Agent": "bingx-vst-public-shape-probe/1"})
    with urlopen(req, timeout=10) as resp:
        return json.load(resp)


def describe(value):
    if isinstance(value, dict):
        return {"type": "dict", "keys": sorted(value.keys()), "sample_types": {k: type(v).__name__ for k, v in value.items()}}
    if isinstance(value, list):
        first = value[0] if value else None
        return {"type": "list", "length": len(value), "first": describe(first) if first is not None else None}
    return {"type": type(value).__name__}


def main():
    out = {}
    for name, path in {
        "bookTicker": "/openApi/swap/v2/quote/bookTicker",
        "premiumIndex": "/openApi/swap/v2/quote/premiumIndex",
        "contracts": "/openApi/swap/v2/quote/contracts",
    }.items():
        body = get(path, {"symbol": SYMBOL} if name != "contracts" else None)
        out[name] = {
            "body_type": type(body).__name__,
            "body_keys": sorted(body.keys()) if isinstance(body, dict) else None,
            "code": body.get("code") if isinstance(body, dict) else None,
            "data_shape": describe(body.get("data") if isinstance(body, dict) else None),
        }
    print(json.dumps(out, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
