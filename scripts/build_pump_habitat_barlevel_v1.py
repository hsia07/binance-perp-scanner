#!/usr/bin/env python3
"""Build the preregistered pump_habitat_barlevel_v1 outcome matrix.

Research only. No orders. No strategy selection.

The script downloads Binance official public USD-M Futures 15m kline archives,
uses only primitive pump events whose complete 72h simulation window ends before
the locked 2025-09-13 Final Holdout boundary, and evaluates every preregistered
action template. The boundary month is loaded from daily archives only, so bytes
containing post-cutoff September-2025 bars are never downloaded.
"""
from __future__ import annotations

import csv
import io
import json
import math
import os
import statistics
import tempfile
import urllib.error
import urllib.request
import zipfile
from bisect import bisect_left
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path

SPEC_PATH = Path("research_specs/pump_habitat_barlevel_v1.json")
EVENTS_PATH = Path("backtest_results/structure_v3_4/pump_events.csv")
OUT = Path("backtest_results/pump_habitat_barlevel_v1")
BASE = "https://data.binance.vision/data/futures/um"
BAR_MS = 15 * 60 * 1000
HOUR_MS = 60 * 60 * 1000
DAY_MS = 24 * HOUR_MS
FINAL_MS = int(datetime(2025, 9, 13, tzinfo=timezone.utc).timestamp() * 1000)
START_MS = int(datetime(2023, 9, 13, tzinfo=timezone.utc).timestamp() * 1000)
BOUNDARY_MONTH = (2025, 9)
UA = "pump-habitat-barlevel-v1/1.0"


class Bar:
    __slots__ = ("t", "o", "h", "l", "c", "qv")
    def __init__(self, t, o, h, l, c, qv):
        self.t = int(t); self.o = float(o); self.h = float(h); self.l = float(l); self.c = float(c); self.qv = float(qv)


def i(v):
    try: return int(float(v))
    except (TypeError, ValueError): return None


def f(v):
    try: return float(v)
    except (TypeError, ValueError): return None


def month_iter(start_ms, end_ms):
    a = datetime.fromtimestamp(start_ms / 1000, tz=timezone.utc)
    b = datetime.fromtimestamp(end_ms / 1000, tz=timezone.utc)
    y, m = a.year, a.month
    while (y, m) <= (b.year, b.month):
        yield y, m
        m += 1
        if m == 13: y += 1; m = 1


def day_iter(start_ms, end_ms):
    a = datetime.fromtimestamp(start_ms / 1000, tz=timezone.utc).date()
    b = datetime.fromtimestamp(end_ms / 1000, tz=timezone.utc).date()
    d = a
    while d <= b:
        yield d
        d += timedelta(days=1)


def archive_url(symbol, key):
    kind = key[0]
    if kind == "month":
        _, y, m = key
        ym = f"{y:04d}-{m:02d}"
        fn = f"{symbol}-15m-{ym}.zip"
        return f"{BASE}/monthly/klines/{symbol}/15m/{fn}"
    _, y, m, d = key
    ymd = f"{y:04d}-{m:02d}-{d:02d}"
    fn = f"{symbol}-15m-{ymd}.zip"
    return f"{BASE}/daily/klines/{symbol}/15m/{fn}"


def required_keys(start_ms, end_ms):
    keys = []
    for y, m in month_iter(start_ms, end_ms):
        if (y, m) == BOUNDARY_MONTH:
            # Never download the September-2025 monthly archive because it contains
            # bytes from the locked Final Holdout. Only pre-cutoff daily files are allowed.
            month_start = int(datetime(y, m, 1, tzinfo=timezone.utc).timestamp() * 1000)
            lo = max(start_ms, month_start)
            hi = min(end_ms, FINAL_MS - 1)
            for d in day_iter(lo, hi):
                if d >= datetime(2025, 9, 13, tzinfo=timezone.utc).date():
                    continue
                keys.append(("day", d.year, d.month, d.day))
        else:
            keys.append(("month", y, m))
    return keys


def fetch_zip_rows(symbol, key):
    url = archive_url(symbol, key)
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            raw = r.read()
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return key, [], {"url": url, "status": 404}
        raise
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        members = zf.namelist()
        if len(members) != 1:
            raise RuntimeError(f"unexpected zip members {url}: {members}")
        text = zf.read(members[0]).decode("utf-8")
    rr = list(csv.reader(io.StringIO(text)))
    if rr and rr[0] and not rr[0][0].replace(".", "", 1).isdigit():
        rr = rr[1:]
    bars = []
    for x in rr:
        if len(x) < 8:
            continue
        try:
            t = int(float(x[0]))
            if t >= FINAL_MS:
                # Defensive: even daily boundary files may never contribute Final bars.
                continue
            bars.append(Bar(t, x[1], x[2], x[3], x[4], x[7]))
        except (ValueError, TypeError):
            continue
    return key, bars, {"url": url, "status": 200, "zip_bytes": len(raw), "rows": len(bars)}


def load_symbol_bars(symbol, events):
    need = set()
    for e in events:
        need.update(required_keys(e["event_t"] - 48 * HOUR_MS, e["event_t"] + 72 * HOUR_MS))
    results = []
    meta = []
    max_workers = min(8, max(1, len(need)))
    with ThreadPoolExecutor(max_workers=max_workers) as ex:
        futs = {ex.submit(fetch_zip_rows, symbol, k): k for k in sorted(need)}
        for fut in as_completed(futs):
            k, bars, m = fut.result()
            results.extend(bars); meta.append(m)
    dedup = {b.t: b for b in results if b.t < FINAL_MS}
    bars = [dedup[t] for t in sorted(dedup)]
    return bars, meta


def true_range(cur, prev_close):
    return max(cur.h - cur.l, abs(cur.h - prev_close), abs(cur.l - prev_close))


def atr14(bars, end_idx):
    # Only bars [end_idx-14, end_idx) are completed at decision time; TR for the
    # first bar needs one extra previous close.
    if end_idx < 15:
        return None
    start = end_idx - 14
    vals = []
    for k in range(start, end_idx):
        vals.append(true_range(bars[k], bars[k-1].c))
    return sum(vals) / len(vals) if vals else None


def return_n(bars, end_idx, n):
    if end_idx <= n or bars[end_idx-1].c <= 0 or bars[end_idx-1-n].c <= 0:
        return None
    return bars[end_idx-1].c / bars[end_idx-1-n].c - 1.0


def event_features(bars, first_idx, event):
    atr = atr14(bars, first_idx)
    prev = bars[first_idx-1] if first_idx > 0 else None
    qv_recent = sum(x.qv for x in bars[max(0, first_idx-4):first_idx])
    prior_chunks = []
    p0 = max(0, first_idx-100)
    for j in range(p0, max(p0, first_idx-4), 4):
        chunk = bars[j:min(j+4, first_idx-4)]
        if chunk: prior_chunks.append(sum(x.qv for x in chunk))
    qv_ratio = qv_recent / statistics.mean(prior_chunks) if prior_chunks and statistics.mean(prior_chunks) > 0 else None
    rets = []
    for k in range(max(1, first_idx-96), first_idx):
        if bars[k-1].c > 0 and bars[k].c > 0:
            rets.append(math.log(bars[k].c / bars[k-1].c))
    rv = statistics.stdev(rets) * math.sqrt(96) if len(rets) >= 2 else None
    return {
        "event_atr14": atr,
        "event_atr14_pct": (atr / prev.c) if atr is not None and prev and prev.c > 0 else None,
        "pre_1h_return": return_n(bars, first_idx, 4),
        "pre_4h_return": return_n(bars, first_idx, 16),
        "pre_24h_return": return_n(bars, first_idx, 96),
        "quotevol_1h_vs_prior_24h_ratio": qv_ratio,
        "realized_vol_24h": rv,
        "event_price_alignment_bps": ((prev.c / event["event_price"] - 1.0) * 10000.0) if prev and event["event_price"] > 0 else None,
    }


def entry_index(bars, times, event, side, module):
    first = bisect_left(times, event["event_t"])
    if first >= len(bars): return None
    if module == "NEXT_OPEN": return first
    event_atr = atr14(bars, first)
    if event_atr is None or event_atr <= 0: return None
    deadline = event["event_t"] + 24 * HOUR_MS
    for j in range(first, len(bars)-1):
        b = bars[j]
        if b.t >= deadline: break
        ok = False
        if module == "CONFIRM_0_5ATR":
            if side == "SHORT_REVERSAL": ok = b.c <= event["event_price"] - 0.5 * event_atr
            else: ok = b.c >= event["event_price"] + 0.5 * event_atr
        elif module == "BOS4" and j >= 4:
            prev4 = bars[j-4:j]
            if side == "SHORT_REVERSAL": ok = b.c < min(x.l for x in prev4)
            else: ok = b.c > max(x.h for x in prev4)
        if ok:
            return j + 1
    return None


def initial_stop(bars, idx, side, module):
    atr = atr14(bars, idx)
    if atr is None or atr <= 0 or idx < 8: return None, None
    entry = bars[idx].o
    if module == "ATR1_5": dist = 1.5 * atr; stop = entry + dist if side == "SHORT_REVERSAL" else entry - dist
    elif module == "ATR2_0": dist = 2.0 * atr; stop = entry + dist if side == "SHORT_REVERSAL" else entry - dist
    elif module == "SWING8_ATR0_25":
        prev8 = bars[idx-8:idx]
        stop = (max(x.h for x in prev8) + 0.25 * atr) if side == "SHORT_REVERSAL" else (min(x.l for x in prev8) - 0.25 * atr)
        dist = abs(stop - entry)
    else:
        raise ValueError(module)
    if dist <= 0: return None, None
    if side == "SHORT_REVERSAL" and stop <= entry: return None, None
    if side == "LONG_CONTINUATION" and stop >= entry: return None, None
    return stop, dist


def r_at_price(side, entry, px, risk):
    return ((entry - px) / risk) if side == "SHORT_REVERSAL" else ((px - entry) / risk)


def hits(side, bar, stop, target, one_r):
    if side == "SHORT_REVERSAL":
        return bar.h >= stop, bar.l <= target, bar.l <= one_r
    return bar.l <= stop, bar.h >= target, bar.h >= one_r


def simulate(bars, entry_idx, side, stop, risk, rr, management):
    entry = bars[entry_idx].o
    target = entry - rr * risk if side == "SHORT_REVERSAL" else entry + rr * risk
    one_r = entry - risk if side == "SHORT_REVERSAL" else entry + risk
    max_t = min(entry + 10**30, bars[entry_idx].t + 48 * HOUR_MS, FINAL_MS - BAR_MS)
    current_stop = stop
    activate_be_at = None
    partial_done = False
    realized = 0.0
    remaining = 1.0
    exit_t = bars[entry_idx].t
    outcome = "TIME"
    bars_held = 0

    for j in range(entry_idx, len(bars)):
        b = bars[j]
        if b.t > max_t: break
        bars_held += 1
        if activate_be_at is not None and j >= activate_be_at:
            current_stop = entry
            activate_be_at = None
        stop_hit, target_hit, one_hit = hits(side, b, current_stop, target, one_r)
        # Adverse-first whenever OHLC cannot resolve both boundaries in one bar.
        if stop_hit:
            realized += remaining * r_at_price(side, entry, current_stop, risk)
            exit_t = b.t + BAR_MS
            outcome = "BE" if abs(current_stop - entry) <= 1e-12 else "SL"
            remaining = 0.0
            break
        if target_hit:
            realized += remaining * rr
            exit_t = b.t + BAR_MS
            outcome = "TP_PARTIAL" if partial_done else "TP"
            remaining = 0.0
            break
        if management != "STATIC" and not partial_done and activate_be_at is None and one_hit:
            if management == "PART25_1R_BE":
                realized += 0.25
                remaining = 0.75
                partial_done = True
            # Protection begins only on the following bar.
            activate_be_at = j + 1

    if remaining > 0:
        # Last available close at or before 48h time limit.
        last = None
        for j in range(entry_idx, len(bars)):
            if bars[j].t <= max_t: last = bars[j]
            else: break
        if last is None: return None
        realized += remaining * r_at_price(side, entry, last.c, risk)
        exit_t = last.t + BAR_MS
        outcome = "TIME_PARTIAL" if partial_done else "TIME"

    return {
        "entry_t": bars[entry_idx].t,
        "exit_t": exit_t,
        "entry_price": entry,
        "initial_stop": stop,
        "target_price": target,
        "gross_r": realized,
        "outcome": outcome,
        "bars_held": bars_held,
    }


def net_r(gross_r, entry, risk, total_rate):
    return gross_r - (entry * total_rate / risk)


def main():
    spec = json.loads(SPEC_PATH.read_text(encoding="utf-8"))
    with EVENTS_PATH.open(newline="", encoding="utf-8") as fh:
        raw_events = list(csv.DictReader(fh))
    events = []
    for idx, r in enumerate(raw_events):
        et = i(r.get("event_t")); rt = i(r.get("resolution_t")); pr = f(r.get("pump_return")); ep = f(r.get("event_price"))
        sym = (r.get("symbol") or "").strip().upper()
        if None in (et, rt, pr, ep) or not sym: continue
        if et < START_MS or et + 72 * HOUR_MS >= FINAL_MS: continue
        if rt >= FINAL_MS or pr < 0.15: continue
        events.append({"event_id": f"{sym}:{et}", "symbol": sym, "event_t": et, "resolution_t": rt, "pump_return": pr, "event_price": ep})
    events.sort(key=lambda x: (x["symbol"], x["event_t"]))
    by_symbol = defaultdict(list)
    for e in events: by_symbol[e["symbol"]].append(e)

    OUT.mkdir(parents=True, exist_ok=True)
    matrix_path = OUT / "outcome_matrix.csv.gz"
    feature_path = OUT / "event_features.csv"
    import gzip
    matrix_fh = gzip.open(matrix_path, "wt", newline="", encoding="utf-8")
    matrix_fields = [
        "event_id","symbol","event_t","pump_return","side","entry_module","stop_module","target_rr","management",
        "entry_t","exit_t","entry_price","initial_stop","target_price","gross_r","net_r_base","net_r_cost_0_0015","net_r_cost_0_0020","outcome","bars_held"
    ]
    mw = csv.DictWriter(matrix_fh, fieldnames=matrix_fields); mw.writeheader()
    feature_rows = []
    stats = Counter()
    archive_meta = []
    outcome_counts = Counter()
    template_counts = Counter()
    symbol_failures = []

    for sn, (sym, evs) in enumerate(sorted(by_symbol.items()), 1):
        try:
            bars, meta = load_symbol_bars(sym, evs)
            archive_meta.extend({"symbol": sym, **m} for m in meta)
            times = [b.t for b in bars]
            for e in evs:
                first = bisect_left(times, e["event_t"])
                if first <= 0 or first >= len(bars):
                    stats["event_missing_boundary_bar"] += 1; continue
                if times[first] != e["event_t"]:
                    stats["event_boundary_gap"] += 1; continue
                feat = event_features(bars, first, e)
                feature_rows.append({**e, **feat})
                stats["events_processed"] += 1
                for side in spec["sides"]:
                    for em in spec["entry_modules"]:
                        ei = entry_index(bars, times, e, side, em)
                        if ei is None or ei >= len(bars) or bars[ei].t >= FINAL_MS:
                            stats["entry_not_triggered"] += 1; continue
                        for sm in spec["stop_modules"]:
                            stop, risk = initial_stop(bars, ei, side, sm)
                            if stop is None or risk is None or risk <= 0:
                                stats["invalid_stop"] += 1; continue
                            for rr in spec["target_rr"]:
                                for mgmt in spec["management_modules"]:
                                    z = simulate(bars, ei, side, stop, risk, float(rr), mgmt)
                                    if z is None: stats["simulation_missing"] += 1; continue
                                    base_rate = float(spec["friction"]["base_round_trip_rate"])
                                    n1 = net_r(z["gross_r"], z["entry_price"], risk, base_rate)
                                    n15 = net_r(z["gross_r"], z["entry_price"], risk, 0.0015)
                                    n20 = net_r(z["gross_r"], z["entry_price"], risk, 0.0020)
                                    row = {
                                        "event_id": e["event_id"], "symbol": sym, "event_t": e["event_t"], "pump_return": e["pump_return"],
                                        "side": side, "entry_module": em, "stop_module": sm, "target_rr": rr, "management": mgmt,
                                        **z, "net_r_base": n1, "net_r_cost_0_0015": n15, "net_r_cost_0_0020": n20,
                                    }
                                    mw.writerow(row)
                                    stats["matrix_rows"] += 1
                                    outcome_counts[z["outcome"]] += 1
                                    template_counts[f"{side}|{em}|{sm}|{rr}|{mgmt}"] += 1
            print(f"[{sn:02d}/{len(by_symbol):02d}] {sym}: events={len(evs)} bars={len(bars)} matrix_rows={stats['matrix_rows']}", flush=True)
        except Exception as ex:
            symbol_failures.append({"symbol": sym, "error": repr(ex)})
            print(f"ERROR {sym}: {ex!r}", flush=True)
    matrix_fh.close()

    feature_fields = [
        "event_id","symbol","event_t","resolution_t","pump_return","event_price","event_atr14","event_atr14_pct",
        "pre_1h_return","pre_4h_return","pre_24h_return","quotevol_1h_vs_prior_24h_ratio","realized_vol_24h","event_price_alignment_bps"
    ]
    with feature_path.open("w", newline="", encoding="utf-8") as fh:
        fw = csv.DictWriter(fh, fieldnames=feature_fields); fw.writeheader()
        for r in feature_rows: fw.writerow({k: r.get(k) for k in feature_fields})

    # Archive integrity without retaining raw bars.
    http_counts = Counter(str(x.get("status")) for x in archive_meta)
    downloaded_bytes = sum(int(x.get("zip_bytes", 0) or 0) for x in archive_meta)
    expected_templates = len(spec["sides"]) * len(spec["entry_modules"]) * len(spec["stop_modules"]) * len(spec["target_rr"]) * len(spec["management_modules"])
    summary = {
        "version": spec["version"],
        "research_only": True,
        "selection_performed": False,
        "final_holdout_bars_read": False,
        "eligible_events": len(events),
        "events_processed": stats["events_processed"],
        "symbols": len(by_symbol),
        "expected_templates_per_event": expected_templates,
        "matrix_rows": stats["matrix_rows"],
        "entry_not_triggered": stats["entry_not_triggered"],
        "invalid_stop": stats["invalid_stop"],
        "event_missing_boundary_bar": stats["event_missing_boundary_bar"],
        "event_boundary_gap": stats["event_boundary_gap"],
        "simulation_missing": stats["simulation_missing"],
        "outcome_counts": dict(outcome_counts),
        "archive_http_status_counts": dict(http_counts),
        "archive_downloaded_zip_bytes": downloaded_bytes,
        "archive_requests": len(archive_meta),
        "symbol_failures": symbol_failures,
        "event_price_alignment_abs_bps_median": statistics.median(abs(float(x["event_price_alignment_bps"])) for x in feature_rows if x.get("event_price_alignment_bps") is not None) if feature_rows else None,
        "anti_overfit": spec["anti_overfit"],
    }
    (OUT / "summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True), encoding="utf-8")
    (OUT / "archive_manifest.json").write_text(json.dumps(archive_meta, indent=2, sort_keys=True), encoding="utf-8")
    with (OUT / "template_coverage.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh); w.writerow(["template", "rows"])
        for k, v in sorted(template_counts.items()): w.writerow([k, v])
    report = [
        "# Pump Habitat Bar-Level v1",
        "",
        "Construction only; no strategy selection was performed.",
        "",
        f"- Eligible development events: **{len(events)}**",
        f"- Processed events: **{stats['events_processed']}**",
        f"- Outcome-matrix rows: **{stats['matrix_rows']}**",
        f"- Templates per fully-triggered event: **{expected_templates}**",
        f"- Symbol failures: **{len(symbol_failures)}**",
        f"- Final Holdout bars read: **False**",
        "",
        "The matrix is an immutable research substrate for later evolutionary search; it is not itself evidence of edge.",
    ]
    (OUT / "REPORT.md").write_text("\n".join(report) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2, sort_keys=True), flush=True)
    if symbol_failures or stats["events_processed"] < int(0.95 * len(events)):
        raise SystemExit(2)


if __name__ == "__main__":
    main()
