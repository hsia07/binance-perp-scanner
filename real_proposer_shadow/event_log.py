"""Append-only artifacts/ai_shadow_decision_events.jsonl (Part L). A
SEPARATE log from multi_agent_decision's own multi_agent_decisions.jsonl,
which run_multi_agent_decision still writes to unmodified, exactly once
per candidate - this module adds richer per-stage telemetry (proposer /
critic-blind / critic-review each broken out) without touching that
existing schema at all.
"""

import json
import os
from typing import Dict, List, Optional

from multi_agent_decision import hashing as mad_hashing
from multi_agent_decision import pricing as mad_pricing
from strict_candidate_gate import identity_adapter as scg_identity_adapter

from . import config, contracts, safety


def _infer_source_mode(gate_record: Dict) -> str:
    """Same mapping orchestrator.py's own _infer_source_mode uses -
    reimplemented locally (a 3-line pure function) rather than importing a
    private name across packages."""
    stage1_version = (gate_record.get("source") or {}).get("stage1_version")
    if stage1_version == scg_identity_adapter.SOURCE_V1:
        return scg_identity_adapter.PRODUCTION
    if stage1_version == scg_identity_adapter.SOURCE_V2_SHADOW:
        return scg_identity_adapter.SHADOW
    return "UNKNOWN"


def _telemetry_from_result(model: str, result) -> Dict:
    if result is None:
        return {"ok": None, "latency_ms": None, "input_tokens": None, "output_tokens": None, "error_code": None, "estimated_cost_usd": None}
    cost = mad_pricing.estimate_cost_usd(model, result.input_tokens, result.output_tokens)
    return {
        "ok": result.ok, "latency_ms": result.latency_ms,
        "input_tokens": result.input_tokens, "output_tokens": result.output_tokens,
        "error_code": result.error_code, "estimated_cost_usd": cost,
    }


def build_shadow_event(
    *, scan_id: str, gate_record: Dict, context_snapshot: Dict, raw_decision: Dict,
    proposer_wrapper, critic_wrapper, model_manifest_id: str, evaluated_at: str,
) -> Dict:
    candidate_id = gate_record.get("candidate_id")
    gate_id = gate_record.get("gate_id")
    source_mode = _infer_source_mode(gate_record)

    safety_fields = safety.enforce_shadow_only(raw_decision)

    proposer_telemetry = _telemetry_from_result(proposer_wrapper.model_name, proposer_wrapper.last_result)
    critic_blind_telemetry = _telemetry_from_result(critic_wrapper.model_name, critic_wrapper.last_blind_result)
    critic_review_telemetry = _telemetry_from_result(critic_wrapper.model_name, critic_wrapper.last_review_result)
    total_cost = sum(
        t.get("estimated_cost_usd") or 0.0
        for t in (proposer_telemetry, critic_blind_telemetry, critic_review_telemetry)
    )

    event = contracts.build_shadow_event(
        event_id=contracts.make_event_id(candidate_id, gate_id, evaluated_at),
        scan_id=scan_id,
        candidate_id=candidate_id,
        candidate_timestamp=gate_record.get("candidate_timestamp"),
        source_mode=source_mode,
        gate_id=gate_id, gate_hash=gate_record.get("gate_hash"),
        snapshot_id=context_snapshot.get("snapshot_id"), snapshot_hash=context_snapshot.get("snapshot_hash"),
        evaluated_at=evaluated_at,
        ai_decision_mode=safety_fields["ai_decision_mode"],
        is_execution_eligible=safety_fields["is_execution_eligible"],
        shadow_capped_status=safety_fields["shadow_capped_status"],
        raw_decision=dict(raw_decision),
        model_manifest_id=model_manifest_id,
        proposer_telemetry=proposer_telemetry,
        critic_blind_telemetry=critic_blind_telemetry,
        critic_review_telemetry=critic_review_telemetry,
        total_estimated_cost_usd=round(total_cost, 6),
        reason_codes=list(raw_decision.get("reason_codes", [])),
    )
    event["event_hash"] = contracts.compute_event_hash(event)
    return mad_hashing.deep_freeze(event)


def append_shadow_event(event: Dict, path: Optional[str] = None) -> None:
    path = path or config.get_event_log_path()
    safety.assert_never_execution_eligible(event)
    serialized = json.dumps(event, sort_keys=True, default=str)
    # Same redaction discipline as multi_agent_decision/audit.py - never
    # let a real API key or an OpenAI-shaped key string reach this log.
    from multi_agent_decision import config as mad_config
    if mad_config.OPENAI_API_KEY and mad_config.OPENAI_API_KEY in serialized:
        raise RuntimeError("refusing to write shadow event: contains the real OPENAI_API_KEY value")
    if "sk-" in serialized:
        raise RuntimeError("refusing to write shadow event: contains a potential API-key-shaped string")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(serialized + "\n")


def read_shadow_events(path: Optional[str] = None) -> List[Dict]:
    path = path or config.get_event_log_path()
    if not os.path.exists(path):
        return []
    events = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                events.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return events
