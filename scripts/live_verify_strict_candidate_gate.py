#!/usr/bin/env python3
"""Live dry-run (Part T/24 completion-report requirement) for
STRICT_CANDIDATE_ELIGIBILITY_GATE_M1. Candidate-level only - never a
full-universe scan, and never any Stage1/Stage1 V2 threshold change to
manufacture a case.

Pulls from the already-accumulated, real
artifacts/stage1_v2_candidate_events.jsonl (V2/SHADOW candidates) and a
real artifacts/decision_snapshots/*.json (V1/PRODUCTION candidate), and
exercises:
  1. a real LONG (V2/SHADOW)
  2. a real SHORT (V2/SHADOW)
  3. a real rejection case (a real VETO/NO_CANDIDATE V2 event)
  4. a real stale case (a real, genuinely-old V1 decision_snapshot) +
     a duplicate case (re-gating the same LONG event a second time)
  5. a SHADOW candidate (every V2-origin case above already is one -
     Stage1 V2 is frozen/shadow-only for this whole project)

Writes artifacts/strict_candidate_gate_live_dry_run.json and
artifacts/strict_candidate_gate_resource_report.json.
"""

import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from scanner import config as scanner_config
from scanner.binance_client import BinanceClient
from scanner.universe import UniverseBuilder
from scanner_v2 import shadow as v2_shadow
from scanner_v2.calibration import event_log as v2_event_log
from strict_candidate_gate import evaluate_candidate, identity_adapter
from strict_candidate_gate.resource_budget import RoutingBudget
from ai_market_context import rate_limit as amc_rate_limit

EVENTS_PATH = Path(scanner_config.ARTIFACTS_DIR) / "stage1_v2_candidate_events.jsonl"
DECISION_SNAPSHOTS_DIR = Path(scanner_config.ARTIFACTS_DIR) / "decision_snapshots"


def _fetch_fresh_v2_events(client):
    """The previously-accumulated stage1_v2_candidate_events.jsonl has
    aged past MAX_CANDIDATE_AGE_MS between milestones (real elapsed
    wall-clock time in this session), so every record in it now correctly
    gets REJECT_STALE_CANDIDATE - which proves that check works, but can't
    also demonstrate the PASS path. To get genuinely current real
    candidates without touching any Stage1/Stage1 V2 threshold, this runs
    the SAME, already-frozen scanner_v2.shadow.run_shadow() the hourly
    pipeline already calls every run (scanner/runner.py Step 3b) - 1
    get_exchange_info call + 3 bulk endpoint calls, not a per-symbol scan.
    stage1_results is passed as {} (only used by shadow.py for an
    old_trigger COMPARISON field, never for V2's own scoring) so this
    intentionally skips running the separate, heavier per-symbol Stage1
    V1 scan, which this milestone doesn't need. Returns plain event dicts
    (build_event), never written to the real event log file."""
    universe = UniverseBuilder()
    exchange_info = client.get_exchange_info()
    if not exchange_info or not universe.parse_exchange_info(exchange_info):
        raise RuntimeError("failed to build universe for fresh V2 shadow pass")
    valid_symbols = universe.get_valid_symbols()
    scan_id = time.strftime("%Y-%m-%dT%H:%M:%S.000000Z", time.gmtime())
    v2_result = v2_shadow.run_shadow(valid_symbols, {}, client)
    events = [v2_event_log.build_event(scan_id, record, v2_result.get("btc_regime")) for record in v2_result["shadow_records"]]
    return events


def _load_v2_cases(events):
    real_long = real_short = real_vetoed = None
    for e in events:
        if real_long is None and e.get("candidate_status") == "CANDIDATE" and e.get("v2_direction") == "LONG" and e["symbol"] != "BTCUSDT":
            real_long = e
        elif real_short is None and e.get("candidate_status") == "CANDIDATE" and e.get("v2_direction") == "SHORT" and e["symbol"] != "BTCUSDT":
            real_short = e
        elif real_vetoed is None and e.get("candidate_status") in ("VETO", "NO_CANDIDATE"):
            real_vetoed = e
        if real_long and real_short and real_vetoed:
            break
    return real_long, real_short, real_vetoed


def _load_v1_case():
    files = sorted(DECISION_SNAPSHOTS_DIR.glob("*.json"))
    if not files:
        return None
    with open(files[0], encoding="utf-8") as f:
        return json.load(f)


def _run_one(label, raw, source_hint, client, routing_budget, dedupe_path):
    t0 = time.time()
    context_budget = amc_rate_limit.RequestBudget()
    record = evaluate_candidate(
        raw, source_hint, client, context_budget=context_budget, routing_budget=routing_budget, dedupe_path=dedupe_path,
    )
    elapsed = time.time() - t0
    summary = {
        "label": label,
        "candidate_id": record["candidate_id"],
        "source_hint": source_hint,
        "pre_context_status": record["pre_context"]["status"],
        "post_context_status": record["post_context"]["status"],
        "final_status": record["final_status"],
        "hard_vetoes": list(record["hard_vetoes"]),
        "gate_hash": record["gate_hash"],
        "context_snapshot_id": record["source"]["context_snapshot_id"],
        "context_fetch_count": context_budget.fetches_used,
        "elapsed_seconds": round(elapsed, 3),
    }
    return record, summary


def main():
    client = BinanceClient()

    print("Running a fresh Stage1 V2 shadow pass (1 exchange_info + 3 bulk calls) for genuinely current real candidates...")
    fresh_events = _fetch_fresh_v2_events(client)
    print(f"Got {len(fresh_events)} fresh shadow records.")
    real_long, real_short, real_vetoed = _load_v2_cases(fresh_events)
    v1_case = _load_v1_case()

    missing = [n for n, v in (("real_long", real_long), ("real_short", real_short), ("real_vetoed", real_vetoed), ("v1_case", v1_case)) if v is None]
    if missing:
        print(f"WARNING: could not find live cases for: {missing} - would need fixture fallback")
    routing_budget = RoutingBudget(max_builds=10)
    # PRODUCTION_EVENT_STORE_ISOLATION_M1 (Phase 3): this script is a
    # manual live-verify tool, never the authorized production writer
    # (strict_candidate_gate/store_guard.py) - it must never touch the
    # real production strict_candidate_gate_seen_ids.jsonl, even though it
    # deliberately re-gates the same real candidate twice to demonstrate
    # REJECT_DUPLICATE. That proof only needs the two calls in this one
    # process to share a dedupe log with each other, not to share the
    # real production store - so this script gets its own dedicated,
    # explicit diagnostic artifact path instead.
    dedupe_path = os.path.join(scanner_config.ARTIFACTS_DIR, "live_verify_strict_candidate_gate_dedupe.jsonl")
    if os.path.exists(dedupe_path):
        os.remove(dedupe_path)

    out_dir = Path(scanner_config.ARTIFACTS_DIR)
    records = {}
    summaries = []

    if real_long:
        record, summary = _run_one("real_long_shadow", real_long, identity_adapter.SOURCE_V2_SHADOW, client, routing_budget, dedupe_path)
        records["real_long_shadow"] = record
        summaries.append(summary)
        print(json.dumps(summary, indent=2))

        # Duplicate case: re-gate the exact same real event a second time.
        record_dup, summary_dup = _run_one("real_long_duplicate", real_long, identity_adapter.SOURCE_V2_SHADOW, client, routing_budget, dedupe_path)
        records["real_long_duplicate"] = record_dup
        summaries.append(summary_dup)
        print(json.dumps(summary_dup, indent=2))

    if real_short:
        record, summary = _run_one("real_short_shadow", real_short, identity_adapter.SOURCE_V2_SHADOW, client, routing_budget, dedupe_path)
        records["real_short_shadow"] = record
        summaries.append(summary)
        print(json.dumps(summary, indent=2))

    if real_vetoed:
        record, summary = _run_one("real_rejection_case", real_vetoed, identity_adapter.SOURCE_V2_SHADOW, client, routing_budget, dedupe_path)
        records["real_rejection_case"] = record
        summaries.append(summary)
        print(json.dumps(summary, indent=2))

    if v1_case:
        record, summary = _run_one("real_v1_stale_case", v1_case, identity_adapter.SOURCE_V1, client, routing_budget, dedupe_path)
        records["real_v1_stale_case"] = record
        summaries.append(summary)
        print(json.dumps(summary, indent=2))

    dry_run_report = {
        "candidate_count": len(summaries),
        "pre_pass": sum(1 for s in summaries if s["pre_context_status"] == "PASS"),
        "pre_reject": sum(1 for s in summaries if s["pre_context_status"] == "REJECT"),
        "context_builds": sum(1 for s in summaries if s["context_snapshot_id"] is not None),
        "post_pass": sum(1 for s in summaries if s["post_context_status"] == "PASS"),
        "post_reject": sum(1 for s in summaries if s["post_context_status"] == "REJECT"),
        "deferred": sum(1 for s in summaries if s["final_status"] == "DEFERRED"),
        "final_status_counts": {},
        "total_context_fetch_count": sum(s["context_fetch_count"] for s in summaries),
        "total_elapsed_seconds": round(sum(s["elapsed_seconds"] for s in summaries), 3),
        "cases": summaries,
    }
    for s in summaries:
        dry_run_report["final_status_counts"][s["final_status"]] = dry_run_report["final_status_counts"].get(s["final_status"], 0) + 1

    with open(out_dir / "strict_candidate_gate_live_dry_run.json", "w", encoding="utf-8") as f:
        json.dump(dry_run_report, f, indent=2, sort_keys=True, default=str)

    resource_report = {
        "routing_budget_max_builds": routing_budget.max_builds,
        "routing_budget_used": routing_budget.used,
        "routing_budget_remaining": routing_budget.remaining(),
        "per_case_context_fetch_counts": {s["label"]: s["context_fetch_count"] for s in summaries},
        "total_context_fetch_count": dry_run_report["total_context_fetch_count"],
        "total_elapsed_seconds": dry_run_report["total_elapsed_seconds"],
    }
    with open(out_dir / "strict_candidate_gate_resource_report.json", "w", encoding="utf-8") as f:
        json.dump(resource_report, f, indent=2, sort_keys=True)

    print(f"\nWrote dry-run report to {out_dir / 'strict_candidate_gate_live_dry_run.json'}")
    print(f"Wrote resource report to {out_dir / 'strict_candidate_gate_resource_report.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
