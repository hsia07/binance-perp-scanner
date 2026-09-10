#!/usr/bin/env python3
"""Live verification (Part V) for REAL_PROPOSER_SHADOW_M1. Runs the real
pipeline (real OpenAI Proposer + real OpenAI Blind Critic, both phases)
against this milestone's own golden fixtures - never a fabricated live
candidate, matching the precedent already established by strict_candidate_
gate's and multi_agent_decision's own live-verify scripts. Never changes
any Stage1/strict-gate/prompt threshold to manufacture a particular
verdict.

Forces RPS_ENABLED=true in-process for this call only (does not touch the
real environment's own setting) - the real default stays OFF.

Writes:
  artifacts/ai_decision_experiment_manifest_v1.json
  artifacts/ai_shadow_decision_events.jsonl
  artifacts/real_proposer_shadow_live_run.json
  artifacts/real_proposer_shadow_cost_report.json
  artifacts/real_proposer_shadow_pipeline_report.json
  artifacts/stage1_v2_counterfactual_outcomes.jsonl (forward-outcome linkage view)
"""

import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from scanner import config as scanner_config

import real_proposer_shadow.config as rps_config
rps_config.SHADOW_PIPELINE_ENABLED = True
import real_proposer_shadow.pipeline as pipeline

from real_proposer_shadow import event_log, model_manifest
from real_proposer_shadow.counterfactual_outcomes import link_shadow_events_to_forward_outcomes
from multi_agent_decision import config as mad_config

from tests.real_proposer_shadow_golden_fixtures import (
    build_non_candidate_shadow_record, build_reject_shadow_step_inputs, build_run_shadow_step_inputs,
)


def main():
    out_dir = Path(scanner_config.ARTIFACTS_DIR)

    if not mad_config.OPENAI_API_KEY:
        print("WARNING: OPENAI_API_KEY not set in environment - cannot run the live verification.")
        return 1

    # Fresh event log for this verification run only, so the report
    # reflects exactly these 3 cases.
    run_events_path = str(out_dir / "ai_shadow_decision_events.jsonl")
    rps_config.get_event_log_path = lambda: run_events_path
    pipeline.config.get_event_log_path = lambda: run_events_path
    event_log.config.get_event_log_path = lambda: run_events_path
    pipeline.shadow_budget.config.get_event_log_path = lambda: run_events_path
    if Path(run_events_path).exists():
        Path(run_events_path).unlink()

    print(f"Model manifest unchanged: {model_manifest.verify_manifest_unchanged()}")
    print(f"Experiment ID: {model_manifest.MODEL_MANIFEST['experiment_id']}")

    # PRODUCTION_EVENT_STORE_ISOLATION_M1: this is a manual live-verify
    # script, never the authorized production writer - it must not touch
    # the real production strict_candidate_gate_seen_ids.jsonl. It also
    # never passes source_component to run_shadow_step below, so
    # store_guard.guard_write would deny it anyway if this were left
    # pointed at the production path; this isolated path additionally
    # keeps the run's own dedupe state (rps-live-N cases) from persisting
    # across separate manual invocations.
    live_verify_dedupe_path = str(out_dir / "live_verify_real_proposer_shadow_dedupe.jsonl")
    if Path(live_verify_dedupe_path).exists():
        os.remove(live_verify_dedupe_path)

    cases = [
        ("real_long_ai_ready", *build_run_shadow_step_inputs("RPSLIVELONGUSDT", "LONG", scan_id="rps-live-1")),
        ("real_short_ai_ready", *build_run_shadow_step_inputs("RPSLIVESHORTUSDT", "SHORT", scan_id="rps-live-2")),
        ("reject_case_never_reaches_ai", *build_reject_shadow_step_inputs("RPSLIVEREJECTUSDT", scan_id="rps-live-3")),
        ("non_candidate_never_reaches_ai", *build_non_candidate_shadow_record("RPSLIVEVETOUSDT", "VETO", scan_id="rps-live-4")),
    ]

    summaries = []
    t0 = time.time()
    for label, scan_id, records, btc, client, ts in cases:
        case_t0 = time.time()
        summary = pipeline.run_shadow_step(scan_id, records, btc, client, evaluated_at=ts, dedupe_path=live_verify_dedupe_path)
        summary["label"] = label
        summary["elapsed_seconds"] = round(time.time() - case_t0, 3)
        summaries.append(summary)
        print(json.dumps(summary, indent=2, default=str))
    total_elapsed = time.time() - t0

    events = event_log.read_shadow_events(run_events_path)

    pipeline_report = {
        "scanner_candidates_seen": sum(s["candidates_seen"] for s in summaries),
        "pre_gate_pass": sum(1 for e in events),  # every logged event passed both gate stages (rejects never reach event_log)
        "post_gate_pass": sum(1 for e in events),
        "ai_routed": len(events),
        "proposer_propose": sum(1 for e in events if (e.get("raw_decision") or {}).get("final_status") not in ("DECISION_ABSTAIN",) and e.get("proposer_telemetry", {}).get("ok")),
        "proposer_abstain": sum(1 for e in events if (e.get("raw_decision") or {}).get("final_status") == "DECISION_ABSTAIN"),
        "critic_pass": sum(1 for e in events if e.get("shadow_capped_status") in ("DECISION_PASS", "SHADOW_DECISION_PASS", "SHADOW_RESEARCH_DECISION_PASS")),
        "critic_watch": sum(1 for e in events if e.get("shadow_capped_status") == "DECISION_WATCH"),
        "critic_veto": sum(1 for e in events if e.get("shadow_capped_status") == "DECISION_VETO"),
        "decision_pass_capped": sum(1 for e in events if e.get("shadow_capped_status") in ("SHADOW_DECISION_PASS", "SHADOW_RESEARCH_DECISION_PASS")),
        "decision_watch": sum(1 for e in events if e.get("shadow_capped_status") == "DECISION_WATCH"),
        "decision_veto": sum(1 for e in events if e.get("shadow_capped_status") == "DECISION_VETO"),
        "decision_abstain": sum(1 for e in events if e.get("shadow_capped_status") == "DECISION_ABSTAIN"),
        "decision_error": sum(1 for e in events if e.get("shadow_capped_status") == "DECISION_ERROR"),
        "decision_deferred": sum(1 for e in events if e.get("shadow_capped_status") == "DECISION_DEFERRED"),
        "all_is_execution_eligible_false": all(e.get("is_execution_eligible") is False for e in events),
        "case_summaries": summaries,
        "total_elapsed_seconds": round(total_elapsed, 3),
    }
    with open(out_dir / "real_proposer_shadow_pipeline_report.json", "w", encoding="utf-8") as f:
        json.dump(pipeline_report, f, indent=2, sort_keys=True, default=str)

    total_input = sum((e.get("proposer_telemetry", {}).get("input_tokens") or 0) + (e.get("critic_blind_telemetry", {}).get("input_tokens") or 0) + (e.get("critic_review_telemetry", {}).get("input_tokens") or 0) for e in events)
    total_output = sum((e.get("proposer_telemetry", {}).get("output_tokens") or 0) + (e.get("critic_blind_telemetry", {}).get("output_tokens") or 0) + (e.get("critic_review_telemetry", {}).get("output_tokens") or 0) for e in events)
    total_cost = sum(e.get("total_estimated_cost_usd") or 0.0 for e in events)

    cost_report = {
        "model": mad_config.OPENAI_MODEL,
        "pricing_table_version": __import__("multi_agent_decision.pricing", fromlist=["PRICING_TABLE_VERSION"]).PRICING_TABLE_VERSION,
        "per_candidate": [
            {
                "candidate_id": e.get("candidate_id"),
                "proposer": e.get("proposer_telemetry"),
                "critic_blind": e.get("critic_blind_telemetry"),
                "critic_review": e.get("critic_review_telemetry"),
                "total_estimated_cost_usd": e.get("total_estimated_cost_usd"),
            }
            for e in events
        ],
        "total_input_tokens": total_input,
        "total_output_tokens": total_output,
        "total_estimated_cost_usd": round(total_cost, 6),
        "shadow_daily_budget_usd": rps_config.SHADOW_DAILY_OPENAI_BUDGET_USD,
    }
    with open(out_dir / "real_proposer_shadow_cost_report.json", "w", encoding="utf-8") as f:
        json.dump(cost_report, f, indent=2, sort_keys=True, default=str)

    live_run_report = {
        "cases": summaries,
        "total_events_logged": len(events),
        "total_estimated_cost_usd": round(total_cost, 6),
        "total_elapsed_seconds": round(total_elapsed, 3),
    }
    with open(out_dir / "real_proposer_shadow_live_run.json", "w", encoding="utf-8") as f:
        json.dump(live_run_report, f, indent=2, sort_keys=True, default=str)

    # Forward-outcome linkage view (never writes to the real
    # stage1_v2_forward_outcomes.jsonl - read-only join).
    v2_outcomes_path = str(out_dir / "stage1_v2_forward_outcomes.jsonl")
    links = link_shadow_events_to_forward_outcomes(events, v2_outcomes_path)
    with open(out_dir / "stage1_v2_counterfactual_outcomes.jsonl", "w", encoding="utf-8") as f:
        for link in links:
            f.write(json.dumps(link, sort_keys=True, default=str) + "\n")

    print(f"\nWrote pipeline report to {out_dir / 'real_proposer_shadow_pipeline_report.json'}")
    print(f"Wrote cost report to {out_dir / 'real_proposer_shadow_cost_report.json'}")
    print(f"Wrote live run report to {out_dir / 'real_proposer_shadow_live_run.json'}")
    print(f"Wrote forward-outcome linkage to {out_dir / 'stage1_v2_counterfactual_outcomes.jsonl'}")
    print(f"\nTotal estimated cost: ${total_cost:.6f} USD ({total_input} input / {total_output} output tokens)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
