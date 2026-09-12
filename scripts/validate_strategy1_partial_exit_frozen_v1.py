#!/usr/bin/env python3
"""Frozen temporal replication for Strategy 1 partial-exit policy.

RESEARCH ONLY. NO ORDER PLACEMENT.

The entry logic is frozen Strategy-1 Candidate A:
- SHORT only / FAILED_RECLAIM
- event pump >= 20%
- Fibonacci confluence required
- original causal setup rules unchanged

Exit policy was selected BEFORE this validation from the 2023-09-13..2026-09-12
partial-exit matrix:
- take 50% at +0.50R
- run the remaining 50% to +1.25R
- KEEP the original stop (no break-even move)
- 24h maximum horizon
- original cost model and adverse-first intrabar ordering

Validation uses the earlier 2021-09-12..2023-09-12 period, which is disjoint from
the exit-selection window. This period was previously used to validate the entry
hypothesis, so it is an independent EXIT-POLICY replication, not a fully pristine
strategy-level untouched sample. No parameters may be changed after seeing results.
"""
from __future__ import annotations

import json
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

from scripts.backtest_structure_confluence_v2 import fetch_15m
from scripts.backtest_structure_confluence_v3_2 import current_universe_meta
from scripts.causal_confluence_lab_v1 import build_mode_setups
from scripts.strategy1_partial_exit_matrix_v2 import simulate, metrics, by_year

OUTDIR = Path("backtest_results/strategy1_partial_exit_frozen_v1")
START = datetime(2021, 9, 12, tzinfo=timezone.utc)
END = datetime(2023, 9, 12, tzinfo=timezone.utc)
WARMUP = timedelta(days=14)
START_MS = int(START.timestamp() * 1000)
END_MS = int(END.timestamp() * 1000)
FETCH_START_MS = int((START - WARMUP).timestamp() * 1000)

TOP_N = 80
MIN_CURRENT_QV = 10_000_000.0
MIN_EVENT_QV = 5_000_000.0
ENTRY_MODE = "FAILED_RECLAIM"
PUMP_MIN = 0.20

SELECTED_NAME = "PART50_TP050_RUN_1_25R_KEEP"
SELECTED_CFG = {"kind": "partial", "fraction": 0.50, "runner": 1.25, "stop_mode": "KEEP"}
CONTROL_NAME = "CONTROL_STRUCTURAL"
CONTROL_CFG = {"kind": "single", "runner": "STRUCTURAL"}

BOOT_ITERS = 20_000
SEED = 20260912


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


def main() -> int:
    sess = requests.Session()
    sess.headers.update({"User-Agent": "strategy1-partial-exit-frozen-v1"})
    universe = current_universe_meta(sess, TOP_N, MIN_CURRENT_QV)

    selected_rows = []
    control_rows = []
    coverage = []
    errors = []

    for n, meta in enumerate(universe, 1):
        sym = meta["symbol"]
        onboard = int(meta.get("onboard_date") or FETCH_START_MS)
        sym_start = max(FETCH_START_MS, onboard)
        if sym_start >= END_MS:
            coverage.append({"symbol": sym, "eligible": False, "reason": "onboard_after_window"})
            continue
        try:
            bars = fetch_15m(sess, sym, sym_start, END_MS - 1)
            idx = {b.t: i for i, b in enumerate(bars)}
            pairs = build_mode_setups(sym, bars, ENTRY_MODE, .15, MIN_EVENT_QV)
            frozen = [
                (s, c) for s, c in pairs
                if START_MS <= s.entry_t < END_MS and s.event_return >= PUMP_MIN and bool(s.fib)
            ]
            for setup, _ctx in frozen:
                a = simulate(setup, bars, idx, SELECTED_NAME, SELECTED_CFG)
                b = simulate(setup, bars, idx, CONTROL_NAME, CONTROL_CFG)
                if a is not None:
                    selected_rows.append(a)
                if b is not None:
                    control_rows.append(b)
            coverage.append({
                "symbol": sym,
                "eligible": True,
                "bars": len(bars),
                "frozen_entries": len(frozen),
            })
            print(f"[{n}/{len(universe)}] {sym}: frozen={len(frozen)}", flush=True)
        except Exception as exc:
            errors.append({"symbol": sym, "error": repr(exc)})
            print(f"ERROR {sym}: {exc!r}", flush=True)

    selected_rows = sorted(selected_rows, key=lambda r: r["entry_t"])
    control_rows = sorted(control_rows, key=lambda r: r["entry_t"])
    sm = metrics(selected_rows)
    cm = metrics(control_rows)

    if sm.get("trades", 0) < 20:
        status = "INSUFFICIENT"
        passed = False
    else:
        control_avg = cm.get("avg_r")
        expectancy_ok = sm.get("avg_r") is not None and sm["avg_r"] > 0
        pf_ok = (sm.get("pf") or 0) > 1.0
        dd_ok = (cm.get("max_dd_r") or 0) > 0 and sm.get("max_dd_r", 999) <= 0.80 * cm["max_dd_r"]
        retention_ok = (
            control_avg is None or control_avg <= 0
            or (sm.get("avg_r") is not None and sm["avg_r"] >= 0.50 * control_avg)
        )
        passed = bool(not errors and expectancy_ok and pf_ok and dd_ok and retention_ok)
        status = "PASS" if passed else "FAIL"

    report = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "research_only": True,
        "order_placement": False,
        "frozen_before_validation": True,
        "validation_type": "temporally_disjoint_exit_policy_replication",
        "window": {"start": START.isoformat(), "end_exclusive": END.isoformat()},
        "entry": {
            "mode": ENTRY_MODE,
            "pump_min": PUMP_MIN,
            "must_fib": True,
            "other_rules": "unchanged Strategy-1 Candidate-A causal entry",
        },
        "selected_policy": {
            "name": SELECTED_NAME,
            "tp1_r": 0.50,
            "tp1_fraction": 0.50,
            "runner_r": 1.25,
            "runner_fraction": 0.50,
            "stop_mode": "KEEP original stop",
            "max_horizon_h": 24,
        },
        "control_policy": CONTROL_NAME,
        "errors": errors,
        "coverage": coverage,
        "selected": {
            "full": sm,
            "by_year": by_year(selected_rows),
            "bootstrap_avg_r_95ci": bootstrap_avg_r(selected_rows),
        },
        "control_structural": {
            "full": cm,
            "by_year": by_year(control_rows),
        },
        "pass_rule": {
            "min_trades": 20,
            "avg_r_gt": 0.0,
            "pf_gt": 1.0,
            "max_dd_at_most_fraction_of_structural": 0.80,
            "avg_r_retention_vs_positive_structural_min": 0.50,
        },
        "status": status,
        "passed": passed,
        "notes": [
            "The exit policy was selected only on the later 2023-09-13..2026-09-12 matrix.",
            "This earlier period was already viewed for entry validation, so this validates the exit policy, not a fully untouched end-to-end strategy.",
            "Current top-80 universe construction remains a survivorship/current-universe caveat.",
            "A failure is a failure; do not tune the exit thresholds from this result.",
        ],
    }
    OUTDIR.mkdir(parents=True, exist_ok=True)
    (OUTDIR / "summary.json").write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    print(json.dumps({
        "status": status,
        "passed": passed,
        "errors": errors,
        "selected": sm,
        "control": cm,
    }, indent=2), flush=True)
    return 0 if not errors else 2


if __name__ == "__main__":
    raise SystemExit(main())
