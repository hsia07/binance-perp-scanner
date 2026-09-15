#!/usr/bin/env python3
"""Build v14 causal OI/positioning panel from the frozen Core Basis Panel.

Research/data-engineering only. No strategy outcomes, future-return labels, or Final
Holdout data are read. Binance Vision daily `metrics` archives are joined using
point-in-time rules preregistered before this build.
"""
from __future__ import annotations

import bisect
import csv
import gzip
import io
import json
import math
import statistics
import time
import urllib.error
import urllib.request
import zipfile
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path

BASE = "https://data.binance.vision/data/futures/um/daily/metrics"
OUT = Path("backtest_results/universal_factor_zoo_v14_oi_positioning_panel_v1")
PARENT = Path("parent/core_basis_factor_panel.csv.gz")
HOUR = 3600 * 1000
MAX_AGE_MS = 10 * 60 * 1000
WORKERS = 48
UA = {"User-Agent": "universal-factor-zoo-v14-oi-positioning-panel-v1/1.0"}

NEW_COLS = [
    "open_interest_change_6h",
    "open_interest_change_24h",
    "open_interest_change_72h",
    "open_interest_value_change_24h",
    "top_trader_long_short_ratio_last",
    "global_long_short_ratio_last",
    "taker_long_short_ratio_last",
    "oi_change_24h_percentile",
    "open_interest_positioning_available",
]


def month_of_ms(t: int) -> str:
    return datetime.fromtimestamp(t / 1000, tz=timezone.utc).strftime("%Y-%m")


def date_of_ms(t: int) -> str:
    return datetime.fromtimestamp(t / 1000, tz=timezone.utc).strftime("%Y-%m-%d")


def get(url: str, retries: int = 7):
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
        except Exception as e:
            err = e
        if i < retries - 1:
            time.sleep(min(10.0, 0.5 * (2 ** i)))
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


def parse_create_time(s: str) -> int:
    s = str(s).strip()
    # Binance historical metrics normally use YYYY-mm-dd HH:MM:SS. Accept
    # fractional seconds too without changing the timestamp semantics.
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        else:
            dt = dt.astimezone(timezone.utc)
        return int(dt.timestamp() * 1000)
    except Exception:
        return int(datetime.strptime(s, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).timestamp() * 1000)


def metrics_url(symbol: str, day: str) -> str:
    return f"{BASE}/{symbol}/{symbol}-metrics-{day}.zip"


def load_symbol_days(symbol: str, days):
    out = []
    archive_hits = 0
    archive_missing = 0
    for day in sorted(days):
        rows = zip_rows(metrics_url(symbol, day))
        if rows:
            archive_hits += 1
        else:
            archive_missing += 1
        for r in rows:
            try:
                t = parse_create_time(r["create_time"])
            except Exception:
                continue
            out.append((
                t,
                f(r.get("sum_open_interest")),
                f(r.get("sum_open_interest_value")),
                f(r.get("sum_toptrader_long_short_ratio")),
                f(r.get("count_long_short_ratio")),
                f(r.get("sum_taker_long_short_vol_ratio")),
            ))
    out.sort(key=lambda x: x[0])
    return symbol, out, archive_hits, archive_missing


def needed_days_for_anchors(anchors):
    days = set()
    for a in anchors:
        # Current snapshot must be strictly before anchor. Lag baselines may be at
        # or before their target time. Include the prior 10-minute date boundary
        # so midnight targets can still use a fresh prior-day snapshot.
        targets = [a - 1, a - 6 * HOUR, a - 24 * HOUR, a - 72 * HOUR]
        for t in targets:
            days.add(date_of_ms(t))
            days.add(date_of_ms(t - MAX_AGE_MS))
    return days


def load_month_sources(rows):
    anchors_by_symbol = defaultdict(set)
    for r in rows:
        anchors_by_symbol[r["symbol"]].add(int(r["anchor_t"]))

    tasks = {}
    data = {}
    hits = missing = 0
    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        for symbol, anchors in anchors_by_symbol.items():
            days = needed_days_for_anchors(anchors)
            fut = ex.submit(load_symbol_days, symbol, days)
            tasks[fut] = symbol
        done = 0
        for fut in as_completed(tasks):
            symbol, arr, h, m = fut.result()
            data[symbol] = arr
            hits += h
            missing += m
            done += 1
            if done % 50 == 0 or done == len(tasks):
                print(f"metrics symbols {done}/{len(tasks)} archives_hit={hits} archives_404={missing}", flush=True)
    return data, hits, missing


def latest_at_or_before(arr, target: int, max_age_ms: int = MAX_AGE_MS):
    if not arr:
        return None
    times = [x[0] for x in arr]
    i = bisect.bisect_right(times, target) - 1
    if i < 0:
        return None
    row = arr[i]
    age = target - row[0]
    if age < 0 or age > max_age_ms:
        return None
    return row


def ratio_change(cur, old, idx):
    if cur is None or old is None:
        return None
    cv, ov = cur[idx], old[idx]
    if cv is None or ov in (None, 0):
        return None
    return cv / ov - 1.0


def feature_row(anchor: int, arr):
    # Strictly-before-anchor current observation.
    cur = latest_at_or_before(arr, anchor - 1)
    old6 = latest_at_or_before(arr, anchor - 6 * HOUR)
    old24 = latest_at_or_before(arr, anchor - 24 * HOUR)
    old72 = latest_at_or_before(arr, anchor - 72 * HOUR)

    if cur is not None and not cur[0] < anchor:
        raise AssertionError(("current_metric_not_strictly_before_anchor", cur[0], anchor))
    for old, lag in ((old6, 6), (old24, 24), (old72, 72)):
        if old is not None and old[0] > anchor - lag * HOUR:
            raise AssertionError(("lag_metric_after_target", lag, old[0], anchor))

    return {
        "open_interest_change_6h": ratio_change(cur, old6, 1),
        "open_interest_change_24h": ratio_change(cur, old24, 1),
        "open_interest_change_72h": ratio_change(cur, old72, 1),
        "open_interest_value_change_24h": ratio_change(cur, old24, 2),
        # Historical metrics field mapping was locked before this build:
        # sum_toptrader_* = top-trader POSITION ratio;
        # count_long_short_ratio = global ACCOUNT ratio;
        # sum_taker_* = taker buy/sell volume ratio.
        "top_trader_long_short_ratio_last": cur[3] if cur else None,
        "global_long_short_ratio_last": cur[4] if cur else None,
        "taker_long_short_ratio_last": cur[5] if cur else None,
        "oi_change_24h_percentile": None,
        "open_interest_positioning_available": int(cur is not None),
    }


def percentile_map(items):
    xs = sorted((float(v), key) for key, v in items if v is not None and math.isfinite(float(v)))
    n = len(xs)
    if not n:
        return {}
    result = {}
    i = 0
    while i < n:
        j = i + 1
        while j < n and xs[j][0] == xs[i][0]:
            j += 1
        avg_rank = (i + j - 1) / 2.0
        pct = 1.0 if n == 1 else avg_rank / (n - 1)
        for q in range(i, j):
            result[xs[q][1]] = pct
        i = j
    return result


def fmt(v):
    if v is None:
        return ""
    if isinstance(v, int):
        return str(v)
    return repr(float(v))


def process_month(month: str, rows, writer, counters):
    print(f"{month}: loading metrics for {len({r['symbol'] for r in rows})} symbols / {len(rows)} rows", flush=True)
    sources, archive_hits, archive_missing = load_month_sources(rows)
    by_anchor = defaultdict(list)
    for r in rows:
        by_anchor[int(r["anchor_t"])].append(r)

    monthly_available = 0
    monthly_oi24 = 0
    for anchor in sorted(by_anchor):
        batch = by_anchor[anchor]
        feats = {}
        for r in batch:
            s = r["symbol"]
            feats[s] = feature_row(anchor, sources.get(s, []))

        oi_pct = percentile_map((s, d["open_interest_change_24h"]) for s, d in feats.items())
        for s, d in feats.items():
            d["oi_change_24h_percentile"] = oi_pct.get(s)

        for r in batch:
            d = feats[r["symbol"]]
            out = dict(r)
            for c in NEW_COLS:
                out[c] = fmt(d[c])
                if d[c] is None:
                    counters["missing_by_feature"][c] += 1
            counters["rows"] += 1
            avail = int(d["open_interest_positioning_available"] == 1)
            counters["available_rows"] += avail
            monthly_available += avail
            oi24 = int(d["open_interest_change_24h"] is not None)
            counters["oi24_rows"] += oi24
            monthly_oi24 += oi24
            writer.writerow(out)

    n = len(rows)
    diag = {
        "month": month,
        "rows": n,
        "symbols": len({r["symbol"] for r in rows}),
        "metrics_archive_hits": archive_hits,
        "metrics_archive_404": archive_missing,
        "positioning_available_fraction": monthly_available / n if n else 0.0,
        "oi_change_24h_available_fraction": monthly_oi24 / n if n else 0.0,
    }
    counters["monthly"].append(diag)
    print(json.dumps(diag, sort_keys=True), flush=True)


def main():
    if not PARENT.exists():
        raise SystemExit(f"missing frozen Core Basis parent: {PARENT}")
    OUT.mkdir(parents=True, exist_ok=True)
    output = OUT / "oi_positioning_factor_panel.csv.gz"

    counters = {
        "rows": 0,
        "available_rows": 0,
        "oi24_rows": 0,
        "missing_by_feature": defaultdict(int),
        "monthly": [],
    }

    with gzip.open(PARENT, "rt", encoding="utf-8", newline="") as inf, gzip.open(output, "wt", encoding="utf-8", newline="", compresslevel=6) as outf:
        reader = csv.DictReader(inf)
        if not reader.fieldnames:
            raise RuntimeError("Core Basis parent has no header")
        if any(c in reader.fieldnames for c in NEW_COLS):
            raise RuntimeError("parent unexpectedly already contains OI/positioning columns")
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
                process_month(current_month, month_rows, writer, counters)
                month_rows = []
                current_month = month
            month_rows.append(r)
        if month_rows:
            process_month(current_month, month_rows, writer, counters)

    if counters["rows"] != 806043:
        raise RuntimeError(f"row-count mismatch: {counters['rows']} != 806043")

    summary = {
        "version": "universal_factor_zoo_v14_oi_positioning_panel_v1",
        "research_only": True,
        "parent_run_id": 34731409165,
        "parent_head_sha": "1b406deebc45f41da3f2f355ff94598750a2c4e5",
        "parent_artifact_id": 10310320849,
        "parent_artifact_digest": "sha256:741e87162ebdfcdaa9f487d6b487766efbd626fb1846247e55f69ff7bf0a26d6",
        "parent_rows_expected": 806043,
        "rows": counters["rows"],
        "open_interest_positioning_available_rows": counters["available_rows"],
        "open_interest_positioning_available_fraction": counters["available_rows"] / counters["rows"],
        "open_interest_change_24h_available_rows": counters["oi24_rows"],
        "open_interest_change_24h_available_fraction": counters["oi24_rows"] / counters["rows"],
        "missing_by_feature": dict(counters["missing_by_feature"]),
        "monthly_diagnostics": counters["monthly"],
        "metric_snapshot_max_age_minutes": 10,
        "field_mapping": {
            "top_trader_long_short_ratio_last": "sum_toptrader_long_short_ratio (top-trader POSITION ratio)",
            "global_long_short_ratio_last": "count_long_short_ratio (global ACCOUNT ratio)",
            "taker_long_short_ratio_last": "sum_taker_long_short_vol_ratio (taker buy/sell volume ratio)",
        },
        "strategy_selection_performed": False,
        "strategy_use_enabled": False,
        "future_return_labels_read": False,
        "strategy_outcomes_read": False,
        "final_holdout_read": False,
        "causality_rule": "current metrics create_time strictly before anchor; lag snapshots at-or-before target; max age 10 minutes",
        "source_family": "metrics",
    }

    (OUT / "summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True), encoding="utf-8")
    (OUT / "REPORT.md").write_text(
        "# Universal Factor Zoo v14 OI / Positioning Panel v1\n\n"
        f"- Rows: `{summary['rows']}`\n"
        f"- Current positioning available: `{summary['open_interest_positioning_available_fraction']:.4%}`\n"
        f"- 24h OI change available: `{summary['open_interest_change_24h_available_fraction']:.4%}`\n"
        "- Strategy selection: `false`\n"
        "- Strategy use: `false`\n"
        "- Future labels read: `false`\n"
        "- Final Holdout read: `false`\n",
        encoding="utf-8",
    )
    print(json.dumps({
        "rows": summary["rows"],
        "positioning_available_fraction": summary["open_interest_positioning_available_fraction"],
        "oi_change_24h_available_fraction": summary["open_interest_change_24h_available_fraction"],
        "missing_by_feature": summary["missing_by_feature"],
        "final_holdout_read": False,
    }, indent=2, sort_keys=True), flush=True)


if __name__ == "__main__":
    main()
