#!/usr/bin/env python3
"""Inventory historical USD-M Futures symbols from Binance Vision S3 listings.

Research-only data-foundation audit. This does not use current exchangeInfo and
therefore can retain contracts that existed historically but later disappeared.
Monthly archive presence is only a coarse availability envelope; the later
neutral-universe builder must still require causal trailing bar/liquidity history
at each decision anchor.
"""
from __future__ import annotations

import csv
import json
import re
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

OUT = Path("backtest_results/universal_factor_zoo_v14_historical_symbol_inventory")
S3 = "https://s3-ap-northeast-1.amazonaws.com/data.binance.vision"
ROOT = "data/futures/um/monthly/klines/"
NS = {"s3": "http://s3.amazonaws.com/doc/2006-03-01/"}
UA = {"User-Agent": "universal-factor-zoo-v14-symbol-inventory/1.0"}
MONTH_RE = re.compile(r"-15m-(\d{4})-(\d{2})\.zip$")
DEV_MONTHS = [f"{y:04d}-{m:02d}" for y in (2023, 2024, 2025) for m in range(1, 13)
              if "2023-09" <= f"{y:04d}-{m:02d}" <= "2025-08"]


def get(url, retries=5):
    err = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.read()
        except Exception as e:
            err = e
            if attempt == retries - 1: break
            time.sleep(min(8, 0.5 * (2 ** attempt)))
    raise RuntimeError(f"GET failed: {url}: {err!r}")


def listing(prefix, delimiter="/"):
    token = None
    while True:
        q = {"list-type": "2", "max-keys": "1000", "prefix": prefix, "delimiter": delimiter}
        if token: q["continuation-token"] = token
        root = ET.fromstring(get(S3 + "?" + urllib.parse.urlencode(q)))
        yield root
        if root.findtext("s3:IsTruncated", "false", NS) != "true": break
        token = root.findtext("s3:NextContinuationToken", None, NS)
        if not token: break


def list_prefixes(prefix):
    out = []
    for root in listing(prefix):
        out.extend(e.text or "" for e in root.findall("s3:CommonPrefixes/s3:Prefix", NS))
    return out


def list_keys(prefix):
    out = []
    for root in listing(prefix, delimiter=""):
        out.extend(e.text or "" for e in root.findall("s3:Contents/s3:Key", NS))
    return out


def symbol_from_prefix(p):
    return p.rstrip("/").split("/")[-1]


def is_perpetual_stable_quote(sym):
    if "_" in sym: return False
    return sym.endswith("USDT") or sym.endswith("USDC") or sym.endswith("BUSD")


def inspect_symbol(sym):
    prefix = f"{ROOT}{sym}/15m/"
    keys = list_keys(prefix)
    months = set()
    for k in keys:
        if k.endswith(".CHECKSUM"): continue
        m = MONTH_RE.search(k)
        if m: months.add(f"{m.group(1)}-{m.group(2)}")
    return sym, sorted(months), len(keys)


def main():
    prefixes = list_prefixes(ROOT)
    all_symbols = sorted({symbol_from_prefix(p) for p in prefixes if symbol_from_prefix(p)})
    perpetual = [s for s in all_symbols if is_perpetual_stable_quote(s)]

    records = []
    errors = []
    with ThreadPoolExecutor(max_workers=24) as ex:
        futs = {ex.submit(inspect_symbol, s): s for s in perpetual}
        for n, fut in enumerate(as_completed(futs), 1):
            sym = futs[fut]
            try:
                s, months, raw_key_count = fut.result()
                records.append((s, months, raw_key_count))
            except Exception as e:
                errors.append({"symbol": sym, "error": repr(e)})
            if n % 100 == 0:
                print(f"inspected {n}/{len(perpetual)}", flush=True)

    by_month = defaultdict(set)
    rows = []
    first_last = []
    for sym, months, raw_key_count in sorted(records):
        dev = [m for m in months if m in DEV_MONTHS]
        for m in dev:
            by_month[m].add(sym)
            rows.append({"month": m, "symbol": sym})
        if months:
            first_last.append({
                "symbol": sym,
                "first_month": months[0],
                "last_month": months[-1],
                "months_total": len(months),
                "development_months": len(dev),
                "present_2023_09": "2023-09" in months,
                "present_2025_08": "2025-08" in months,
                "raw_listing_key_count": raw_key_count,
            })

    monthly = []
    prev = set()
    for m in DEV_MONTHS:
        cur = by_month.get(m, set())
        monthly.append({
            "month": m,
            "symbols_with_15m_monthly_archive": len(cur),
            "new_vs_prior_month": len(cur - prev) if prev else None,
            "missing_vs_prior_month": len(prev - cur) if prev else None,
        })
        prev = cur

    ever_dev = set().union(*(by_month.get(m, set()) for m in DEV_MONTHS)) if DEV_MONTHS else set()
    aug25 = by_month.get("2025-08", set())
    historical_not_aug25 = ever_dev - aug25
    sep23 = by_month.get("2023-09", set())
    added_after_sep23 = ever_dev - sep23

    summary = {
        "version": "universal_factor_zoo_v14_historical_symbol_inventory_v1",
        "research_only": True,
        "source": "Binance Vision public S3 directory listings; USD-M monthly 15m klines",
        "current_exchange_info_used": False,
        "top_level_symbol_prefixes": len(all_symbols),
        "perpetual_stable_quote_symbol_prefixes": len(perpetual),
        "symbols_successfully_inspected": len(records),
        "errors": errors,
        "development_months": len(DEV_MONTHS),
        "development_symbols_ever_present": len(ever_dev),
        "symbols_present_2023_09": len(sep23),
        "symbols_present_2025_08": len(aug25),
        "historical_symbols_not_present_2025_08": len(historical_not_aug25),
        "symbols_added_after_2023_09": len(added_after_sep23),
        "min_monthly_symbol_count": min((len(by_month.get(m, set())) for m in DEV_MONTHS), default=0),
        "max_monthly_symbol_count": max((len(by_month.get(m, set())) for m in DEV_MONTHS), default=0),
        "survivorship_bias_control_possible": len(historical_not_aug25) > 0,
        "caveat": "Monthly archive presence is not sufficient for causal eligibility at an intramonth anchor. Neutral-universe membership must additionally require enough bars and trailing liquidity before each anchor.",
    }

    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True), encoding="utf-8")
    with (OUT / "monthly_symbol_counts.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(monthly[0].keys())); w.writeheader(); w.writerows(monthly)
    with (OUT / "symbol_month_presence.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["month", "symbol"]); w.writeheader(); w.writerows(rows)
    with (OUT / "symbol_first_last_month.csv").open("w", newline="", encoding="utf-8") as fh:
        fields = list(first_last[0].keys()) if first_last else ["symbol"]
        w = csv.DictWriter(fh, fieldnames=fields); w.writeheader(); w.writerows(first_last)
    print(json.dumps(summary, indent=2, sort_keys=True), flush=True)
    if errors or not ever_dev:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
