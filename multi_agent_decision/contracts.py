"""Single source of truth for the three exact output schemas (Parts C/E/J).
Plain dict builders + validators - no pydantic/jsonschema dependency,
sufficient for this fixed, flat-ish shape. Every other module imports the
field lists from here rather than restating them.
"""

from typing import Dict, List

SCHEMA_VERSION = "multi_agent_decision_v1"

PROPOSER_VERDICTS = {"PROPOSE", "ABSTAIN"}
DIRECTIONS = {"LONG", "SHORT", "NONE"}
BLIND_ASSESSMENTS = {"SUPPORTS", "CONFLICTS", "UNCERTAIN"}
CRITIC_VERDICTS = {"PASS", "WATCH", "VETO"}
DECISION_STATUSES = {
    "DECISION_PASS", "SHADOW_DECISION_PASS", "DECISION_WATCH",
    "DECISION_VETO", "DECISION_ABSTAIN", "DECISION_ERROR",
    # Not in the spec's Part J JSON example, but Part O's failure policy
    # explicitly lists "ABSTAIN/VETO/ERROR/DEFERRED" as the only allowed
    # failure outcomes, and Part N requires a budget-exhausted candidate
    # to defer rather than error - same precedent as strict_candidate_
    # gate's own DEFERRED final_status (also added beyond its initial
    # JSON example for the identical reason: budget-cut is not disqualified,
    # just not evaluated this run).
    "DECISION_DEFERRED",
}

PROPOSER_FIELDS = [
    "schema_version", "proposal_id", "candidate_id", "snapshot_id", "snapshot_hash",
    "gate_id", "gate_hash", "provider", "model", "created_at",
    "verdict", "direction", "thesis", "supporting_evidence", "opposing_evidence",
    "entry_reference", "invalidation_reference", "target_references", "expected_rr",
    "confidence_label", "missing_data_flags", "reason_codes", "proposal_hash",
]

CRITIC_FIELDS = [
    "schema_version", "critic_id", "candidate_id", "snapshot_id", "snapshot_hash",
    "gate_id", "gate_hash", "proposal_id", "provider", "model", "created_at",
    "blind_assessment", "final_verdict", "strongest_counterarguments", "structure_conflicts",
    "chase_risk", "rr_quality", "invalidation_quality", "execution_risk",
    "data_quality_concerns", "proposal_specific_critique", "reason_codes", "critic_hash",
]

DECISION_FIELDS = [
    "schema_version", "decision_id", "candidate_id", "gate_id", "gate_hash",
    "snapshot_id", "snapshot_hash", "proposal_id", "proposal_hash", "critic_id", "critic_hash",
    "source_mode", "final_status", "reason_codes", "created_at", "decision_hash",
]

# Not a top-level hashed/immutable record - just the Phase 1 (BLIND) critic
# result passed internally into Phase 2 (Part F). Validated minimally so a
# malformed blind-phase response fails closed before Phase 2 ever runs.
BLIND_RESULT_FIELDS = ["blind_assessment", "blind_risks", "blind_invalidation_concerns"]


def validate_blind_result(d: Dict) -> List[str]:
    errors = []
    if d.get("blind_assessment") not in BLIND_ASSESSMENTS:
        errors.append(f"invalid blind_assessment: {d.get('blind_assessment')!r}")
    for list_field in ("blind_risks", "blind_invalidation_concerns"):
        if not isinstance(d.get(list_field), (list, tuple)):
            errors.append(f"{list_field} must be a list")
    return errors


def build_proposer_decision(**fields) -> Dict:
    return {"schema_version": SCHEMA_VERSION, **{k: fields.get(k) for k in PROPOSER_FIELDS if k != "schema_version"}}


def build_critic_decision(**fields) -> Dict:
    return {"schema_version": SCHEMA_VERSION, **{k: fields.get(k) for k in CRITIC_FIELDS if k != "schema_version"}}


def build_reconciliation_decision(**fields) -> Dict:
    return {"schema_version": SCHEMA_VERSION, **{k: fields.get(k) for k in DECISION_FIELDS if k != "schema_version"}}


# ABSTAIN means there is no trade thesis - these fields are legitimately
# None/absent for an ABSTAIN verdict, never fabricated to satisfy a
# presence check.
_OPTIONAL_ON_ABSTAIN = {"entry_reference", "invalidation_reference", "target_references", "expected_rr"}


def validate_proposer_decision(d: Dict) -> List[str]:
    errors = []
    is_abstain = d.get("verdict") == "ABSTAIN"
    for key in PROPOSER_FIELDS:
        if key == "proposal_hash":
            continue  # not yet computed at validation time
        if key not in d or d[key] is None:
            if key in ("supporting_evidence", "opposing_evidence", "target_references", "missing_data_flags", "reason_codes"):
                continue  # empty list is valid, None is not - checked below
            if is_abstain and key in _OPTIONAL_ON_ABSTAIN:
                continue
            errors.append(f"missing/null required field: {key}")
    if d.get("verdict") not in PROPOSER_VERDICTS:
        errors.append(f"invalid verdict: {d.get('verdict')!r}")
    if d.get("direction") not in DIRECTIONS:
        errors.append(f"invalid direction: {d.get('direction')!r}")
    if d.get("verdict") == "PROPOSE" and d.get("direction") not in ("LONG", "SHORT"):
        errors.append("verdict=PROPOSE requires direction LONG or SHORT")
    if d.get("verdict") == "ABSTAIN" and d.get("direction") != "NONE":
        errors.append("verdict=ABSTAIN requires direction=NONE")
    for list_field in ("supporting_evidence", "opposing_evidence", "target_references", "missing_data_flags", "reason_codes"):
        if not isinstance(d.get(list_field), (list, tuple)):
            errors.append(f"{list_field} must be a list")
    return errors


def validate_critic_decision(d: Dict) -> List[str]:
    errors = []
    for key in CRITIC_FIELDS:
        if key == "critic_hash":
            continue
        if key not in d or d[key] is None:
            if key in ("strongest_counterarguments", "structure_conflicts", "data_quality_concerns", "proposal_specific_critique", "reason_codes"):
                continue
            errors.append(f"missing/null required field: {key}")
    if d.get("blind_assessment") not in BLIND_ASSESSMENTS:
        errors.append(f"invalid blind_assessment: {d.get('blind_assessment')!r}")
    if d.get("final_verdict") not in CRITIC_VERDICTS:
        errors.append(f"invalid final_verdict: {d.get('final_verdict')!r}")
    for list_field in ("strongest_counterarguments", "structure_conflicts", "data_quality_concerns", "proposal_specific_critique", "reason_codes"):
        if not isinstance(d.get(list_field), (list, tuple)):
            errors.append(f"{list_field} must be a list")
    return errors


def validate_reconciliation_decision(d: Dict) -> List[str]:
    errors = []
    for key in DECISION_FIELDS:
        if key == "decision_hash":
            continue
        if key == "reason_codes":
            if not isinstance(d.get("reason_codes"), (list, tuple)):
                errors.append("reason_codes must be a list")
            continue
        if key not in d or d[key] is None:
            errors.append(f"missing/null required field: {key}")
    if d.get("final_status") not in DECISION_STATUSES:
        errors.append(f"invalid final_status: {d.get('final_status')!r}")
    return errors
