#!/usr/bin/env python3
"""Build v14 causal core basis/funding factor panel from the frozen neutral parent.

Research/data-engineering only. This script does not read strategy outcomes, future
return labels, or Final Holdout data. It enriches the immutable Neutral Parent with
pre-registered funding/premium/mark-index features using only observations whose
audited as-known timestamps are strictly before each 6h anchor.
"""
from __future__ import annotations

import csv
import gzip
import io
import json
import math
import statistics
import sys
import time
import urllib.error
import urllib.request
import zipfile
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

BASE = "https://data.binance.vision/data/futures/um"
OUT = Path("backtest_results/universal_factor_zoo_v14_core_basis_panel_v1")
PARENT = Path("parent/neutral_factor_panel.csv.gz")
HOUR = 3600 * 1000
UA = {"User-Agent": "universal-factor-zoo-v14-core-basis-panel-v1/1.0"}
WORKERS = 28
FAMS = ("premiumIndexKlines", "markPriceKlines", "indexPriceKlines")
NEW_COLS = [
    "latest_realized_funding",
    "realized_funding_sum_24h",
    "realized_funding_sum_72h",
    "premium_last_completed",
    "premium_mean_6h",
    "premium_mean_24h",
    "premium_z_7d",
    "mark_minus_index_pct_last_completed",
    "funding_percentile",
    "premium_percentile",
    "funding_basis_available",
]


def month_of_ms(t: int) -> str:
    return datetime.fromtimestamp(t / 1000, tz=timezone.utc).strftime("%Y-%m")


def prev_month(month: str) -> str:
    y, m = map(int, month.split("-"))
    if m == 1:
        return f"{y-1}-12"
    return f"{y}-{m-1:02d}"


def get(url: str, retries: int = 6):
    err = None
    for i in range(retries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=45) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            err = e
        except Exception as e:  # network/archive errors are retried, then fail closed
            err = e
        if i < retries - 1:
            time.sleep(min(8.0, 0.5 * (2 ** i)))
    raise RuntimeError(f"download failed after retries: {url}: {err!r}")


def zip_rows(url: str):
    raw = get(url)
    if raw is None:
        return []
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        names = [n for n in z.namelist() if not n.endswith("/")]
        if not names:
            return []
        text = z.read(names[0]).decode("utf-8-sig", errors="replace")
    rr = [r for r in csv.reader(io.StringIO(text)) if r]
    if not rr:
        return []
    header = rr[0]
    return [dict(zip(header, r)) for r in rr[1:]]


def f(v):
    try:
        x = float(v)
        return x if math.isfinite(x) else None
    except Exception:
        return None


def ms(v):
    return int(float(v))


def funding_url(symbol: str, month: str) -> str:
    return f"{BASE}/monthly/fundingRate/{symbol}/{symbol}-fundingRate-{month}.zip"


def kline_url(fam: str, symbol: str, month: str) -> str:
    return f"{BASE}/monthly/{fam}/{symbol}/1h/{symbol}-1h-{month}.zip"


def load_one(symbol: str, month: str, fam: str):
    if fam == "fundingRate":
        rows = zip_rows(funding_url(symbol, month))
        out = []
        for r in rows:
            try:
                t = ms(r["calc_time"])
            except Exception:
                continue
            rate = f(r.get("last_funding_rate"))
            if rate is not None:
                out.append((t, rate))
        out.sort()
        return symbol, fam, out
    rows = zip_rows(kline_url(fam, symbol, month))
    out = []
    for r in rows:
        try:
            t = ms(r["close_time"])
        except Exception:
            continue
        close = f(r.get("close"))
        if close is not None:
            out.append((t, close))
    out.sort()
    return symbol, fam, out


def load_month_sources(symbols, month: str, prior_cache):
    """Return two-month causal source arrays for each selected symbol.

    prior_cache contains the immediately previous month's *current-month* arrays.
    For symbols newly entering the neutral panel this month, the previous month's
    archive is fetched on demand so 72h/7d trailing features remain causal.
    """
    symbols = sorted(set(symbols))
    pm = prev_month(month)
    cur = {s: {} for s in symbols}
    prev = {s: {} for s in symbols}

    tasks = []
    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        for s in symbols:
            for fam in ("fundingRate",) + FAMS:
                if s in prior_cache and fam in prior_cache[s]:
                    prev[s][fam] = prior_cache[s][fam]
                else:
                    tasks.append((s, fam, "prev", ex.submit(load_one, s, pm, fam)))
                tasks.append((s, fam, "cur", ex.submit(load_one, s, month, fam)))
        done = 0
        for s, fam, side, fut in tasks:
            _s, _fam, data = fut.result()
            if side == "prev":
                prev[s][fam] = data
            else:
                cur[s][fam] = data
            done += 1
            if done % 500 == 0:
                print(f"{month}: source archives {done}/{len(tasks)}", flush=True)

    joined = {}
    for s in symbols:
        joined[s] = {}
        for fam in ("fundingRate",) + FAMS:
            joined[s][fam] = sorted(prev[s].get(fam, []) + cur[s].get(fam, []))
    return joined, cur


def values_window(arr, lo, hi):
    return [v for t, v in arr if lo <= t < hi]


def latest_before(arr, t):
    # Arrays are small enough (monthly + previous month) that reverse scan is clear
    # and robust; no future observation can pass this strict predicate.
    for tt, vv in reversed(arr):
        if tt < t:
            return tt, vv
    return None


def mean(xs):
    return statistics.mean(xs) if xs else None


def z_last(xs):
    if len(xs) < 2:
        return None
    sd = statistics.stdev(xs)
    return ((xs[-1] - statistics.mean(xs)) / sd) if sd > 0 else None


def percentile_map(items):
    """Average-rank percentile in [0,1], missing excluded."""
    xs = sorted((float(v), k) for k, v in items if v is not None and math.isfinite(float(v)))
    n = len(xs)
    if not n:
        return {}
    result = {}
    i = 0
    while i < n:
        j = i + 1
        while j < n and xs[j][0] == xs[i][0]:
            j += 1
        avg_rank = (i + (j - 1)) / 2.0
        pct = 1.0 if n == 1 else avg_rank / (n - 1)
        for q in range(i, j):
            result[xs[q][1]] = pct
        i = j
    return result


def feature_row(anchor: int, symbol: str, src):
    funding = src.get("fundingRate", [])
    prem = src.get("premiumIndexKlines", [])
    mark = src.get("markPriceKlines", [])
    index = src.get("indexPriceKlines", [])

    lf = latest_before(funding, anchor)
    pf = latest_before(prem, anchor)
    mf = latest_before(mark, anchor)
    ix = latest_before(index, anchor)

    f24 = values_window(funding, anchor - 24 * HOUR, anchor)
    f72 = values_window(funding, anchor - 72 * HOUR, anchor)
    p6 = values_window(prem, anchor - 6 * HOUR, anchor)
    p24 = values_window(prem, anchor - 24 * HOUR, anchor)
    p7 = values_window(prem, anchor - 168 * HOUR, anchor)

    mark_index = None
    if mf is not None and ix is not None and ix[1] not in (None, 0):
        mark_index = mf[1] / ix[1] - 1.0

    times = [x[0] for x in (lf, pf, mf, ix) if x is not None]
    if any(t >= anchor for t in times):
        raise AssertionError((anchor, symbol, times))

    return {
        "latest_realized_funding": lf[1] if lf else None,
        "realized_funding_sum_24h": sum(f24) if f24 else None,
        "realized_funding_sum_72h": sum(f72) if f72 else None,
        "premium_last_completed": pf[1] if pf else None,
        "premium_mean_6h": mean(p6),
        "premium_mean_24h": mean(p24),
        "premium_z_7d": z_last(p7),
        "mark_minus_index_pct_last_completed": mark_index,
        "funding_percentile": None,
        "premium_percentile": None,
        "funding_basis_available": int(lf is not None and pf is not None and mark_index is not None),
    }


def fmt(v):
    if v is None:
        return ""
    if isinstance(v, int):
        return str(v)
    return repr(float(v))


def process_month(month: str, rows, out_writer, prior_cache, counters):
    symbols = {r["symbol"] for r in rows}
    sources, current_cache = load_month_sources(symbols, month, prior_cache)

    by_anchor = defaultdict(list)
    for r in rows:
        by_anchor[int(r["anchor_t"])].append(r)

    monthly_avail = []
    for anchor in sorted(by_anchor):
        batch = by_anchor[anchor]
        feats = {}
        for r in batch:
            s = r["symbol"]
            feats[s] = feature_row(anchor, s, sources.get(s, {}))

        f_pct = percentile_map((s, d["latest_realized_funding"]) for s, d in feats.items())
        p_pct = percentile_map((s, d["premium_last_completed"]) for s, d in feats.items())
        for s, d in feats.items():
            d["funding_percentile"] = f_pct.get(s)
            d["premium_percentile"] = p_pct.get(s)

        for r in batch:
            d = feats[r["symbol"]]
            out = dict(r)
            for c in NEW_COLS:
                out[c] = fmt(d[c])
                if d[c] is None:
                    counters["missing_by_feature"][c] += 1
            counters["rows"] += 1
            counters["available_rows"] += int(d["funding_basis_available"] == 1)
            out_writer.writerow(out)
        monthly_avail.extend(d["funding_basis_available"] for d in feats.values())

    frac = (sum(monthly_avail) / len(monthly_avail)) if monthly_avail else 0.0
    print(f"{month}: rows={len(rows)} basis_available={frac:.4%}", flush=True)
    counters["monthly"].append({"month": month, "rows": len(rows), "funding_basis_available_fraction": frac})
    return current_cache


def main():
    if not PARENT.exists():
        raise SystemExit(f"missing frozen neutral parent: {PARENT}")
    OUT.mkdir(parents=True, exist_ok=True)
    output = OUT / "core_basis_factor_panel.csv.gz"

    counters = {
        "rows": 0,
        "available_rows": 0,
        "missing_by_feature": defaultdict(int),
        "monthly": [],
    }
    prior_cache = {}

    with gzip.open(PARENT, "rt", encoding="utf-8", newline="") as inf, gzip.open(output, "wt", encoding="utf-8", newline="", compresslevel=6) as outf:
        reader = csv.DictReader(inf)
        if not reader.fieldnames:
            raise RuntimeError("neutral parent has no header")
        if any(c in reader.fieldnames for c in NEW_COLS):
            raise RuntimeError("parent unexpectedly already contains core basis columns")
        fieldnames = list(reader.fieldnames) + NEW_COLS
        writer = csv.DictWriter(outf, fieldnames=fieldnames)
        writer.writeheader()

        current_month = None
        month_rows = []
        for r in reader:
            t = int(r["anchor_t"])
            month = month_of_ms(t)
            if current_month is None:
                current_month = month
            if month != current_month:
                prior_cache = process_month(current_month, month_rows, writer, prior_cache, counters)
                month_rows = []
                current_month = month
            month_rows.append(r)
        if month_rows:
            prior_cache = process_month(current_month, month_rows, writer, prior_cache, counters)

    if counters["rows"] <= 0:
        raise RuntimeError("no output rows")

    summary = {
        "version": "universal_factor_zoo_v14_core_basis_panel_v1",
        "research_only": True,
        "parent_run_id": 34728458722,
        "parent_artifact_id": 10308143016,
        "parent_artifact_digest": "sha256:3d7dc2104e1e8a0c0363c24792d5c1613ea1af73697390e7b9786e3228db2f3f",
        "parent_rows_expected": 806043,
        "rows": counters["rows"],
        "funding_basis_available_rows": counters["available_rows"],
        "funding_basis_available_fraction": counters["available_rows"] / counters["rows"],
        "missing_by_feature": dict(counters["missing_by_feature"]),
        "monthly_diagnostics": counters["monthly"],
        "strategy_selection_performed": False,
        "future_return_labels_read": False,
        "strategy_outcomes_read": False,
        "final_holdout_read": False,
        "causality_rule": "every source observation timestamp/close_time is strictly before anchor_t",
        "source_families": ["fundingRate", "premiumIndexKlines", "markPriceKlines", "indexPriceKlines"],
    }
    if summary["rows"] != summary["parent_rows_expected"]:
        raise RuntimeError(f"row-count mismatch: {summary['rows']} != {summary['parent_rows_expected']}")

    (OUT / "summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True), encoding="utf-8")
    (OUT / "REPORT.md").write_text(
        "# Universal Factor Zoo v14 Core Basis Panel v1\n\n"
        f"- Parent rows: `{summary['rows']}`\n"
        f"- Funding/basis available: `{summary['funding_basis_available_fraction']:.4%}`\n"
        "- Strategy selection: `false`\n"
        "- Future labels read: `false`\n"
        "- Final Holdout read: `false`\n",
        encoding="utf-8",
    )
    print(json.dumps({
        "rows": summary["rows"],
        "funding_basis_available_fraction": summary["funding_basis_available_fraction"],
        "missing_by_feature": summary["missing_by_feature"],
        "final_holdout_read": False,
    }, indent=2, sort_keys=True), flush=True)


if __name__ == "__main__":
    main()
