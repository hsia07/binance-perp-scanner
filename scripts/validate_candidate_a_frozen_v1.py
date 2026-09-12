#!/usr/bin/env python3
"""Frozen disjoint historical validation for Candidate A.

Research only. No order placement.

This script validates ONE candidate selected by the exploratory confluence lab and
must not tune thresholds based on this run.

Frozen candidate
----------------
- SHORT only, causal REARM_6H setup from causal_confluence_lab_v1
- entry mode: FAILED_RECLAIM
- event pump >= 20%
- must include Fib confluence
- all original causal setup requirements unchanged
- STATIC management
- baseline round-trip friction: 0.001

Validation period
-----------------
2021-09-12 00:00:00 UTC through 2023-09-12 00:00:00 UTC (end-exclusive),
which is strictly before the exploratory 1095-day window that began around
2023-09-13 on 2026-09-12.

Caveat: the universe remains the same current top-80 construction used by the
exploratory lab. Therefore this is temporally disjoint replication, but it does
not eliminate current-universe/survivorship bias. A future forward sample is
still required before execution use.
"""
from __future__ import annotations

import json
import random
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

import requests

from scripts.backtest_structure_confluence_v2 import fetch_15m, simulate
from scripts.backtest_structure_confluence_v3_2 import current_universe_meta, metric_rows
from scripts.causal_confluence_lab_v1 import build_mode_setups, stability, by_year

OUTDIR = Path("backtest_results/candidate_a_frozen_validation_v1")
START = datetime(2021, 9, 12, tzinfo=timezone.utc)
END = datetime(2023, 9, 12, tzinfo=timezone.utc)
START_MS = int(START.timestamp() * 1000)
END_MS = int(END.timestamp() * 1000)
TOP_N = 80
MIN_CURRENT_QV = 10_000_000.0
MIN_EVENT_QV = 5_000_000.0
ENTRY_MODE = "FAILED_RECLAIM"
PUMP_MIN = 0.20
BASE_COST = 0.001
COSTS = (0.001, 0.0015, 0.002, 0.003)
BOOT_ITERS = 20_000
SEED = 20260912


def metrics(rows):
    return metric_rows(rows) if rows else {"trades": 0}


def bootstrap_avg_r(rows):
    vals = [float(r["net_r"]) for r in rows]
    if not vals:
        return None
    rng = random.Random(SEED)
    n = len(vals)
    means = []
    for _ in range(BOOT_ITERS):
        means.append(sum(vals[rng.randrange(n)] for _ in range(n)) / n)
    means.sort()
    return {
        "iterations": BOOT_ITERS,
        "seed": SEED,
        "p2_5": means[int(0.025 * (BOOT_ITERS - 1))],
        "p50": means[int(0.50 * (BOOT_ITERS - 1))],
        "p97_5": means[int(0.975 * (BOOT_ITERS - 1))],
    }


def main():
    sess = requests.Session()
    sess.headers.update({"User-Agent": "candidate-a-frozen-validation-v1"})
    universe = current_universe_meta(sess, TOP_N, MIN_CURRENT_QV)
    rows_by_cost = {c: [] for c in COSTS}
    errors = []
    coverage = []

    for idx, meta in enumerate(universe, 1):
        sym = meta["symbol"]
        onboard = meta.get("onboard_date") or START_MS
        sym_start = max(START_MS, int(onboard))
        if sym_start >= END_MS:
            coverage.append({"symbol": sym, "eligible": False, "reason": "onboard_after_validation"})
            print(f"[{idx}/{len(universe)}] {sym}: no historical coverage", flush=True)
            continue
        try:
            bars = fetch_15m(sess, sym, sym_start, END_MS - 1)
            pairs = build_mode_setups(sym, bars, ENTRY_MODE, .15, MIN_EVENT_QV)
            frozen_pairs = [(s, ctx) for s, ctx in pairs if s.event_return >= PUMP_MIN and bool(s.fib)]
            coverage.append({
                "symbol": sym,
                "eligible": True,
                "bars": len(bars),
                "raw_failed_reclaim_setups": len(pairs),
                "frozen_setups": len(frozen_pairs),
            })
            for cost in COSTS:
                for setup, ctx in frozen_pairs:
                    res = simulate(setup, bars, "STATIC", cost)
                    if res is None:
                        continue
                    row = asdict(res)
                    row.update(ctx)
                    row.update({
                        "risk_pct": setup.risk_pct,
                        "event_t": setup.event_t,
                        "bos_t": setup.bos_t,
                        "year": datetime.fromtimestamp(setup.entry_t / 1000, tz=timezone.utc).year,
                    })
                    rows_by_cost[cost].append(row)
            print(
                f"[{idx}/{len(universe)}] {sym}: bars={len(bars)} raw={len(pairs)} frozen={len(frozen_pairs)}",
                flush=True,
            )
        except Exception as exc:
            errors.append({"symbol": sym, "error": repr(exc)})
            print(f"ERROR {sym}: {exc!r}", flush=True)

    base_rows = sorted(rows_by_cost[BASE_COST], key=lambda r: r["entry_t"])
    report = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "research_only": True,
        "order_placement": False,
        "frozen_before_validation": True,
        "selection_source": "Causal Confluence Lab v1 run 34692884261",
        "candidate": {
            "entry_mode": ENTRY_MODE,
            "pump_min": PUMP_MIN,
            "must_fib": True,
            "management": "STATIC",
            "base_cost": BASE_COST,
            "other_setup_rules": "unchanged from causal_confluence_lab_v1 build_mode_setups",
        },
        "validation_window": {
            "start_utc": START.isoformat(),
            "end_exclusive_utc": END.isoformat(),
            "temporal_overlap_with_exploratory_window": False,
        },
        "universe_caveat": "Current top-80 universe reused; survivorship/current-universe bias remains.",
        "errors": errors,
        "coverage": coverage,
        "baseline": metrics(base_rows),
        "by_year": by_year(base_rows) if base_rows else {},
        "stability": stability(base_rows) if base_rows else {},
        "bootstrap_avg_r_95ci": bootstrap_avg_r(base_rows),
        "cost_stress": {str(c): metrics(sorted(rows_by_cost[c], key=lambda r: r["entry_t"])) for c in COSTS},
        "symbols_with_trades": sorted({r["symbol"] for r in base_rows}),
    }
    OUTDIR.mkdir(parents=True, exist_ok=True)
    (OUTDIR / "summary.json").write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    print(json.dumps(report, indent=2, sort_keys=True), flush=True)
    return 0 if not errors else 2


if __name__ == "__main__":
    raise SystemExit(main())
