#!/usr/bin/env python3
"""Evaluate a small preregistered hypothesis list without search or selection.

All inputs end before the future Final Holdout.  The output is adaptive
diagnostic evidence only: every hypothesis is reported, and none is promoted
because it happens to rank first.
"""
from __future__ import annotations

import argparse
import hashlib
import heapq
import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from v17_usdt_environment import V17USDTEnv
from v18_block_bootstrap import (aggregate_entry_clusters, days_to_anchor_count,
                                 deterministic_seed, moving_block_plan)


SIX_HOURS_MS = 6 * 60 * 60 * 1000
STEP_MS = 15 * 60 * 1000
SUPPORTED_OPERATORS = {">=", "<="}


def timestamp_ms(value: str) -> int:
    return int(pd.Timestamp(value).timestamp() * 1000)


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def validate_spec(spec: dict) -> None:
    if spec.get("status") != "PREREGISTERED_ADAPTIVE_DIAGNOSTIC_ONLY":
        raise ValueError("screen must remain an adaptive diagnostic")
    boundary = spec["evidence_boundary"]
    if not (boundary["final_holdout_read"] is False and boundary["no_evolution"]
            and boundary["no_candidate_selection"]):
        raise ValueError("invalid evidence boundary")
    ids = [item["id"] for item in spec["hypotheses"]]
    if len(ids) != len(set(ids)) or not ids:
        raise ValueError("hypothesis ids must be non-empty and unique")
    for item in spec["hypotheses"]:
        if item["side"] not in ("long", "short") or not item["conditions"]:
            raise ValueError("invalid fixed hypothesis")
        for condition in item["conditions"]:
            if condition["operator"] not in SUPPORTED_OPERATORS:
                raise ValueError("unsupported condition operator")


def environment(data_root: Path) -> V17USDTEnv:
    return V17USDTEnv(
        "research_specs/universal_factor_zoo_v15_prereg_v1.json",
        "research_specs/universal_factor_zoo_v15_engine_implementation_v1.json",
        data_root,
        "research_specs/v15_input_lock_v1/environment_audit_summary.json",
        "research_specs/v17_v15_adapter_authorized_v1.json",
        "research_specs/v17_input_manifest_v1.json",
    )


def condition_mask(env: V17USDTEnv, conditions: list[dict]) -> np.ndarray:
    mask = env.valid.copy()
    for condition in conditions:
        factor = condition["factor"]
        if factor not in env.raw:
            raise ValueError(f"factor is not in the locked registry: {factor}")
        values = env.raw[factor]
        threshold = float(condition["value"])
        finite = np.isfinite(values)
        selected = values >= threshold if condition["operator"] == ">=" else values <= threshold
        mask &= finite & selected
    return mask


def fixed_genome(spec: dict, hypothesis: dict) -> dict:
    geometry = spec["exit_geometry"]
    return {
        "side": hypothesis["side"],
        "clauses": [],
        "stop_atr": float(geometry["stop_atr"]),
        "tp_atr": float(geometry["take_profit_atr"]),
        "hold_h": int(geometry["maximum_hold_hours"]),
    }


def admit_portfolio_rows(env: V17USDTEnv, eligible_mask: np.ndarray,
                         fold_mask: np.ndarray, genome: dict) -> np.ndarray:
    ordered = env.order[fold_mask[env.order] & eligible_mask[env.order]]
    if not len(ordered):
        return np.empty(0, dtype=np.int64)
    returns, durations = env.outcome(genome)
    max_positions = int(env.spec["search_execution"]["maximum_concurrent_positions_for_frozen_validation"])
    max_entries = int(env.spec["search_execution"]["maximum_new_entries_per_anchor"])
    active, exits, chosen = set(), [], []
    index = 0
    while index < len(ordered):
        anchor = int(env.t[ordered[index]])
        while exits and exits[0][0] <= anchor:
            _, symbol = heapq.heappop(exits)
            active.discard(symbol)
        end = index + 1
        while end < len(ordered) and env.t[ordered[end]] == anchor:
            end += 1
        capacity = min(max_entries, max(0, max_positions - len(exits)))
        added = 0
        for raw_row in ordered[index:end]:
            if added >= capacity:
                break
            row = int(raw_row)
            symbol = int(env.sym[row])
            value, duration = float(returns[row]), int(durations[row])
            if symbol in active or not math.isfinite(value) or duration <= 0:
                continue
            chosen.append(row)
            heapq.heappush(exits, (anchor + duration * STEP_MS, symbol))
            active.add(symbol)
            added += 1
        index = end
    return np.asarray(chosen, dtype=np.int64)


def fold_result(env: V17USDTEnv, spec: dict, hypothesis: dict,
                fold: dict, eligible_mask: np.ndarray) -> tuple[dict, tuple]:
    start, end = timestamp_ms(fold["start"]), timestamp_ms(fold["end"])
    if start % SIX_HOURS_MS or end % SIX_HOURS_MS or start >= end:
        raise ValueError("fold boundaries must align to the six-hour grid")
    genome = fixed_genome(spec, hypothesis)
    # Cashflows must remain strictly inside the fold.  The entry cutoff is
    # derived from the preregistered maximum hold and is never outcome-tuned.
    entry_cutoff = end - int(genome["hold_h"]) * 60 * 60 * 1000
    fold_mask = (env.t >= start) & (env.t < entry_cutoff)
    rows = admit_portfolio_rows(env, eligible_mask, fold_mask, genome)
    env.partition_windows[fold["id"]] = (start, end)
    metric = env.metrics(rows, genome, None, fold["id"])
    returns, _ = env.outcome(genome)
    values = returns[rows].astype(np.float64)
    zero_cost_returns, _ = env.outcome(genome, cost=0.0)
    zero_cost_values = zero_cost_returns[rows].astype(np.float64)
    grid = np.arange(start, end, SIX_HOURS_MS, dtype=np.int64)
    pnl, trades = aggregate_entry_clusters(grid, env.t[rows], values)
    config = spec["bootstrap"]
    plan = moving_block_plan(
        len(grid), days_to_anchor_count(int(config["block_days"]), int(spec["anchor_spacing_hours"])),
        int(config["resamples"]), deterministic_seed(config["world_id"], fold["id"]),
    )
    compact = {key: metric[key] for key in (
        "n", "effective_anchor_count", "expectancy_r", "profit_factor",
        "max_drawdown_r", "positive_month_fraction", "max_symbol_trade_share")}
    compact["entry_condition_rows"] = int((eligible_mask & fold_mask).sum())
    compact["zero_cost_expectancy_r_posthoc"] = (None if not len(zero_cost_values)
                                                   else float(zero_cost_values.mean()))
    compact["cost_drag_r_posthoc"] = (None if not len(values)
                                        else float(zero_cost_values.mean() - values.mean()))
    compact["plan_fingerprint"] = plan.fingerprint
    return compact, (pnl, trades, plan)


def stratified_bootstrap(parts: list[tuple], tail: float) -> dict:
    if not parts:
        raise ValueError("bootstrap requires folds")
    resamples = parts[0][2].resamples
    sampled_pnl = np.zeros(resamples, dtype=np.float64)
    sampled_trades = np.zeros(resamples, dtype=np.int64)
    total_pnl, total_trades = 0.0, 0
    for pnl, trades, plan in parts:
        if plan.resamples != resamples:
            raise ValueError("fold resample counts differ")
        sampled_pnl += pnl[plan.indices].sum(axis=1, dtype=np.float64)
        sampled_trades += trades[plan.indices].sum(axis=1, dtype=np.int64)
        total_pnl += float(pnl.sum())
        total_trades += int(trades.sum())
    estimates = np.full(resamples, -np.inf, dtype=np.float64)
    valid = sampled_trades > 0
    estimates[valid] = sampled_pnl[valid] / sampled_trades[valid]
    lcb = None if total_trades == 0 else float(np.quantile(estimates, tail, method="lower"))
    return {
        "expectancy_r": None if total_trades == 0 else total_pnl / total_trades,
        "bootstrap_lcb_expectancy_r": lcb,
        "zero_trade_resamples": int((~valid).sum()),
        "resamples": resamples,
    }


def evaluate(env: V17USDTEnv, spec: dict, hypothesis: dict) -> dict:
    eligible = condition_mask(env, hypothesis["conditions"])
    folds, bootstrap_parts = [], []
    for fold in spec["folds"]:
        result, part = fold_result(env, spec, hypothesis, fold, eligible)
        folds.append({"fold_id": fold["id"], **result})
        bootstrap_parts.append(part)
    aggregate = stratified_bootstrap(bootstrap_parts, float(spec["bootstrap"]["one_sided_lower_tail"]))
    aggregate["trades"] = int(sum(item["n"] for item in folds))
    aggregate["entry_anchors"] = int(sum(item["effective_anchor_count"] for item in folds))
    aggregate["positive_expectancy_folds"] = int(sum(item["expectancy_r"] > 0 for item in folds))
    aggregate["zero_cost_expectancy_r_posthoc"] = float(sum(
        item["zero_cost_expectancy_r_posthoc"] * item["n"] for item in folds
    ) / aggregate["trades"]) if aggregate["trades"] else None
    aggregate["cost_drag_r_posthoc"] = (None if aggregate["trades"] == 0 else
        aggregate["zero_cost_expectancy_r_posthoc"] - aggregate["expectancy_r"])
    gate = spec["diagnostic_gate"]
    requirements = {
        "enough_trades": aggregate["trades"] >= int(gate["aggregate_minimum_trades"]),
        "enough_entry_anchors": aggregate["entry_anchors"] >= int(gate["aggregate_minimum_entry_anchors"]),
        "each_fold_has_enough_anchors": all(item["effective_anchor_count"] >= int(gate["per_fold_minimum_entry_anchors"]) for item in folds),
        "enough_positive_folds": aggregate["positive_expectancy_folds"] >= int(gate["minimum_positive_expectancy_folds"]),
        "positive_bootstrap_lcb": aggregate["bootstrap_lcb_expectancy_r"] is not None and aggregate["bootstrap_lcb_expectancy_r"] > float(gate["aggregate_bootstrap_lcb_expectancy_r"]),
    }
    return {
        "id": hypothesis["id"], "rationale": hypothesis["rationale"],
        "side": hypothesis["side"], "conditions": hypothesis["conditions"],
        "folds": folds, "aggregate": aggregate, "requirements": requirements,
        "diagnostic_pass": bool(all(requirements.values())),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--spec", type=Path, default=Path("research_specs/fixed_economic_hypothesis_screen_v1.json"))
    parser.add_argument("--output", type=Path, default=Path("research_notes/fixed_economic_hypothesis_screen_v1_result.json"))
    args = parser.parse_args()
    spec = json.loads(args.spec.read_text(encoding="utf-8"))
    validate_spec(spec)
    env = environment(Path(spec["data_root"]))
    results = [evaluate(env, spec, hypothesis) for hypothesis in spec["hypotheses"]]
    payload = {
        "schema": 1, "status": "COMPLETE_ADAPTIVE_DIAGNOSTIC",
        "spec_id": spec["spec_id"], "spec_sha256": sha256(args.spec),
        "runner_sha256": sha256(Path(__file__).resolve()),
        "bootstrap_module_sha256": sha256(Path(__file__).with_name("v18_block_bootstrap.py")),
        "vector_cache_manifest_sha256": env.vector_cache_identity(),
        "input_integrity": env.integrity,
        "hypotheses_evaluated": len(results),
        "hypotheses_passing_diagnostic_gate": sum(item["diagnostic_pass"] for item in results),
        "selection_performed": False,
        "evolution_performed": False, "final_holdout_read": False,
        "results": results,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, indent=2, sort_keys=True, allow_nan=False) + "\n",
                           encoding="utf-8", newline="\n")
    print(json.dumps({"status": payload["status"], "passing": payload["hypotheses_passing_diagnostic_gate"], "total": len(results), "output": str(args.output)}, sort_keys=True))


if __name__ == "__main__":
    main()
