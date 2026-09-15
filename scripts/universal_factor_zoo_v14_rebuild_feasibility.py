#!/usr/bin/env python3
"""Development-only feasibility audit for rebuilding v14 outcomes from primitive events.

This audit deliberately does NOT simulate strategies and does NOT use the locked
Final Holdout for selection. It only inspects primitive events whose event AND
resolution timestamps are before the 2025-09-13 Final Holdout boundary.

Goal: determine whether the existing primitive event universe is large enough to
justify a unified causal bar-level rebuild and what raw data are still required.
"""
from __future__ import annotations

import csv
import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

PUMPS = Path("backtest_results/structure_v3_4/pump_events.csv")
V37 = Path("backtest_results/structure_v3_7/candidate_trades_v37.csv")
OUT = Path("backtest_results/universal_factor_zoo_v14_rebuild_feasibility")

START_MS = int(datetime(2023, 9, 13, tzinfo=timezone.utc).timestamp() * 1000)
FINAL_MS = int(datetime(2025, 9, 13, tzinfo=timezone.utc).timestamp() * 1000)
HOUR_MS = 3600 * 1000
SIX_HOURS_MS = 6 * HOUR_MS
DAY_MS = 24 * HOUR_MS


def i(v):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


def iso(ms):
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).isoformat() if ms is not None else None


def month_key(ms):
    d = datetime.fromtimestamp(ms / 1000, tz=timezone.utc)
    return f"{d.year:04d}-{d.month:02d}"


def merge_windows(windows):
    """Merge [start,end] windows separately per symbol."""
    by_sym = defaultdict(list)
    for sym, a, b in windows:
        by_sym[sym].append((a, b))
    merged = []
    for sym, arr in by_sym.items():
        arr.sort()
        ca = cb = None
        for a, b in arr:
            if ca is None:
                ca, cb = a, b
            elif a <= cb:
                cb = max(cb, b)
            else:
                merged.append((sym, ca, cb))
                ca, cb = a, b
        if ca is not None:
            merged.append((sym, ca, cb))
    return merged


def main():
    with PUMPS.open(newline="", encoding="utf-8") as fh:
        all_pumps = list(csv.DictReader(fh))

    # Strict development-only subset: both event and its 24h resolution must be known
    # before the locked Final Holdout begins.
    dev = []
    for r in all_pumps:
        et = i(r.get("event_t")); rt = i(r.get("resolution_t"))
        if et is None or rt is None:
            continue
        if START_MS <= et < FINAL_MS and rt < FINAL_MS:
            x = dict(r); x["event_t"] = et; x["resolution_t"] = rt
            dev.append(x)
    dev.sort(key=lambda x: (x["event_t"], x.get("symbol", "")))

    exact = {(r.get("symbol", "").upper(), r["event_t"]) for r in dev}
    blocks = {r["event_t"] // SIX_HOURS_MS for r in dev}
    months = Counter(month_key(r["event_t"]) for r in dev)
    years = Counter(str(datetime.fromtimestamp(r["event_t"] / 1000, tz=timezone.utc).year) for r in dev)
    symbols = Counter((r.get("symbol") or "").upper() for r in dev)
    outcomes = Counter(r.get("outcome") or "UNKNOWN" for r in dev)
    pump_bins = Counter()
    resolution_hours = []
    for r in dev:
        try: pr = float(r.get("pump_return") or 0.0)
        except ValueError: pr = 0.0
        if pr < .175: key = "15-17.5%"
        elif pr < .20: key = "17.5-20%"
        elif pr < .25: key = "20-25%"
        elif pr < .30: key = "25-30%"
        else: key = ">=30%"
        pump_bins[key] += 1
        resolution_hours.append((r["resolution_t"] - r["event_t"]) / HOUR_MS)

    # v3.7 development candidate timing coverage only. Do not inspect post-Final outcomes.
    v37_dev = []
    with V37.open(newline="", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            t = i(r.get("entry_t"))
            if t is not None and START_MS <= t < FINAL_MS:
                v37_dev.append((r.get("symbol", "").upper(), t))
    v37_blocks = {t // SIX_HOURS_MS for _, t in v37_dev}

    # Estimate bar-history acquisition required for a unified simulator.
    # A conservative event window gives 48h causal pre-history and 72h forward room
    # for confirmation/entry/management experiments. Overlapping windows are merged.
    raw_windows = []
    for r in dev:
        raw_windows.append(((r.get("symbol") or "").upper(), max(0, r["event_t"] - 48 * HOUR_MS), r["event_t"] + 72 * HOUR_MS))
    merged = merge_windows(raw_windows)
    merged_hours = sum((b - a) / HOUR_MS for _, a, b in merged)
    approx_15m_bars = int(round(merged_hours * 4))
    approx_1500bar_requests = int((approx_15m_bars + 1499) // 1500)

    # A neutral time-grid foundation is preferable for the later Universal Factor Zoo.
    # These are theoretical independent time anchors, not downloaded observations yet.
    dev_hours = (FINAL_MS - START_MS) / HOUR_MS
    theoretical_6h_market_blocks = int(dev_hours // 6)
    theoretical_12h_market_blocks = int(dev_hours // 12)

    missing_for_full_strategy_dna = [
        "15m OHLCV/quote-volume history around each event",
        "point-in-time tradable-universe and liquidity membership (including delisted contracts where obtainable)",
        "historical funding/basis/open-interest series with as-known timestamps",
        "portfolio concurrency information for overlapping positions",
        "raw bars required to recompute ATR/BOS/FVG/Fib/sweep/entry/SL/TP/management causally",
    ]

    result = {
        "version": "universal_factor_zoo_v14_rebuild_feasibility_v1",
        "research_only": True,
        "development_start_utc": iso(START_MS),
        "locked_final_holdout_start_utc": iso(FINAL_MS),
        "final_holdout_outcomes_read": False,
        "primitive_development_events": len(dev),
        "primitive_unique_symbol_time_events": len(exact),
        "primitive_development_6h_blocks": len(blocks),
        "development_months_with_events": len(months),
        "symbols": len(symbols),
        "top_symbol_share": (max(symbols.values()) / len(dev)) if dev else None,
        "v37_development_entries": len(v37_dev),
        "v37_development_6h_blocks": len(v37_blocks),
        "primitive_block_expansion_multiple_vs_v37_development": (len(blocks) / len(v37_blocks)) if v37_blocks else None,
        "primitive_blocks_not_shared_with_v37_entry_time_blocks": len(blocks - v37_blocks),
        "pump_return_bins": dict(pump_bins),
        "primitive_outcome_counts_development_only": dict(outcomes),
        "resolution_latency_hours": {
            "min": min(resolution_hours) if resolution_hours else None,
            "max": max(resolution_hours) if resolution_hours else None,
            "mean": (sum(resolution_hours) / len(resolution_hours)) if resolution_hours else None,
        },
        "bar_rebuild_estimate": {
            "raw_event_windows": len(raw_windows),
            "merged_symbol_windows": len(merged),
            "merged_symbol_hours": merged_hours,
            "approx_15m_bars": approx_15m_bars,
            "approx_minimum_1500_bar_requests": approx_1500bar_requests,
            "window_rule": "event_t - 48h through event_t + 72h; overlapping windows merged per symbol",
        },
        "neutral_universe_capacity": {
            "theoretical_6h_market_time_blocks_in_development": theoretical_6h_market_blocks,
            "theoretical_12h_market_time_blocks_in_development": theoretical_12h_market_blocks,
            "note": "Time-grid counts are capacity only. A later point-in-time universe builder must determine eligible symbols at each anchor without survivorship bias.",
        },
        "missing_for_full_strategy_dna": missing_for_full_strategy_dna,
        "go_no_go": {
            "primitive_pump_rebuild": "GO" if len(blocks) >= 1000 else "HOLD",
            "universal_factor_zoo": "HOLD",
            "reason": "Primitive pump events appear sufficient for a pump-conditioned expanded research habitat if development-only blocks >=1000, but a Universal factor zoo still needs a neutral decision universe and point-in-time raw factor data.",
        },
        "design_decision": [
            "Do not concatenate legacy candidate PnL rows: the event inventory showed no new candidate lineage beyond v3.7.",
            "Use primitive pump events as one specialized habitat, not as the universal mother population.",
            "Build the Universal mother population from neutral time/event anchors so non-pump strategies can evolve.",
            "Recompute all outcomes under one frozen causal bar-level simulator before any large factor search.",
        ],
    }

    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "summary.json").write_text(json.dumps(result, indent=2, sort_keys=True), encoding="utf-8")
    with (OUT / "development_primitive_counts_by_month.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh); w.writerow(["month", "event_count"])
        for k in sorted(months): w.writerow([k, months[k]])
    with (OUT / "development_primitive_counts_by_year.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh); w.writerow(["year", "event_count"])
        for k in sorted(years): w.writerow([k, years[k]])

    report = [
        "# Universal Factor Zoo v14 — Rebuild Feasibility",
        "",
        "Only events fully resolved before the locked Final Holdout boundary are included.",
        "",
        f"- Primitive development events: **{len(dev)}**",
        f"- Primitive development 6h blocks: **{len(blocks)}**",
        f"- v3.7 development 6h entry-time blocks: **{len(v37_blocks)}**",
        f"- Primitive/v3.7 block expansion: **{result['primitive_block_expansion_multiple_vs_v37_development']}x**",
        f"- Approx 15m bars for event-window rebuild after overlap merging: **{approx_15m_bars:,}**",
        f"- Primitive pump rebuild: **{result['go_no_go']['primitive_pump_rebuild']}**",
        f"- Universal Factor Zoo: **HOLD** until neutral mother population + point-in-time factor data exist.",
        "",
        "The primitive pump habitat can become a much larger specialized ecology, but it must not be mistaken for a universal market ecology.",
    ]
    (OUT / "REPORT.md").write_text("\n".join(report) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2, sort_keys=True), flush=True)


if __name__ == "__main__":
    main()
