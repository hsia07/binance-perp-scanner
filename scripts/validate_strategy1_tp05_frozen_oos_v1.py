#!/usr/bin/env python3
"""Frozen temporal replication for Strategy 1 pure TP0.50R exit.

RESEARCH ONLY. NO ORDER PLACEMENT.

Frozen entry hypothesis:
- SHORT only / FAILED_RECLAIM
- event pump >= 20%
- Fibonacci confluence required
- all other causal Strategy-1 Candidate-A setup rules unchanged

Frozen exit policy selected BEFORE this validation from the later
2023-09-13..2026-09-12 exploratory exit work:
- exit 100% at +0.50R
- keep original stop
- 24h maximum horizon
- adverse-first same-bar ordering

Validation window is the earlier 2021-09-12..2023-09-12 period, disjoint from
exit-policy selection. This is an independent EXIT-POLICY replication, not a
fully pristine end-to-end strategy validation because the entry hypothesis was
previously examined on this earlier period. No parameters may be changed after
seeing this result.
"""
from __future__ import annotations

import csv
import json
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

from scripts.backtest_structure_confluence_v2 import fetch_15m
from scripts.backtest_structure_confluence_v3_2 import current_universe_meta
from scripts.causal_confluence_lab_v1 import build_mode_setups
from scripts.strategy1_partial_exit_matrix_v2 import simulate, metrics, by_year

OUTDIR = Path("backtest_results/strategy1_tp05_frozen_oos_v1")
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
TP_R = 0.50
TP_NAME = "FROZEN_TP_0_50R"
TP_CFG = {"kind": "single", "runner": TP_R}
CONTROL_NAME = "CONTROL_STRUCTURAL"
CONTROL_CFG = {"kind": "single", "runner": "STRUCTURAL"}
COST_STRESS = [0.0010, 0.0015, 0.0020, 0.0030]
BASE_COST = 0.0010
BOOT_ITERS = 20_000
SEED = 20260913


def cost_r(setup, rate: float) -> float:
    risk = float(setup.stop) - float(setup.entry)
    return rate * float(setup.entry) / risk if risk > 0 else 0.0


def row_at_cost(row: dict, setup, rate: float) -> dict:
    out = dict(row)
    out["cost_rate"] = rate
    out["net_r"] = float(row["gross_r"]) - cost_r(setup, rate)
    return out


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


def write_csv(path: Path, rows: list[dict]):
    if not rows:
        return
    keys = list(rows[0].keys())
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=keys)
        w.writeheader()
        w.writerows(rows)


def main() -> int:
    sess = requests.Session()
    sess.headers.update({"User-Agent": "strategy1-tp05-frozen-oos-v1"})
    universe = current_universe_meta(sess, TOP_N, MIN_CURRENT_QV)

    tp_by_cost = {rate: [] for rate in COST_STRESS}
    control_by_cost = {rate: [] for rate in COST_STRESS}
    base_tp_rows = []
    base_control_rows = []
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
                if START_MS <= s.entry_t < END_MS
                and s.event_return >= PUMP_MIN
                and bool(s.fib)
            ]
            for setup, _ctx in frozen:
                tp_raw = simulate(setup, bars, idx, TP_NAME, TP_CFG)
                ctrl_raw = simulate(setup, bars, idx, CONTROL_NAME, CONTROL_CFG)
                if tp_raw is not None:
                    for rate in COST_STRESS:
                        tp_by_cost[rate].append(row_at_cost(tp_raw, setup, rate))
                    base_tp_rows.append(row_at_cost(tp_raw, setup, BASE_COST))
                if ctrl_raw is not None:
                    for rate in COST_STRESS:
                        control_by_cost[rate].append(row_at_cost(ctrl_raw, setup, rate))
                    base_control_rows.append(row_at_cost(ctrl_raw, setup, BASE_COST))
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

    base_tp_rows = sorted(base_tp_rows, key=lambda r: r["entry_t"])
    base_control_rows = sorted(base_control_rows, key=lambda r: r["entry_t"])
    for rate in COST_STRESS:
        tp_by_cost[rate] = sorted(tp_by_cost[rate], key=lambda r: r["entry_t"])
        control_by_cost[rate] = sorted(control_by_cost[rate], key=lambda r: r["entry_t"])

    tm = metrics(base_tp_rows)
    cm = metrics(base_control_rows)
    stress = {
        f"{rate:.4f}": {
            "tp05": metrics(tp_by_cost[rate]),
            "structural_control": metrics(control_by_cost[rate]),
        }
        for rate in COST_STRESS
    }

    # Pre-specified promotion screen. Do not change these thresholds after results.
    if tm.get("trades", 0) < 20:
        status = "INSUFFICIENT"
        passed = False
    else:
        base_pf_ok = (tm.get("pf") or 0.0) >= 1.20
        base_avg_ok = (tm.get("avg_r") or -999.0) > 0.0
        stress_avg_ok = (stress["0.0020"]["tp05"].get("avg_r") or -999.0) > 0.0
        dd_ok = tm.get("max_dd_r", 999.0) <= cm.get("max_dd_r", 999.0)
        passed = bool(not errors and base_pf_ok and base_avg_ok and stress_avg_ok and dd_ok)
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
            "name": TP_NAME,
            "tp_r": TP_R,
            "exit_fraction": 1.0,
            "stop_mode": "KEEP original stop",
            "max_horizon_h": 24,
            "same_bar_ordering": "adverse-first",
        },
        "base_cost_rate": BASE_COST,
        "cost_stress_rates": COST_STRESS,
        "errors": errors,
        "coverage": coverage,
        "tp05": {
            "full": tm,
            "by_year": by_year(base_tp_rows),
            "bootstrap_avg_r_95ci": bootstrap_avg_r(base_tp_rows),
        },
        "structural_control": {
            "full": cm,
            "by_year": by_year(base_control_rows),
        },
        "cost_stress": stress,
        "pass_rule_frozen_before_result": {
            "min_trades": 20,
            "base_pf_min": 1.20,
            "base_avg_r_gt": 0.0,
            "cost_0_002_avg_r_gt": 0.0,
            "max_dd_not_worse_than_structural_control": True,
        },
        "status": status,
        "passed": passed,
        "notes": [
            "TP0.50R was selected from later exploratory history before this earlier-period replication.",
            "The earlier window was previously viewed for entry validation, so this is not fully untouched end-to-end strategy evidence.",
            "Current top-80 universe construction remains a survivorship/current-universe caveat.",
            "A failure is a failure; do not retune TP after this result. Any new exit idea requires a new exploratory line and new validation data.",
        ],
    }

    OUTDIR.mkdir(parents=True, exist_ok=True)
    (OUTDIR / "summary.json").write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    write_csv(OUTDIR / "tp05_base_cost_rows.csv", base_tp_rows)
    write_csv(OUTDIR / "structural_control_base_cost_rows.csv", base_control_rows)

    print(json.dumps({
        "status": status,
        "passed": passed,
        "errors": errors,
        "tp05": tm,
        "control": cm,
        "cost_stress": {k: v["tp05"] for k, v in stress.items()},
    }, indent=2), flush=True)
    return 0 if not errors else 2


if __name__ == "__main__":
    raise SystemExit(main())
