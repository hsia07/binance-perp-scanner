#!/usr/bin/env python3
"""Execute one locked v17 world and atomically write its evidence record."""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from v17_usdt_environment import V17USDTEnv
from v17_certification_engine import JsonlTelemetry, SearchEngine, make_world_plan
from audit_v17_readiness import audit


def fake_mapping(env, seed):
    """Destroy factor/outcome association independently inside each partition."""
    rng = np.random.default_rng(seed)
    mapping = np.arange(env.n, dtype=np.int64)
    for partition in env.part.values():
        rows = np.flatnonzero(partition & env.valid)
        if len(rows) > 1:
            mapping[rows] = rng.permutation(rows)
    return mapping


def mapping_for(env, request):
    if request.transform == "identity":
        return None
    if request.transform in ("symbolwise_circular_outcome_shift", "within_month_outcome_permutation"):
        return env.nullmap(request.transform, request.transform_seed)
    if request.transform == "partitionwise_independent_outcome_permutation":
        return fake_mapping(env, request.transform_seed)
    raise ValueError("unknown transform: " + request.transform)


def atomic_json(path: Path, payload: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + f".{os.getpid()}.part")
    with temporary.open("x", encoding="utf-8") as stream:
        json.dump(payload, stream, indent=2, sort_keys=True, allow_nan=False)
        stream.write("\n"); stream.flush(); os.fsync(stream.fileno())
    os.replace(temporary, path)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--world", required=True)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--result-dir", type=Path, required=True)
    parser.add_argument("--event-dir", type=Path, required=True)
    parser.add_argument("--spec", type=Path, default=Path("research_specs/universal_factor_zoo_v17_certification_framework_v3.json"))
    parser.add_argument("--smoke", action="store_true", help="non-certifying 24-evaluation plumbing check")
    parser.add_argument("--engineering-diagnostic", action="store_true",
                        help="full-budget non-certifying diagnostic under an explicitly diagnostic spec")
    args = parser.parse_args()
    if args.smoke and args.engineering_diagnostic:
        raise SystemExit("--smoke and --engineering-diagnostic are mutually exclusive")
    spec = json.loads(args.spec.read_text())
    readiness = audit(spec, allow_diagnostic=args.engineering_diagnostic)
    if not args.smoke and not readiness["search_authorized"]:
        raise SystemExit("BLOCKED: v17 execution locks did not verify")
    requests = {x.world_id: x for x in make_world_plan(spec)}
    if args.world not in requests:
        raise SystemExit("world is not in locked plan")
    request = requests[args.world]
    env = V17USDTEnv(
        "research_specs/universal_factor_zoo_v15_prereg_v1.json",
        "research_specs/universal_factor_zoo_v15_engine_implementation_v1.json",
        args.data_root,
        "research_specs/v15_input_lock_v1/environment_audit_summary.json",
        "research_specs/v17_v15_adapter_authorized_v1.json",
        "research_specs/v17_input_manifest_v1.json",
    )
    if args.smoke:
        spec = json.loads(json.dumps(spec))
        spec["execution"].update({"evaluations_per_world": 24, "islands": 2,
                                  "population_per_island": 4, "generations": 3,
                                  "train_hall_of_fame_size": 8, "migration_every_generations": 2})
    mapping = mapping_for(env, request)
    event_path = args.event_dir / (request.world_id.replace(":", "-") + ".jsonl")
    engine = SearchEngine(env, spec, JsonlTelemetry(event_path))
    result = engine.random_search(request, mapping) if request.kind == "random" else engine.evolve(request, mapping)
    result["certifying_run"] = not args.smoke and not args.engineering_diagnostic
    result["engineering_diagnostic"] = bool(args.engineering_diagnostic)
    result["final_holdout_read"] = False
    atomic_json(args.result_dir / (request.world_id.replace(":", "-") + ".json"), result)
    print(json.dumps({"world": request.world_id, "status": result["status"],
                      "evaluations": result["actual_train_metric_calls"],
                      "certifying_run": result["certifying_run"]}, sort_keys=True))


if __name__ == "__main__":
    main()
