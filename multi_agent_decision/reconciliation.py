"""Deterministic reconciliation (Part J) - pure function, no I/O, no
provider calls. NOT voting: the critic has veto power, the proposer does
not get outvoted by a majority, there is no "2 votes = trade" concept
anywhere in this function.
"""

from typing import Dict, Optional

from ai_market_context import schema as amc_schema
from strict_candidate_gate import hashing as scg_hashing

from . import contracts, hashing, reason_codes as rc


def _build_error(candidate_id: Optional[str], gate_record: Optional[Dict], context_snapshot: Optional[Dict],
                  proposal: Optional[Dict], critic: Optional[Dict], source_mode: Optional[str],
                  reason_codes_list, created_at: str) -> Dict:
    return contracts.build_reconciliation_decision(
        decision_id=hashing.make_decision_id(
            candidate_id or "unknown",
            (proposal or {}).get("proposal_id") or "none",
            (critic or {}).get("critic_id") or "none",
            created_at,
        ),
        candidate_id=candidate_id,
        gate_id=(gate_record or {}).get("gate_id"),
        gate_hash=(gate_record or {}).get("gate_hash"),
        snapshot_id=(context_snapshot or {}).get("snapshot_id"),
        snapshot_hash=(context_snapshot or {}).get("snapshot_hash"),
        proposal_id=(proposal or {}).get("proposal_id"),
        proposal_hash=(proposal or {}).get("proposal_hash"),
        critic_id=(critic or {}).get("critic_id"),
        critic_hash=(critic or {}).get("critic_hash"),
        source_mode=source_mode,
        final_status="DECISION_ERROR",
        reason_codes=list(reason_codes_list),
        created_at=created_at,
    )


def reconcile(
    proposal: Optional[Dict],
    critic: Optional[Dict],
    gate_record: Dict,
    context_snapshot: Dict,
    source_mode: str,
    created_at: str,
    proposer_error_code: Optional[str] = None,
    critic_error_code: Optional[str] = None,
) -> Dict:
    candidate_id = gate_record.get("candidate_id")

    # 0. Proposer-level failure (malformed/mismatch/wrong-direction/
    # timeout/exception) - never reaches the critic, never PASS.
    if proposal is None:
        record = _build_error(candidate_id, gate_record, context_snapshot, None, None, source_mode,
                               [proposer_error_code or rc.PROPOSER_MALFORMED], created_at)
        return hashing.deep_freeze(_finalize(record))

    # 1. Hash binding: gate_record/context_snapshot self-verify, and the
    # proposal must be bound to exactly this gate/snapshot pair.
    problems = []
    if not scg_hashing.verify_gate_hash(gate_record):
        problems.append(rc.GATE_HASH_MISMATCH)
    if not amc_schema.verify_snapshot_hash(context_snapshot):
        problems.append(rc.SNAPSHOT_HASH_MISMATCH)
    if proposal.get("gate_id") != gate_record.get("gate_id") or proposal.get("gate_hash") != gate_record.get("gate_hash"):
        problems.append(rc.DECISION_HASH_MISMATCH)
    if proposal.get("snapshot_id") != context_snapshot.get("snapshot_id") or proposal.get("snapshot_hash") != context_snapshot.get("snapshot_hash"):
        problems.append(rc.DECISION_HASH_MISMATCH)
    if "proposal_hash" in proposal and not hashing.verify_proposal_hash(proposal):
        problems.append(rc.DECISION_HASH_MISMATCH)
    if problems:
        record = _build_error(candidate_id, gate_record, context_snapshot, proposal, critic, source_mode, problems, created_at)
        return hashing.deep_freeze(_finalize(record))

    # 2. ABSTAIN short-circuits before any critic involvement - there is
    # no thesis to critique, and calling the critic here would spend real
    # API budget for no informational gain.
    if proposal.get("verdict") == "ABSTAIN":
        record = _build_error(candidate_id, gate_record, context_snapshot, proposal, None, source_mode, [], created_at)
        record = dict(record)
        record["final_status"] = "DECISION_ABSTAIN"
        return hashing.deep_freeze(_finalize(record))

    # 3. Critic-level failure.
    if critic is None:
        record = _build_error(candidate_id, gate_record, context_snapshot, proposal, None, source_mode,
                               [critic_error_code or rc.CRITIC_FAIL_CLOSED], created_at)
        return hashing.deep_freeze(_finalize(record))

    critic_problems = []
    if critic.get("gate_id") != gate_record.get("gate_id") or critic.get("gate_hash") != gate_record.get("gate_hash"):
        critic_problems.append(rc.DECISION_HASH_MISMATCH)
    if critic.get("snapshot_id") != context_snapshot.get("snapshot_id") or critic.get("snapshot_hash") != context_snapshot.get("snapshot_hash"):
        critic_problems.append(rc.DECISION_HASH_MISMATCH)
    if critic.get("proposal_id") != proposal.get("proposal_id"):
        critic_problems.append(rc.DECISION_HASH_MISMATCH)
    if "critic_hash" in critic and not hashing.verify_critic_hash(critic):
        critic_problems.append(rc.DECISION_HASH_MISMATCH)
    if critic_problems:
        record = _build_error(candidate_id, gate_record, context_snapshot, proposal, critic, source_mode, critic_problems, created_at)
        return hashing.deep_freeze(_finalize(record))

    # 4. Critic has veto power. No voting - proposer proposes, critic can
    # only ever narrow the outcome (PASS/WATCH/VETO), never widen it.
    verdict = critic.get("final_verdict")
    reasons = []
    if verdict == "VETO":
        final_status = "DECISION_VETO"
    elif verdict == "WATCH":
        final_status = "DECISION_WATCH"
    elif verdict == "PASS":
        proposal_errors = contracts.validate_proposer_decision(proposal)
        if proposal_errors:
            final_status = "DECISION_ERROR"
            reasons = [rc.PROPOSER_MALFORMED]
        else:
            final_status = "DECISION_PASS"
    else:
        final_status = "DECISION_ERROR"
        reasons = [rc.CRITIC_SCHEMA_INVALID]

    # 5. SHADOW/PRODUCTION separation (Part K) - only PASS is remapped;
    # WATCH/VETO/ABSTAIN/ERROR already block any action regardless of
    # source_mode, so the "production execution eligible" concern only
    # applies to PASS.
    if final_status == "DECISION_PASS" and source_mode == "SHADOW":
        final_status = "SHADOW_DECISION_PASS"

    record = contracts.build_reconciliation_decision(
        decision_id=hashing.make_decision_id(candidate_id, proposal["proposal_id"], critic["critic_id"], created_at),
        candidate_id=candidate_id,
        gate_id=gate_record.get("gate_id"), gate_hash=gate_record.get("gate_hash"),
        snapshot_id=context_snapshot.get("snapshot_id"), snapshot_hash=context_snapshot.get("snapshot_hash"),
        proposal_id=proposal.get("proposal_id"), proposal_hash=proposal.get("proposal_hash"),
        critic_id=critic.get("critic_id"), critic_hash=critic.get("critic_hash"),
        source_mode=source_mode, final_status=final_status, reason_codes=reasons, created_at=created_at,
    )
    return hashing.deep_freeze(_finalize(record))


def build_deferred_decision(gate_record: Dict, context_snapshot: Dict, source_mode: str, created_at: str) -> Dict:
    """Budget-exhausted (Part N): not disqualified, just not evaluated
    this run - never DECISION_ERROR, which would blur "something went
    wrong" with "we deliberately didn't spend the budget"."""
    candidate_id = gate_record.get("candidate_id")
    record = contracts.build_reconciliation_decision(
        decision_id=hashing.make_decision_id(candidate_id or "unknown", "none", "none", created_at),
        candidate_id=candidate_id,
        gate_id=gate_record.get("gate_id"), gate_hash=gate_record.get("gate_hash"),
        snapshot_id=context_snapshot.get("snapshot_id"), snapshot_hash=context_snapshot.get("snapshot_hash"),
        proposal_id=None, proposal_hash=None, critic_id=None, critic_hash=None,
        source_mode=source_mode, final_status="DECISION_DEFERRED",
        reason_codes=[rc.DEFERRED_API_BUDGET], created_at=created_at,
    )
    return hashing.deep_freeze(_finalize(record))


def _finalize(record: Dict) -> Dict:
    record = dict(record)
    record["decision_hash"] = hashing.compute_decision_hash(record)
    return record
