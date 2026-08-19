"""run_multi_agent_decision (Part B) - the ONLY public entry point this
package exposes. Orchestrates: input-boundary verification -> budget
check -> Proposer -> (ABSTAIN short-circuit) -> Critic Phase 1 BLIND ->
Critic Phase 2 PROPOSAL REVIEW -> Reconciliation -> audit log.

Structurally cannot produce a trading conclusion: no field anywhere is
ever a BUY/SELL/position_size/leverage/stop/take-profit value. Any
exception anywhere in this flow is caught at the outer boundary and
converted to a DECISION_ERROR record - this function must never raise,
never crash a caller, and never mutate the gate_record/context_snapshot
it was given (Part O: no failure path can ever produce PASS).
"""

from datetime import datetime, timezone
from typing import Dict, Optional

from ai_market_context import identity as amc_identity
from ai_market_context import schema as amc_schema
from strict_candidate_gate import hashing as scg_hashing
from strict_candidate_gate import identity_adapter as scg_identity_adapter

from . import audit, contracts, hashing, reconciliation, reason_codes as rc

ELIGIBLE_FINAL_STATUSES = {"AI_READY", "SHADOW_AI_READY"}


def _infer_source_mode(gate_record: Dict) -> str:
    stage1_version = (gate_record.get("source") or {}).get("stage1_version")
    if stage1_version == scg_identity_adapter.SOURCE_V1:
        return scg_identity_adapter.PRODUCTION
    if stage1_version == scg_identity_adapter.SOURCE_V2_SHADOW:
        return scg_identity_adapter.SHADOW
    return "UNKNOWN"


def _error_result(gate_record: Dict, context_snapshot: Dict, source_mode: str, created_at: str, code: str) -> Dict:
    decision = reconciliation.reconcile(None, None, gate_record, context_snapshot, source_mode, created_at, proposer_error_code=code)
    audit.append_record(audit.build_audit_entry(
        candidate_id=gate_record.get("candidate_id"), gate_record=gate_record, context_snapshot=context_snapshot,
        proposal=None, critic=None, decision=decision, provider="NONE", model="NONE",
        latency_ms=0.0, input_tokens=None, output_tokens=None, created_at=created_at,
    ))
    return decision


def _process_proposer_output(proposer_result, context_snapshot: Dict, gate_record: Dict, upstream_direction: str,
                              proposer_provider, created_at: str):
    """Returns (proposal_or_None, error_code_or_None)."""
    if not proposer_result.ok:
        return None, proposer_result.error_code or rc.PROPOSER_EXCEPTION

    payload = proposer_result.payload or {}
    if payload.get("snapshot_id") != context_snapshot.get("snapshot_id") or payload.get("snapshot_hash") != context_snapshot.get("snapshot_hash"):
        return None, rc.PROPOSER_SNAPSHOT_MISMATCH
    if payload.get("verdict") == "PROPOSE" and payload.get("direction") != upstream_direction:
        return None, rc.PROPOSER_INVALID_DIRECTION

    proposal_id = hashing.make_proposal_id(gate_record.get("candidate_id") or "unknown", gate_record.get("gate_id") or "unknown", created_at)
    record = contracts.build_proposer_decision(
        proposal_id=proposal_id, candidate_id=gate_record.get("candidate_id"),
        snapshot_id=context_snapshot.get("snapshot_id"), snapshot_hash=context_snapshot.get("snapshot_hash"),
        gate_id=gate_record.get("gate_id"), gate_hash=gate_record.get("gate_hash"),
        provider=proposer_provider.provider_name, model=proposer_provider.model_name, created_at=created_at,
        verdict=payload.get("verdict"), direction=payload.get("direction"), thesis=payload.get("thesis"),
        supporting_evidence=payload.get("supporting_evidence", []), opposing_evidence=payload.get("opposing_evidence", []),
        entry_reference=payload.get("entry_reference"), invalidation_reference=payload.get("invalidation_reference"),
        target_references=payload.get("target_references", []), expected_rr=payload.get("expected_rr"),
        confidence_label=payload.get("confidence_label"), missing_data_flags=payload.get("missing_data_flags", []),
        reason_codes=payload.get("reason_codes", []),
    )
    errors = contracts.validate_proposer_decision(record)
    if errors:
        return None, rc.PROPOSER_MALFORMED
    record["proposal_hash"] = hashing.compute_proposal_hash(record)
    return hashing.deep_freeze(record), None


def _process_critic_output(gate_record: Dict, context_snapshot: Dict, proposal: Dict, critic_provider, created_at: str):
    """Runs both critic phases. Returns (critic_record_or_None,
    error_code_or_None, total_latency_ms, total_input_tokens, total_output_tokens)."""
    upstream_direction = (context_snapshot.get("candidate") or {}).get("direction")
    total_latency = 0.0
    total_in = 0
    total_out = 0

    blind_result = critic_provider.blind_review(context_snapshot=context_snapshot, gate_record=gate_record, upstream_direction=upstream_direction)
    total_latency += blind_result.latency_ms or 0.0
    total_in += blind_result.input_tokens or 0
    total_out += blind_result.output_tokens or 0
    if not blind_result.ok:
        return None, blind_result.error_code or rc.CRITIC_FAIL_CLOSED, total_latency, total_in, total_out

    blind_payload = blind_result.payload or {}

    review_result = critic_provider.proposal_review(context_snapshot=context_snapshot, gate_record=gate_record, proposal=proposal, blind_result=blind_payload)
    total_latency += review_result.latency_ms or 0.0
    total_in += review_result.input_tokens or 0
    total_out += review_result.output_tokens or 0
    if not review_result.ok:
        return None, review_result.error_code or rc.CRITIC_FAIL_CLOSED, total_latency, total_in, total_out

    review_payload = review_result.payload or {}
    critic_id = hashing.make_critic_id(gate_record.get("candidate_id") or "unknown", proposal["proposal_id"], created_at)
    record = contracts.build_critic_decision(
        critic_id=critic_id, candidate_id=gate_record.get("candidate_id"),
        snapshot_id=context_snapshot.get("snapshot_id"), snapshot_hash=context_snapshot.get("snapshot_hash"),
        gate_id=gate_record.get("gate_id"), gate_hash=gate_record.get("gate_hash"),
        proposal_id=proposal["proposal_id"], provider=critic_provider.provider_name, model=critic_provider.model_name,
        created_at=created_at, blind_assessment=blind_payload.get("blind_assessment"),
        final_verdict=review_payload.get("final_verdict"),
        strongest_counterarguments=review_payload.get("strongest_counterarguments", []),
        structure_conflicts=review_payload.get("structure_conflicts", []),
        chase_risk=review_payload.get("chase_risk"), rr_quality=review_payload.get("rr_quality"),
        invalidation_quality=review_payload.get("invalidation_quality"), execution_risk=review_payload.get("execution_risk"),
        data_quality_concerns=review_payload.get("data_quality_concerns", []),
        proposal_specific_critique=review_payload.get("proposal_specific_critique", []),
        reason_codes=review_payload.get("reason_codes", []),
    )
    errors = contracts.validate_critic_decision(record)
    if errors:
        return None, rc.CRITIC_SCHEMA_INVALID, total_latency, total_in, total_out
    record["critic_hash"] = hashing.compute_critic_hash(record)
    return hashing.deep_freeze(record), None, total_latency, total_in, total_out


def run_multi_agent_decision(bundle: Dict, proposer_provider, critic_provider, evaluated_at: Optional[str] = None) -> Dict:
    created_at = evaluated_at or amc_identity.now_iso()
    gate_record = bundle.get("gate_record") or {}
    context_snapshot = bundle.get("context_snapshot") or {}
    source_mode = _infer_source_mode(gate_record)

    try:
        # Part B: input boundary - fail closed on any of {ineligible
        # final_status, gate hash mismatch, snapshot hash mismatch,
        # unrecognized source_mode}. Zero provider calls on failure.
        final_status = gate_record.get("final_status")
        gate_ok = bool(gate_record) and scg_hashing.verify_gate_hash(gate_record)
        snap_ok = bool(context_snapshot) and amc_schema.verify_snapshot_hash(context_snapshot)
        if not gate_ok:
            return _error_result(gate_record, context_snapshot, source_mode, created_at, rc.GATE_HASH_MISMATCH)
        if not snap_ok:
            return _error_result(gate_record, context_snapshot, source_mode, created_at, rc.SNAPSHOT_HASH_MISMATCH)
        if final_status not in ELIGIBLE_FINAL_STATUSES:
            return _error_result(gate_record, context_snapshot, source_mode, created_at, rc.CANDIDATE_NOT_AI_READY)
        if source_mode == "UNKNOWN":
            return _error_result(gate_record, context_snapshot, source_mode, created_at, rc.CANDIDATE_NOT_AI_READY)

        # Budget check (Part N) - zero provider calls if exhausted.
        now_dt = audit.parse_iso(created_at) or datetime.now(timezone.utc)
        budget = audit.check_budget(now_dt)
        if not budget.allowed:
            decision = reconciliation.build_deferred_decision(gate_record, context_snapshot, source_mode, created_at)
            audit.append_record(audit.build_audit_entry(
                candidate_id=gate_record.get("candidate_id"), gate_record=gate_record, context_snapshot=context_snapshot,
                proposal=None, critic=None, decision=decision, provider="NONE", model="NONE",
                latency_ms=0.0, input_tokens=None, output_tokens=None, created_at=created_at,
            ))
            return decision

        upstream_direction = (context_snapshot.get("candidate") or {}).get("direction")

        try:
            proposer_result = proposer_provider.propose(context_snapshot=context_snapshot, gate_record=gate_record, upstream_direction=upstream_direction)
        except Exception:
            proposer_result = None
        if proposer_result is None:
            return _error_result(gate_record, context_snapshot, source_mode, created_at, rc.PROPOSER_EXCEPTION)

        proposal, proposer_error = _process_proposer_output(proposer_result, context_snapshot, gate_record, upstream_direction, proposer_provider, created_at)

        if proposal is None:
            decision = reconciliation.reconcile(None, None, gate_record, context_snapshot, source_mode, created_at, proposer_error_code=proposer_error)
            audit.append_record(audit.build_audit_entry(
                candidate_id=gate_record.get("candidate_id"), gate_record=gate_record, context_snapshot=context_snapshot,
                proposal=None, critic=None, decision=decision, provider=proposer_provider.provider_name, model=proposer_provider.model_name,
                latency_ms=proposer_result.latency_ms, input_tokens=proposer_result.input_tokens, output_tokens=proposer_result.output_tokens,
                created_at=created_at,
            ))
            return decision

        if proposal["verdict"] == "ABSTAIN":
            decision = reconciliation.reconcile(proposal, None, gate_record, context_snapshot, source_mode, created_at)
            audit.append_record(audit.build_audit_entry(
                candidate_id=gate_record.get("candidate_id"), gate_record=gate_record, context_snapshot=context_snapshot,
                proposal=proposal, critic=None, decision=decision, provider="NONE", model="NONE",
                latency_ms=0.0, input_tokens=None, output_tokens=None, created_at=created_at,
            ))
            return decision

        try:
            critic, critic_error, critic_latency, critic_in, critic_out = _process_critic_output(gate_record, context_snapshot, proposal, critic_provider, created_at)
        except Exception:
            critic, critic_error, critic_latency, critic_in, critic_out = None, rc.CRITIC_FAIL_CLOSED, 0.0, None, None

        decision = reconciliation.reconcile(proposal, critic, gate_record, context_snapshot, source_mode, created_at, critic_error_code=critic_error)
        audit.append_record(audit.build_audit_entry(
            candidate_id=gate_record.get("candidate_id"), gate_record=gate_record, context_snapshot=context_snapshot,
            proposal=proposal, critic=critic, decision=decision,
            provider=critic_provider.provider_name, model=critic_provider.model_name,
            latency_ms=critic_latency, input_tokens=critic_in, output_tokens=critic_out, created_at=created_at,
        ))
        return decision

    except Exception:
        return _error_result(gate_record, context_snapshot, source_mode, created_at, rc.INTERNAL_ERROR)
