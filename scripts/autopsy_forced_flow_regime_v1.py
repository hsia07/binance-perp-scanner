#!/usr/bin/env python3
"""Forced-flow v1 regime-drift autopsy.

Research-only diagnostic. No order placement and no parameter promotion.
The first forced-flow lab showed strong discovery performance but failed both
validation and final holdout. This script asks *why* using pre-specified slices,
without searching for a new best combination.

Focus entries: TAKER_FLIP_BOS and MICRO_BOS3, RR 2R and 3R.
Slices: side, symbol, BTC 30-day trend state, shock severity, OI-drop severity,
and the original funding/crowding/taker context booleans. Results are shown
separately for discovery / validation / final_holdout.
"""
from __future__ import annotations

import json
from bisect import bisect_right
from datetime import datetime, timezone
from pathlib import Path

from scripts.research_forced_flow_edge_v1 import (
    SYMBOLS, Bar, detect_cases, dt_to_ms, load_funding, load_klines, load_metrics,
    metric_rows, segment_of, simulate,
)

OUTDIR = Path("backtest_results/forced_flow_regime_autopsy_v1")
FOCUS_ENTRIES = ("TAKER_FLIP_BOS", "MICRO_BOS3")
FOCUS_RRS = (2.0, 3.0)
SEGMENTS = ("discovery", "validation", "final_holdout")


def btc_state(t: int, bars: list[Bar]):
    ts = [b.t for b in bars]
    j = bisect_right(ts, t) - 1
    if j < 0:
        return "UNKNOWN"
    j30 = bisect_right(ts, t - 30 * 24 * 60 * 60 * 1000) - 1
    if j30 < 0 or bars[j30].c <= 0:
        return "UNKNOWN"
    r = bars[j].c / bars[j30].c - 1
    if r >= 0.10:
        return "BTC_BULL30"
    if r <= -0.10:
        return "BTC_BEAR30"
    return "BTC_RANGE30"


def shock_bucket(x: float):
    if x >= 0.08:
        return "SHOCK_8P"
    if x >= 0.06:
        return "SHOCK_6_8"
    return "SHOCK_4_6"


def oi_bucket(x: float):
    if x >= 0.12:
        return "OI_12P"
    if x >= 0.08:
        return "OI_8_12"
    return "OI_4_8"


def grouped(rows, keys, min_n=1):
    groups = {}
    for r in rows:
        k = tuple(r[x] for x in keys)
        groups.setdefault(k, []).append(r)
    out = []
    for k, xs in groups.items():
        if len(xs) < min_n:
            continue
        out.append({"group": dict(zip(keys, k)), "metrics": metric_rows(xs)})
    out.sort(key=lambda x: (x["group"].get("segment", ""), -(x["metrics"].get("trades") or 0)))
    return out


def main():
    all_rows = []
    errors = []
    coverage = {}
    btc_bars = None

    for idx, sym in enumerate(SYMBOLS, 1):
        print(f"[{idx}/{len(SYMBOLS)}] loading {sym}", flush=True)
        try:
            bars = load_klines(sym)
            metrics = load_metrics(sym)
            funding = load_funding(sym)
            coverage[sym] = {"bars": len(bars), "metrics": len(metrics), "funding": len(funding)}
            if sym == "BTCUSDT":
                btc_bars = bars
            if not bars or not metrics:
                continue
            cases = detect_cases(sym, bars, metrics, funding)
            for case in cases:
                if case.entry_mode not in FOCUS_ENTRIES:
                    continue
                for rr in FOCUS_RRS:
                    row = simulate(case, bars, rr)
                    row["segment"] = segment_of(row["entry_t"])
                    row["btc_state"] = btc_state(row["event_t"], btc_bars) if btc_bars else "UNKNOWN"
                    row["shock_bucket"] = shock_bucket(row["shock_abs"])
                    row["oi_bucket"] = oi_bucket(row["oi_drop_abs"])
                    row["funding_ctx"] = "YES" if row["funding_aligned"] else "NO"
                    row["crowding_ctx"] = "YES" if row["crowding_aligned"] else "NO"
                    row["taker_extreme_ctx"] = "YES" if row["taker_extreme"] else "NO"
                    all_rows.append(row)
            print(f"{sym}: focus_rows={sum(1 for r in all_rows if r['symbol']==sym)}", flush=True)
        except Exception as exc:
            errors.append({"symbol": sym, "error": repr(exc)})
            print(f"ERROR {sym}: {exc!r}", flush=True)

    report = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "research_only": True,
        "order_placement": False,
        "purpose": "diagnose discovery-to-validation regime drift; not select a new strategy",
        "errors": errors,
        "coverage": coverage,
        "rows": len(all_rows),
        "tables": {
            "entry_rr_segment": grouped(all_rows, ["entry_mode", "target_rr", "segment"]),
            "entry_rr_segment_side": grouped(all_rows, ["entry_mode", "target_rr", "segment", "side"]),
            "entry_rr_segment_btc_state": grouped(all_rows, ["entry_mode", "target_rr", "segment", "btc_state"]),
            "entry_rr_segment_side_btc": grouped(all_rows, ["entry_mode", "target_rr", "segment", "side", "btc_state"]),
            "entry_rr_segment_shock": grouped(all_rows, ["entry_mode", "target_rr", "segment", "shock_bucket"]),
            "entry_rr_segment_oi": grouped(all_rows, ["entry_mode", "target_rr", "segment", "oi_bucket"]),
            "entry_rr_segment_funding": grouped(all_rows, ["entry_mode", "target_rr", "segment", "funding_ctx"]),
            "entry_rr_segment_crowding": grouped(all_rows, ["entry_mode", "target_rr", "segment", "crowding_ctx"]),
            "entry_rr_segment_taker_extreme": grouped(all_rows, ["entry_mode", "target_rr", "segment", "taker_extreme_ctx"]),
            "entry_rr_segment_symbol": grouped(all_rows, ["entry_mode", "target_rr", "segment", "symbol"]),
        },
    }

    # Compact drift summary for the two main entry modes at 2R/3R.
    compact = []
    for ent in FOCUS_ENTRIES:
        for rr in FOCUS_RRS:
            item = {"entry_mode": ent, "rr": rr}
            for seg in SEGMENTS:
                xs = [r for r in all_rows if r["entry_mode"] == ent and r["target_rr"] == rr and r["segment"] == seg]
                item[seg] = metric_rows(xs)
                item[f"{seg}_by_side"] = {
                    side: metric_rows([r for r in xs if r["side"] == side]) for side in ("LONG", "SHORT")
                }
                item[f"{seg}_by_btc_state"] = {
                    state: metric_rows([r for r in xs if r["btc_state"] == state])
                    for state in ("BTC_BULL30", "BTC_RANGE30", "BTC_BEAR30")
                }
            compact.append(item)
    report["compact"] = compact

    OUTDIR.mkdir(parents=True, exist_ok=True)
    (OUTDIR / "summary.json").write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    print(json.dumps({"errors": errors, "rows": len(all_rows), "compact": compact}, indent=2, sort_keys=True), flush=True)
    return 0 if not errors else 2


if __name__ == "__main__":
    raise SystemExit(main())
