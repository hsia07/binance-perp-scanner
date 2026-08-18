"""Part L orchestration - builds every required report artifact from the
accumulated event/outcome logs. Handles the (expected, honest) case where
few or zero outcomes have matured yet - every section reports real n=0 /
INSUFFICIENT_SAMPLE / PENDING rather than omitting itself or fabricating
placeholder numbers.
"""

import json
import os
from datetime import datetime, timezone
from typing import Dict

from . import (
    baselines, bucket_analysis, data_quality, dedupe, event_log,
    feature_audit, outcome_filler, setup_family_analysis,
)


def _read_jsonl(path: str):
    if not os.path.exists(path):
        return []
    with open(path, "r", encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def _write_json(obj: Dict, path: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=2, sort_keys=True, default=str)


def generate_all_reports(events_path: str, outcomes_path: str, out_dir: str, client=None) -> Dict:
    """Fills any newly-matured outcomes (if `client` given - a live client
    is needed to fetch klines; pass None to skip filling and just report
    on whatever's already in outcomes_path), then regenerates every
    analysis artifact. Returns {"fill_summary":..., "artifact_paths":...}.
    """
    fill_summary = None
    if client is not None:
        fill_summary = outcome_filler.fill_pending_outcomes(events_path, outcomes_path, client)

    events = event_log.read_events(events_path)
    outcomes = _read_jsonl(outcomes_path)

    candidate_events_raw = [e for e in events if e.get("candidate_status") == "CANDIDATE"]
    candidate_events_deduped = dedupe.dedupe_events(events)

    # --- score bucket report (RAW + DE-DUPED, Part I) ---
    bucket_report = {
        "raw_observation": bucket_analysis.analyze_score_buckets(candidate_events_raw, outcomes),
        "deduped_event": bucket_analysis.analyze_score_buckets(candidate_events_deduped, outcomes),
        "dedupe_window_hours": dedupe.DEDUPE_WINDOW_HOURS,
    }
    bucket_path = os.path.join(out_dir, "stage1_v2_score_bucket_report.json")
    _write_json(bucket_report, bucket_path)

    # --- setup family report ---
    family_report = setup_family_analysis.analyze_setup_families(candidate_events_raw, outcomes)
    family_path = os.path.join(out_dir, "stage1_v2_setup_family_report.json")
    _write_json(family_report, family_path)

    # --- baseline comparison (Part F) ---
    partitions = baselines.partition_events(events)
    random_baseline_events = baselines.build_direction_matched_random_baseline(candidate_events_raw, events)
    baseline_outcomes_path = os.path.join(os.path.dirname(outcomes_path), "stage1_v2_baseline_outcomes.jsonl")
    baseline_fill_summary = None
    if client is not None and random_baseline_events:
        baseline_fill_summary = outcome_filler.fill_outcomes_for_events(
            random_baseline_events, baseline_outcomes_path, client
        )
    baseline_outcomes = _read_jsonl(baseline_outcomes_path)

    baseline_comparison = {
        "group_sizes": {k: len(v) for k, v in partitions.items()},
        "random_baseline_n": len(random_baseline_events),
        "random_baseline_seed": baselines.RANDOM_BASELINE_SEED,
        "groups": {
            group_name: bucket_analysis.analyze_score_buckets(group_events, outcomes)
            for group_name, group_events in partitions.items()
            if group_name in ("v2_candidates", "old_candidates", "v2_only", "old_only", "overlap")
        },
        "random_baseline": {
            horizon: bucket_analysis.horizon_stats([
                bucket_analysis.index_outcomes(baseline_outcomes).get(e["event_id"], {}).get(horizon)
                for e in random_baseline_events
            ])
            for horizon in ("15m", "1h", "4h", "12h", "24h")
        },
        "baseline_fill_summary": baseline_fill_summary,
    }
    baseline_path = os.path.join(out_dir, "stage1_v2_baseline_comparison.json")
    _write_json(baseline_comparison, baseline_path)

    # --- feature audit (Part H) ---
    feature_report = feature_audit.build_feature_audit_report(events, outcomes)
    feature_path = os.path.join(out_dir, "stage1_v2_feature_audit.json")
    _write_json(feature_report, feature_path)

    # --- data quality (Part J) ---
    dq_report = data_quality.build_data_quality_report(candidate_events_raw, outcomes)
    dq_report["raw_vs_deduped"] = {
        "raw_candidate_n": len(candidate_events_raw),
        "deduped_candidate_n": len(candidate_events_deduped),
    }
    dq_path = os.path.join(out_dir, "stage1_v2_data_quality_report.json")
    _write_json(dq_report, dq_path)

    return {
        "fill_summary": fill_summary,
        "baseline_fill_summary": baseline_fill_summary,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "artifact_paths": {
            "score_bucket_report": bucket_path,
            "setup_family_report": family_path,
            "baseline_comparison": baseline_path,
            "feature_audit": feature_path,
            "data_quality_report": dq_path,
        },
    }
