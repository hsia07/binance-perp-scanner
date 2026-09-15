#!/usr/bin/env python3
"""One-shot, fixed-plan v17 execution. Any failed world stops the generation."""
from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import os
import sys
import time
from multiprocessing import current_process
from dataclasses import asdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from v17_usdt_environment import V17USDTEnv
from run_v17_certification_world import atomic_json, mapping_for
from v17_certification_engine import (JsonlTelemetry, SearchEngine, aggregate, digest,
                                      make_world_plan, WorldRequest)
from v17_run_ledger import Ledger
from audit_v17_readiness import audit
from build_v17_vector_cache import verify as verify_vector_cache

ENV = SPEC = RESULT_DIR = EVENT_DIR = None


def file_sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def initialize(data_root, spec_path, result_dir, event_dir, stagger_seconds, initial_workers):
    global ENV, SPEC, RESULT_DIR, EVENT_DIR
    # Stagger large dataframe loads.  Deterministic per-worker offset; no RNG.
    identity = current_process()._identity
    # Replacement workers are naturally staggered by world completion.  Delay
    # only the initial cohort; otherwise every recycled worker would pay the
    # startup offset again.
    if identity and identity[-1] <= initial_workers:
        time.sleep((identity[-1] - 1) * stagger_seconds)
    SPEC = json.loads(Path(spec_path).read_text())
    RESULT_DIR, EVENT_DIR = Path(result_dir), Path(event_dir)
    ENV = V17USDTEnv(
        "research_specs/universal_factor_zoo_v15_prereg_v1.json",
        "research_specs/universal_factor_zoo_v15_engine_implementation_v1.json",
        data_root, "research_specs/v15_input_lock_v1/environment_audit_summary.json",
        "research_specs/v17_v15_adapter_authorized_v1.json",
        "research_specs/v17_input_manifest_v1.json")


def execute_world(payload):
    request = WorldRequest(**payload)
    mapping = mapping_for(ENV, request)
    events = EVENT_DIR / (request.world_id.replace(":", "-") + ".jsonl")
    engine = SearchEngine(ENV, SPEC, JsonlTelemetry(events))
    result = engine.random_search(request, mapping) if request.kind == "random" else engine.evolve(request, mapping)
    result.update(certifying_run=True, final_holdout_read=False)
    target = RESULT_DIR / (request.world_id.replace(":", "-") + ".json")
    atomic_json(target, result)
    return request.world_id, result["actual_train_metric_calls"], file_sha(target)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--run-root", type=Path, required=True)
    parser.add_argument("--workers", type=int, default=7)
    parser.add_argument("--predecessor")
    parser.add_argument("--review-artifact", type=Path)
    parser.add_argument("--spec", type=Path, default=Path("research_specs/universal_factor_zoo_v17_certification_framework_v2.json"))
    args = parser.parse_args()
    spec = json.loads(args.spec.read_text())
    maximum_workers = int(spec["execution"]["maximum_workers"])
    if args.workers < 1 or args.workers > maximum_workers:
        raise SystemExit(f"workers must be 1..{maximum_workers}")
    if bool(args.predecessor) != bool(args.review_artifact):
        raise SystemExit("--predecessor and --review-artifact must be supplied together")
    vector_cache = verify_vector_cache(
        args.data_root, spec["execution"]["vector_cache_manifest_sha256"])
    if vector_cache["matrix_sha256"] != spec["execution"]["vector_cache_matrix_sha256"]:
        raise SystemExit("vector cache matrix does not match locked specification")
    run_dir = args.run_root / args.run_id
    # Existing directories are never treated as resumable evidence.
    run_dir.mkdir(parents=True, exist_ok=False)
    results, events = run_dir / "results", run_dir / "events"
    results.mkdir(); events.mkdir()
    plan = make_world_plan(spec)
    readiness = audit(spec)
    if not readiness["search_authorized"]:
        raise SystemExit("BLOCKED: v17 execution locks did not verify")
    spec_hash = file_sha(args.spec)
    manifest = {"run_id": args.run_id, "status": "LOCKED_BEFORE_EXECUTION",
                 "spec_sha256": spec_hash, "world_count": len(plan),
                 "workers": args.workers,
                 "worker_initialization_stagger_seconds": int(
                     spec["execution"]["worker_initialization_stagger_seconds"]),
                 "world_plan_hash": digest([asdict(x) for x in plan]),
                "worlds": [asdict(x) for x in plan], "final_holdout_read": False,
                "vector_cache": vector_cache}
    atomic_json(run_dir / "locked_run_manifest.json", manifest)
    # One protected ledger per run root makes STOPPED visible across separate
    # run directories.  A successor must explicitly name its predecessor and
    # an exact reviewed artifact.
    ledger = Ledger(args.run_root / "generation_ledger.sqlite")
    if args.predecessor:
        ledger.register_successor(args.run_id, spec_hash, args.predecessor, args.review_artifact)
    else:
        ledger.register(args.run_id, spec_hash)
    ledger.transition(args.run_id, spec_hash, "REGISTERED", "RUNNING")
    completed = []
    try:
        with concurrent.futures.ProcessPoolExecutor(
                max_workers=args.workers, initializer=initialize,
                initargs=(str(args.data_root), str(args.spec), str(results), str(events),
                          int(spec["execution"]["worker_initialization_stagger_seconds"]),
                          args.workers)) as pool:
            futures = {pool.submit(execute_world, asdict(request)): request.world_id for request in plan}
            for future in concurrent.futures.as_completed(futures):
                completed.append(future.result())
                print(json.dumps({"event": "world_complete", "world": completed[-1][0],
                                  "done": len(completed), "total": len(plan),
                                  "evaluations": completed[-1][1]}, sort_keys=True), flush=True)
        records = [json.loads(path.read_text()) for path in sorted(results.glob("*.json"))]
        decision = aggregate(records, spec)
        decision.update(run_id=args.run_id, spec_sha256=spec_hash,
                        total_train_metric_calls=sum(x["actual_train_metric_calls"] for x in records),
                        final_holdout_read=False, deployment_certified=False)
        atomic_json(run_dir / "development_certificate.json", decision)
        ledger.transition(args.run_id, spec_hash, "RUNNING", "COMPLETED")
        print(json.dumps(decision, indent=2, sort_keys=True))
    except BaseException:
        try: ledger.transition(args.run_id, spec_hash, "RUNNING", "STOPPED")
        finally: ledger.db.close()
        raise
    ledger.db.close()


if __name__ == "__main__": main()
