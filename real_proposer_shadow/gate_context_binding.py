"""Same-snapshot invariant (Part G): "Real Proposer 與 Critic 必須綁定...
不得 refetch market data." strict_candidate_gate.evaluate_candidate()
builds its OWN internal ai_market_context snapshot to run
POST_CONTEXT_GATE but only returns snapshot_id/snapshot_hash, never the
snapshot object itself - so a second, independent live Binance fetch
would be needed to get the actual snapshot for the AI pipeline. Two
separate real fetches, even with the same declared snapshot_timestamp
label, can return genuinely different bid/ask/OI/kline values (ticked
between calls) - which would mean the gate approved one market picture
while the AI pipeline evaluated a different one. That is exactly the
mismatch Part G forbids.

This module closes that gap WITHOUT modifying strict_candidate_gate at
all - it composes strict_candidate_gate's own PUBLIC building blocks
(pre_context_gate.run_pre_context_gate, post_context_gate.
run_post_context_gate, hashing, dedupe_store, resource_budget) in a
different order: build the context ONCE, then hand that exact same object
to both POST_CONTEXT_GATE and the AI pipeline. The resulting gate_record
is byte-shaped identically to what gate.py's own evaluate_candidate()
would produce (verified by a dedicated regression test comparing the two
under identical inputs) - this is deliberate replication of a small,
already-public orchestration shape, not a fork of gate logic itself (both
PRE_CONTEXT_GATE and POST_CONTEXT_GATE's actual rule logic still runs
inside strict_candidate_gate's own modules, imported and called, never
copied).
"""

from datetime import datetime
from typing import Dict, Optional, Tuple

from ai_market_context import builder as amc_builder
from ai_market_context import identity as amc_identity
from ai_market_context import schema as amc_schema

from strict_candidate_gate import config as scg_config
from strict_candidate_gate import dedupe_store, hashing as scg_hashing, identity_adapter, store_guard
from strict_candidate_gate import post_context_gate as post_gate_mod
from strict_candidate_gate import pre_context_gate as pre_gate_mod
from strict_candidate_gate import reason_codes as scg_rc
from strict_candidate_gate.resource_budget import RoutingBudget

FINAL_AI_READY = "AI_READY"
FINAL_SHADOW_AI_READY = "SHADOW_AI_READY"
FINAL_REJECT = "REJECT"
FINAL_DEFERRED = "DEFERRED"
NOT_RUN = "NOT_RUN"


def _is_veto_code(code: str) -> bool:
    return code.startswith("REJECT_") or code.startswith("DEFER_")


def _may_persist_to_production(source_component, persisted_candidate_event_ids, candidate_event_id) -> bool:
    """Phase 6 candidate-before-gate invariant: for an authorized
    production writer, a gate evaluation is only ever persisted to the
    canonical store for a candidate_event_id already confirmed present in
    THIS run's own successfully-persisted candidate-events batch. Never
    enforced for non-production callers - tests/diagnostics never write
    to the canonical store in the first place (store_guard.guard_write
    already denies that), and they build candidates in-memory rather than
    via the real candidate store, so this invariant has nothing to check
    for them."""
    if source_component not in store_guard.AUTHORIZED_PRODUCTION_WRITERS:
        return True
    return bool(persisted_candidate_event_ids) and candidate_event_id in persisted_candidate_event_ids


def _build_gate_record(
    *, candidate_id, candidate_timestamp, evaluated_at, source_hint,
    pre_status, pre_codes, post_status, post_codes, final_status, diagnostics,
    context_snapshot_id=None, context_snapshot_hash=None,
) -> Dict:
    """Byte-shape-identical to strict_candidate_gate.gate._build_record -
    same field set, same hashing.make_gate_id/compute_gate_hash/deep_freeze
    calls, imported from strict_candidate_gate.hashing (not duplicated)."""
    gate_id = scg_hashing.make_gate_id(candidate_id, evaluated_at)
    hard_vetoes = sorted(set(c for c in (list(pre_codes) + list(post_codes)) if _is_veto_code(c)))
    record = {
        "schema_version": scg_hashing.SCHEMA_VERSION,
        "gate_id": gate_id,
        "candidate_id": candidate_id,
        "candidate_timestamp": candidate_timestamp,
        "evaluated_at": evaluated_at,
        "source": {
            "stage1_version": source_hint,
            "deep_scan_version": "scanner.deep_scan" if source_hint == identity_adapter.SOURCE_V1 else "NOT_APPLICABLE_SHADOW_NEVER_DEEP_SCANNED",
            "context_snapshot_id": context_snapshot_id,
            "context_snapshot_hash": context_snapshot_hash,
        },
        "pre_context": {"status": pre_status, "reason_codes": list(pre_codes)},
        "post_context": {"status": post_status, "reason_codes": list(post_codes)},
        "final_status": final_status,
        "hard_vetoes": hard_vetoes,
        "diagnostics": diagnostics,
    }
    record["gate_hash"] = scg_hashing.compute_gate_hash(record)
    return scg_hashing.deep_freeze(record)


def evaluate_candidate_with_shared_context(
    raw_candidate: Dict,
    source_hint: str,
    client,
    evaluated_at: str,
    routing_budget: Optional[RoutingBudget] = None,
    dedupe_path: Optional[str] = None,
    context_budget=None,
    source_component: Optional[str] = None,
    persisted_candidate_event_ids: Optional[frozenset] = None,
) -> Tuple[Dict, Optional[Dict]]:
    """Returns (gate_record, context_snapshot_or_None). context_snapshot
    is None whenever no context was built at all (PRE_CONTEXT_GATE reject
    or budget-deferred) - exactly mirroring when gate.evaluate_candidate
    itself would have skipped the build. When a context WAS built, it is
    the exact same object POST_CONTEXT_GATE evaluated - never rebuilt.

    PRODUCTION_EVENT_STORE_ISOLATION_M1: source_component is forwarded
    verbatim to dedupe_store.record_gated as write-provenance metadata,
    and gates whether a write to the real production dedupe_path is even
    permitted at all (store_guard.guard_write, called inside
    record_gated) - unrelated to whether this candidate itself passes or
    fails. persisted_candidate_event_ids, when source_component is an
    authorized production writer, enforces the candidate-before-gate
    invariant: a production gate evaluation is only persisted for a
    candidate_event_id already confirmed present in this run's own
    successfully-persisted candidate-events batch (Phase 6) - never
    enforced for non-production callers (tests/diagnostics build their
    own in-memory candidates, not via the real candidate store)."""
    dedupe_path = dedupe_path or scg_config.get_duplicate_log_path()
    candidate_id = raw_candidate.get("event_id") or raw_candidate.get("candidate_id") or "UNKNOWN"
    candidate_timestamp = raw_candidate.get("candidate_timestamp")

    pre_result = pre_gate_mod.run_pre_context_gate(raw_candidate, source_hint, evaluated_at, dedupe_path)
    if pre_result.status != pre_gate_mod.STATUS_PASS:
        record = _build_gate_record(
            candidate_id=candidate_id, candidate_timestamp=candidate_timestamp, evaluated_at=evaluated_at,
            source_hint=source_hint, pre_status=pre_result.status, pre_codes=pre_result.reason_codes,
            post_status=NOT_RUN, post_codes=[], final_status=FINAL_REJECT, diagnostics={},
        )
        return record, None

    identity = pre_result.identity
    candidate_id = identity.candidate_event_id
    candidate_timestamp = identity.candidate_timestamp

    if routing_budget is not None and not routing_budget.try_admit_one():
        record = _build_gate_record(
            candidate_id=candidate_id, candidate_timestamp=candidate_timestamp, evaluated_at=evaluated_at,
            source_hint=source_hint, pre_status=pre_result.status, pre_codes=pre_result.reason_codes,
            post_status=NOT_RUN, post_codes=[scg_rc.DEFER_RESOURCE_BUDGET], final_status=FINAL_DEFERRED,
            diagnostics={"routing_budget_used": routing_budget.used, "routing_budget_max": routing_budget.max_builds},
        )
        return record, None

    origin_trace = amc_identity.extract_v2_trace(raw_candidate) if source_hint == identity_adapter.SOURCE_V2_SHADOW else amc_identity.extract_v1_trace(raw_candidate)
    context_snapshot = amc_builder.build_ai_market_context(identity, origin_trace, client, budget=context_budget, snapshot_timestamp=evaluated_at)
    context_snapshot_id = context_snapshot.get("snapshot_id")
    context_snapshot_hash = context_snapshot.get("snapshot_hash")

    if not amc_schema.verify_snapshot_hash(context_snapshot):
        record = _build_gate_record(
            candidate_id=candidate_id, candidate_timestamp=candidate_timestamp, evaluated_at=evaluated_at,
            source_hint=source_hint, pre_status=pre_result.status, pre_codes=pre_result.reason_codes,
            post_status=post_gate_mod.STATUS_REJECT, post_codes=[scg_rc.REJECT_CONTEXT_HASH_MISMATCH],
            final_status=FINAL_REJECT, diagnostics={},
            context_snapshot_id=context_snapshot_id, context_snapshot_hash=context_snapshot_hash,
        )
        if _may_persist_to_production(source_component, persisted_candidate_event_ids, identity.candidate_event_id):
            dedupe_store.record_gated(
                identity.candidate_event_id, record["gate_id"], evaluated_at, dedupe_path,
                scan_id=identity.scan_id, symbol=identity.symbol, source_component=source_component,
            )
        return record, None

    post_result = post_gate_mod.run_post_context_gate(identity, context_snapshot, None)

    # Same hard invariant as gate.py's own evaluate_candidate: SHADOW
    # source_mode can never reach plain AI_READY.
    if post_result.status == post_gate_mod.STATUS_PASS:
        if pre_result.source_mode == identity_adapter.PRODUCTION:
            final_status = FINAL_AI_READY
        elif pre_result.source_mode == identity_adapter.SHADOW:
            final_status = FINAL_SHADOW_AI_READY
        else:
            final_status = FINAL_REJECT
    else:
        final_status = FINAL_REJECT

    record = _build_gate_record(
        candidate_id=candidate_id, candidate_timestamp=candidate_timestamp, evaluated_at=evaluated_at,
        source_hint=source_hint, pre_status=pre_result.status, pre_codes=pre_result.reason_codes,
        post_status=post_result.status, post_codes=post_result.reason_codes, final_status=final_status,
        diagnostics=post_result.diagnostics,
        context_snapshot_id=context_snapshot_id, context_snapshot_hash=context_snapshot_hash,
    )
    if _may_persist_to_production(source_component, persisted_candidate_event_ids, identity.candidate_event_id):
        dedupe_store.record_gated(
            identity.candidate_event_id, record["gate_id"], evaluated_at, dedupe_path,
            scan_id=identity.scan_id, symbol=identity.symbol, source_component=source_component,
        )
    return record, context_snapshot
