#!/usr/bin/env python3
"""Evaluate preregistered BTC-only fixed hypotheses without search or selection.

This runner deliberately reuses the already-disclosed fixed-screen machinery
(exit geometry, causal environment, portfolio admission, bootstrap, and gates)
while adding one binding universe restriction: only BTCUSDT rows may enter.
It is adaptive Development evidence only and never reads Final.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

import run_fixed_economic_hypothesis_screen_v1 as base


def validate_spec(spec: dict) -> None:
    base.validate_spec(spec)
    target = spec.get("target_symbol")
    if not isinstance(target, str) or not target.endswith("USDT"):
        raise ValueError("target_symbol must be one explicit USDT symbol")
    boundary = spec["evidence_boundary"]
    if boundary.get("gods_overlay_enabled") is not False:
        raise ValueError("baseline screen cannot enable Gods")
    successor = spec.get("successor_rule", {})
    if "STOP" not in successor.get("if_no_hypothesis_passes", ""):
        raise ValueError("failed baseline must have an explicit terminal stop rule")


def target_symbol_mask(env, target_symbol: str) -> np.ndarray:
    try:
        symbol_id = env.symnames.index(target_symbol)
    except ValueError as exc:
        raise ValueError(f"target symbol absent from locked Development substrate: {target_symbol}") from exc
    mask = env.sym == symbol_id
    if not np.any(mask & env.valid):
        raise ValueError(f"target symbol has no valid locked rows: {target_symbol}")
    return mask


def evaluate(env, spec: dict, hypothesis: dict, universe_mask: np.ndarray) -> dict:
    eligible = base.condition_mask(env, hypothesis["conditions"]) & universe_mask
    folds, bootstrap_parts = [], []
    for fold in spec["folds"]:
        result, part = base.fold_result(env, spec, hypothesis, fold, eligible)
        folds.append({"fold_id": fold["id"], **result})
        bootstrap_parts.append(part)

    aggregate = base.stratified_bootstrap(
        bootstrap_parts, float(spec["bootstrap"]["one_sided_lower_tail"])
    )
    aggregate["trades"] = int(sum(item["n"] for item in folds))
    aggregate["entry_anchors"] = int(sum(item["effective_anchor_count"] for item in folds))
    aggregate["positive_expectancy_folds"] = int(
        sum(
            item["expectancy_r"] is not None and item["expectancy_r"] > 0
            for item in folds
        )
    )
    zero_cost_total = sum(
        float(item["zero_cost_expectancy_r_posthoc"]) * int(item["n"])
        for item in folds
        if int(item["n"]) > 0 and item["zero_cost_expectancy_r_posthoc"] is not None
    )
    aggregate["zero_cost_expectancy_r_posthoc"] = (
        zero_cost_total / aggregate["trades"] if aggregate["trades"] else None
    )
    aggregate["cost_drag_r_posthoc"] = (
        None
        if aggregate["trades"] == 0
        or aggregate["zero_cost_expectancy_r_posthoc"] is None
        or aggregate["expectancy_r"] is None
        else aggregate["zero_cost_expectancy_r_posthoc"] - aggregate["expectancy_r"]
    )

    gate = spec["diagnostic_gate"]
    requirements = {
        "enough_trades": aggregate["trades"] >= int(gate["aggregate_minimum_trades"]),
        "enough_entry_anchors": aggregate["entry_anchors"]
        >= int(gate["aggregate_minimum_entry_anchors"]),
        "each_fold_has_enough_anchors": all(
            item["effective_anchor_count"] >= int(gate["per_fold_minimum_entry_anchors"])
            for item in folds
        ),
        "enough_positive_folds": aggregate["positive_expectancy_folds"]
        >= int(gate["minimum_positive_expectancy_folds"]),
        "positive_bootstrap_lcb": aggregate["bootstrap_lcb_expectancy_r"] is not None
        and aggregate["bootstrap_lcb_expectancy_r"]
        > float(gate["aggregate_bootstrap_lcb_expectancy_r"]),
    }
    return {
        "id": hypothesis["id"],
        "rationale": hypothesis["rationale"],
        "side": hypothesis["side"],
        "conditions": hypothesis["conditions"],
        "target_symbol": spec["target_symbol"],
        "folds": folds,
        "aggregate": aggregate,
        "requirements": requirements,
        "diagnostic_pass": bool(all(requirements.values())),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--spec",
        type=Path,
        default=Path("research_specs/btc_single_universe_fixed_screen_v1.json"),
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("research_notes/btc_single_universe_fixed_screen_v1_result.json"),
    )
    parser.add_argument(
        "--data-root",
        type=Path,
        default=None,
        help="Path-only override for the locked substrate location; research parameters remain those in the hashed spec.",
    )
    args = parser.parse_args()

    spec = json.loads(args.spec.read_text(encoding="utf-8"))
    validate_spec(spec)
    resolved_data_root = args.data_root if args.data_root is not None else Path(spec["data_root"])
    env = base.environment(resolved_data_root)
    universe = target_symbol_mask(env, spec["target_symbol"])
    results = [evaluate(env, spec, hypothesis, universe) for hypothesis in spec["hypotheses"]]

    payload = {
        "schema": 1,
        "status": "COMPLETE_ADAPTIVE_BTC_SINGLE_UNIVERSE_DIAGNOSTIC",
        "spec_id": spec["spec_id"],
        "spec_sha256": base.sha256(args.spec),
        "runner_sha256": base.sha256(Path(__file__).resolve()),
        "base_runner_sha256": base.sha256(
            Path(__file__).with_name("run_fixed_economic_hypothesis_screen_v1.py")
        ),
        "bootstrap_module_sha256": base.sha256(
            Path(__file__).with_name("v18_block_bootstrap.py")
        ),
        "vector_cache_manifest_sha256": env.vector_cache_identity(),
        "input_integrity": env.integrity,
        "data_root_override_used": args.data_root is not None,
        "target_symbol": spec["target_symbol"],
        "target_symbol_rows": int(universe.sum()),
        "target_symbol_valid_rows": int((universe & env.valid).sum()),
        "hypotheses_evaluated": len(results),
        "hypotheses_passing_diagnostic_gate": sum(item["diagnostic_pass"] for item in results),
        "selection_performed": False,
        "evolution_performed": False,
        "gods_overlay_evaluated": False,
        "final_holdout_read": False,
        "terminal_stop_if_none_pass": True,
        "results": results,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(payload, indent=2, sort_keys=True, allow_nan=False) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(
        json.dumps(
            {
                "status": payload["status"],
                "target_symbol": payload["target_symbol"],
                "passing": payload["hypotheses_passing_diagnostic_gate"],
                "total": len(results),
                "output": str(args.output),
            },
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    main()
