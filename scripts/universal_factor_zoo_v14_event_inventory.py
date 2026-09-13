#!/usr/bin/env python3
"""Cross-version event inventory for Universal Factor Zoo v14.

Research-only audit. This script does NOT merge rows into the evolution dataset.
It measures how many distinct market/trade events already exist across frozen
backtest artifacts, how much they overlap v3.7, and whether the primitive pump
event universe is materially larger than the filtered candidate-trade universe.

Final holdout is not read or modified.
"""
from __future__ import annotations

import csv
import json
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

OUT = Path("backtest_results/universal_factor_zoo_v14_event_inventory")
SIX_HOURS_MS = 6 * 3600 * 1000

SOURCES = [
    ("structure_v1_trades", "candidate_like", Path("backtest_results/structure_v1/trades.csv")),
    ("structure_v2_setups", "setup_like", Path("backtest_results/structure_v2/setups.csv")),
    ("structure_v2_results", "candidate_like", Path("backtest_results/structure_v2/results.csv")),
    ("structure_v3_2_candidates", "candidate_like", Path("backtest_results/structure_v3_2/candidate_trades.csv")),
    ("structure_v3_3_candidates", "candidate_like", Path("backtest_results/structure_v3_3/candidate_trades_regime.csv")),
    ("structure_v3_4_candidates", "candidate_like", Path("backtest_results/structure_v3_4/candidate_trades_behavior.csv")),
    ("structure_v3_4_pump_events", "primitive_market_event", Path("backtest_results/structure_v3_4/pump_events.csv")),
    ("structure_v3_5_candidates", "candidate_like", Path("backtest_results/structure_v3_5/candidate_trades_v35.csv")),
    ("structure_v3_6_candidates", "candidate_like", Path("backtest_results/structure_v3_6/candidate_trades_autopsy.csv")),
    ("structure_v3_7_candidates", "reference_v37", Path("backtest_results/structure_v3_7/candidate_trades_v37.csv")),
]

TIME_COLUMNS = ("entry_t", "event_t", "setup_t", "signal_t", "timestamp", "time", "t")
SYMBOL_COLUMNS = ("symbol", "ticker", "asset")


def to_int(v):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


def pick_col(fieldnames, choices):
    fields = set(fieldnames or [])
    for c in choices:
        if c in fields:
            return c
    return None


def iso_ms(ms):
    if ms is None:
        return None
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).isoformat()


def load_source(name, role, path):
    if not path.exists():
        return {
            "name": name,
            "role": role,
            "path": str(path),
            "exists": False,
            "rows": 0,
            "valid_rows": 0,
            "exact_keys": set(),
            "blocks": set(),
            "symbols": set(),
            "min_t": None,
            "max_t": None,
            "time_column": None,
            "symbol_column": None,
        }
    with path.open(newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        time_col = pick_col(reader.fieldnames, TIME_COLUMNS)
        symbol_col = pick_col(reader.fieldnames, SYMBOL_COLUMNS)
        rows = valid = 0
        exact = set()
        blocks = set()
        symbols = set()
        min_t = max_t = None
        for r in reader:
            rows += 1
            if not time_col or not symbol_col:
                continue
            t = to_int(r.get(time_col))
            sym = (r.get(symbol_col) or "").strip().upper()
            if t is None or not sym:
                continue
            valid += 1
            exact.add((sym, t))
            blocks.add(t // SIX_HOURS_MS)
            symbols.add(sym)
            min_t = t if min_t is None else min(min_t, t)
            max_t = t if max_t is None else max(max_t, t)
    return {
        "name": name,
        "role": role,
        "path": str(path),
        "exists": True,
        "rows": rows,
        "valid_rows": valid,
        "exact_keys": exact,
        "blocks": blocks,
        "symbols": symbols,
        "min_t": min_t,
        "max_t": max_t,
        "time_column": time_col,
        "symbol_column": symbol_col,
    }


def main():
    sources = [load_source(*x) for x in SOURCES]
    by_name = {s["name"]: s for s in sources}
    ref = by_name["structure_v3_7_candidates"]
    ref_exact = ref["exact_keys"]
    ref_blocks = ref["blocks"]

    candidate_exact = set()
    candidate_blocks = set()
    candidate_symbols = set()
    setup_exact = set()
    setup_blocks = set()
    primitive_exact = set()
    primitive_blocks = set()
    primitive_symbols = set()

    rows_out = []
    for s in sources:
        if s["role"] in {"candidate_like", "reference_v37"}:
            candidate_exact |= s["exact_keys"]
            candidate_blocks |= s["blocks"]
            candidate_symbols |= s["symbols"]
        elif s["role"] == "setup_like":
            setup_exact |= s["exact_keys"]
            setup_blocks |= s["blocks"]
        elif s["role"] == "primitive_market_event":
            primitive_exact |= s["exact_keys"]
            primitive_blocks |= s["blocks"]
            primitive_symbols |= s["symbols"]
        rows_out.append({
            "name": s["name"],
            "role": s["role"],
            "path": s["path"],
            "exists": s["exists"],
            "rows": s["rows"],
            "valid_rows": s["valid_rows"],
            "unique_symbol_time_events": len(s["exact_keys"]),
            "unique_6h_blocks": len(s["blocks"]),
            "unique_symbols": len(s["symbols"]),
            "time_column": s["time_column"],
            "symbol_column": s["symbol_column"],
            "start_utc": iso_ms(s["min_t"]),
            "end_utc": iso_ms(s["max_t"]),
            "exact_overlap_with_v37": len(s["exact_keys"] & ref_exact),
            "new_exact_vs_v37": len(s["exact_keys"] - ref_exact),
            "block_overlap_with_v37": len(s["blocks"] & ref_blocks),
            "new_6h_blocks_vs_v37": len(s["blocks"] - ref_blocks),
        })

    candidate_new_exact = candidate_exact - ref_exact
    candidate_new_blocks = candidate_blocks - ref_blocks
    primitive_new_blocks = primitive_blocks - ref_blocks
    primitive_new_exact = primitive_exact - ref_exact

    summary = {
        "version": "universal_factor_zoo_v14_event_inventory_v1",
        "research_only": True,
        "final_holdout_modified": False,
        "warning": "Inventory only. Counts do not authorize merging heterogeneous source rows into one training dataset.",
        "reference_v37": {
            "exact_events": len(ref_exact),
            "six_hour_blocks": len(ref_blocks),
            "symbols": len(ref["symbols"]),
            "start_utc": iso_ms(ref["min_t"]),
            "end_utc": iso_ms(ref["max_t"]),
        },
        "candidate_like_union": {
            "exact_events": len(candidate_exact),
            "six_hour_blocks": len(candidate_blocks),
            "symbols": len(candidate_symbols),
            "additional_exact_events_vs_v37": len(candidate_new_exact),
            "additional_6h_blocks_vs_v37": len(candidate_new_blocks),
            "expansion_multiple_blocks_vs_v37": (len(candidate_blocks) / len(ref_blocks)) if ref_blocks else None,
        },
        "setup_like_union": {
            "exact_events": len(setup_exact),
            "six_hour_blocks": len(setup_blocks),
            "additional_6h_blocks_vs_v37": len(setup_blocks - ref_blocks),
        },
        "primitive_pump_event_universe": {
            "exact_events": len(primitive_exact),
            "six_hour_blocks": len(primitive_blocks),
            "symbols": len(primitive_symbols),
            "additional_exact_events_vs_v37": len(primitive_new_exact),
            "additional_6h_blocks_vs_v37": len(primitive_new_blocks),
            "block_overlap_with_candidate_union": len(primitive_blocks & candidate_blocks),
            "blocks_not_represented_in_candidate_union": len(primitive_blocks - candidate_blocks),
        },
        "interpretation": [
            "Candidate-like cross-version union is an upper bound until lineage equivalence and outcome comparability are proven.",
            "Primitive pump events can expand market-regime coverage, but they are not trade outcomes and must not be used as direct PnL samples.",
            "A safe v14 foundation should rebuild outcomes from primitive events with one frozen causal simulator rather than concatenate legacy strategy outputs.",
        ],
    }

    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True), encoding="utf-8")
    with (OUT / "source_inventory.csv").open("w", newline="", encoding="utf-8") as fh:
        fieldnames = list(rows_out[0].keys()) if rows_out else []
        w = csv.DictWriter(fh, fieldnames=fieldnames)
        w.writeheader()
        w.writerows(rows_out)

    report = [
        "# Universal Factor Zoo v14 — Event Inventory",
        "",
        "Research-only inventory. No legacy outputs were merged into the evolution training set.",
        "",
        f"- v3.7 reference: **{len(ref_exact)} exact events / {len(ref_blocks)} six-hour blocks**",
        f"- Cross-version candidate-like union: **{len(candidate_exact)} exact events / {len(candidate_blocks)} blocks**",
        f"- Candidate-like additional blocks vs v3.7: **{len(candidate_new_blocks)}**",
        f"- Primitive pump-event universe: **{len(primitive_exact)} exact events / {len(primitive_blocks)} blocks**",
        f"- Primitive pump blocks absent from candidate union: **{len(primitive_blocks - candidate_blocks)}**",
        "",
        "## Interpretation",
        "",
        "Legacy candidate CSVs are not independent samples merely because they came from different strategy versions.",
        "Primitive pump events are the cleaner expansion path: rebuild causal entries/exits/outcomes from them under one frozen simulator instead of concatenating old PnL rows.",
    ]
    (OUT / "REPORT.md").write_text("\n".join(report) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2, sort_keys=True), flush=True)


if __name__ == "__main__":
    main()
