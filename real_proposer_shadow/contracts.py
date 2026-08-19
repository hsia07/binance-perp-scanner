"""Shape of one ai_shadow_decision_events.jsonl row. Plain dict builder,
same idiom as multi_agent_decision/contracts.py - no pydantic/jsonschema
dependency needed for this fixed shape.
"""

from typing import Dict, List

from multi_agent_decision import hashing as mad_hashing

SCHEMA_VERSION = "real_proposer_shadow_v1"

# Local to this package only - never added to
# multi_agent_decision.contracts.DECISION_STATUSES. See safety.py for why.
SHADOW_RESEARCH_DECISION_PASS = "SHADOW_RESEARCH_DECISION_PASS"

SHADOW_EVENT_FIELDS = [
    "schema_version", "event_id", "scan_id", "candidate_id", "candidate_timestamp", "source_mode",
    "gate_id", "gate_hash", "snapshot_id", "snapshot_hash", "evaluated_at",
    "ai_decision_mode", "is_execution_eligible", "shadow_capped_status", "raw_decision",
    "model_manifest_id", "proposer_telemetry", "critic_blind_telemetry", "critic_review_telemetry",
    "total_estimated_cost_usd", "reason_codes", "event_hash",
]

EVENT_HASH_EXCLUDED_KEYS = {"evaluated_at", "event_hash"}


def build_shadow_event(**fields) -> Dict:
    return {"schema_version": SCHEMA_VERSION, **{k: fields.get(k) for k in SHADOW_EVENT_FIELDS if k != "schema_version"}}


def validate_shadow_event(d: Dict) -> List[str]:
    errors = []
    for key in SHADOW_EVENT_FIELDS:
        if key == "event_hash":
            continue
        if key not in d or d[key] is None:
            if key in ("candidate_timestamp", "reason_codes"):
                continue  # candidate_timestamp may be unavailable for a malformed candidate; reason_codes may legitimately be empty
            errors.append(f"missing/null required field: {key}")
    if d.get("is_execution_eligible") is not False:
        errors.append("is_execution_eligible must always be exactly False")
    if d.get("ai_decision_mode") != "SHADOW_ONLY":
        errors.append("ai_decision_mode must always be exactly SHADOW_ONLY")
    return errors


def compute_event_hash(record: Dict) -> str:
    hashable = {k: v for k, v in record.items() if k not in EVENT_HASH_EXCLUDED_KEYS}
    return mad_hashing.content_hash(hashable)


def verify_event_hash(record: Dict) -> bool:
    return record.get("event_hash") == compute_event_hash(record)


def make_event_id(candidate_id: str, gate_id: str, evaluated_at: str) -> str:
    basis = "|".join([SCHEMA_VERSION, candidate_id or "", gate_id or "", evaluated_at or ""])
    return "rpsevt_" + mad_hashing.sha256_hex(basis.encode("utf-8"))[:32]
