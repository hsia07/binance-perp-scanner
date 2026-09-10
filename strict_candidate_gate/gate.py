"""evaluate_candidate (Part B/C) - the ONLY entry point this package
exposes. Orchestrates PRE_CONTEXT_GATE -> [routing budget] -> ai_market_
context build -> hash verification -> POST_CONTEXT_GATE -> final_status.

Structurally cannot produce a trading conclusion: no field here is ever a
BUY/SELL/confidence/size/stop/take-profit value - enforced by a static
AST-import test and a key-scan test, same pattern already used by
decision_snapshot/ai_market_context. Any exception anywhere in this flow
is caught at the outer boundary and converted to a REJECT record with
REJECT_INTERNAL_ERROR - this function must never raise, never crash a
caller, and never mutate raw_candidate or a built context_snapshot.
"""

from typing import Dict, Optional

from ai_market_context import builder as amc_builder
from ai_market_context import identity as amc_identity
from ai_market_context import schema as amc_schema

from . import config, dedupe_store, geometry_adapter, hashing, identity_adapter
from . import post_context_gate as post_gate_mod
from . import pre_context_gate as pre_gate_mod
from . import reason_codes as rc
from .resource_budget import RoutingBudget

FINAL_AI_READY = "AI_READY"
FINAL_SHADOW_AI_READY = "SHADOW_AI_READY"
FINAL_REJECT = "REJECT"
FINAL_DEFERRED = "DEFERRED"

NOT_RUN = "NOT_RUN"


def _is_veto_code(code: str) -> bool:
    return code.startswith("REJECT_") or code.startswith("DEFER_")


def _extract_origin_trace(raw_candidate: Dict, source_hint: str) -> Dict:
    if source_hint == identity_adapter.SOURCE_V2_SHADOW:
        return amc_identity.extract_v2_trace(raw_candidate)
    return amc_identity.extract_v1_trace(raw_candidate)


def _best_effort_candidate_id(raw_candidate: Dict) -> str:
    if not isinstance(raw_candidate, dict):
        return "UNKNOWN"
    return raw_candidate.get("event_id") or raw_candidate.get("candidate_id") or "UNKNOWN"


def _best_effort_candidate_timestamp(raw_candidate: Dict) -> Optional[str]:
    if not isinstance(raw_candidate, dict):
        return None
    return raw_candidate.get("candidate_timestamp") or raw_candidate.get("generated_at")


def _build_record(
    *,
    candidate_id: str,
    candidate_timestamp: Optional[str],
    evaluated_at: str,
    source_hint: str,
    pre_status: str,
    pre_codes,
    post_status: str,
    post_codes,
    final_status: str,
    diagnostics: Dict,
    context_snapshot_id: Optional[str] = None,
    context_snapshot_hash: Optional[str] = None,
) -> Dict:
    gate_id = hashing.make_gate_id(candidate_id, evaluated_at)
    hard_vetoes = sorted(set(c for c in (list(pre_codes) + list(post_codes)) if _is_veto_code(c)))

    record = {
        "schema_version": hashing.SCHEMA_VERSION,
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
    record["gate_hash"] = hashing.compute_gate_hash(record)
    return hashing.deep_freeze(record)


def evaluate_candidate(
    raw_candidate: Dict,
    source_hint: str,
    client,
    context_budget=None,
    routing_budget: Optional[RoutingBudget] = None,
    evaluated_at: Optional[str] = None,
    dedupe_path: Optional[str] = None,
    v1_snapshot: Optional[Dict] = None,
    context_snapshot_timestamp: Optional[str] = None,
    source_component: Optional[str] = None,
) -> Dict:
    """context_snapshot_timestamp is forwarded verbatim to
    ai_market_context.builder.build_ai_market_context's own
    snapshot_timestamp parameter - defaults to real wall-clock time for
    live use (same default chain ai_market_context itself uses), but is
    injectable so tests/golden fixtures against a FakeBinanceClient get
    fully reproducible gate_hash values, exactly mirroring the pattern
    ai_market_context established for its own snapshot_hash determinism.

    PRODUCTION_EVENT_STORE_ISOLATION_M1: source_component is forwarded to
    dedupe_store.record_gated as write-provenance metadata and is checked
    by store_guard.guard_write before any write to the real production
    dedupe path is allowed at all - this function currently has no
    automatic production caller (see store_guard.py's own docstring), so
    its default (None) correctly denies it from ever writing to the real
    production store."""
    evaluated_at = evaluated_at or amc_identity.now_iso()
    dedupe_path = dedupe_path or config.get_duplicate_log_path()
    candidate_id = _best_effort_candidate_id(raw_candidate)
    candidate_timestamp = _best_effort_candidate_timestamp(raw_candidate)
    # For a V1-origin call, raw_candidate IS the decision_snapshot dict -
    # default v1_snapshot to it so a caller isn't required to pass the same
    # object twice (and can't silently lose geometry by forgetting to).
    if v1_snapshot is None and source_hint == identity_adapter.SOURCE_V1:
        v1_snapshot = raw_candidate

    try:
        pre_result = pre_gate_mod.run_pre_context_gate(raw_candidate, source_hint, evaluated_at, dedupe_path)

        if pre_result.status != pre_gate_mod.STATUS_PASS:
            return _build_record(
                candidate_id=candidate_id, candidate_timestamp=candidate_timestamp, evaluated_at=evaluated_at,
                source_hint=source_hint, pre_status=pre_result.status, pre_codes=pre_result.reason_codes,
                post_status=NOT_RUN, post_codes=[], final_status=FINAL_REJECT, diagnostics={},
            )

        identity = pre_result.identity
        candidate_id = identity.candidate_event_id
        candidate_timestamp = identity.candidate_timestamp

        if routing_budget is not None and not routing_budget.try_admit_one():
            return _build_record(
                candidate_id=candidate_id, candidate_timestamp=candidate_timestamp, evaluated_at=evaluated_at,
                source_hint=source_hint, pre_status=pre_result.status, pre_codes=pre_result.reason_codes,
                post_status=NOT_RUN, post_codes=[rc.DEFER_RESOURCE_BUDGET], final_status=FINAL_DEFERRED,
                diagnostics={"routing_budget_used": routing_budget.used, "routing_budget_max": routing_budget.max_builds},
            )

        origin_trace = _extract_origin_trace(raw_candidate, source_hint)
        context_snapshot = amc_builder.build_ai_market_context(
            identity, origin_trace, client, budget=context_budget, snapshot_timestamp=context_snapshot_timestamp,
        )
        context_snapshot_id = context_snapshot.get("snapshot_id")
        context_snapshot_hash = context_snapshot.get("snapshot_hash")

        if not amc_schema.verify_snapshot_hash(context_snapshot):
            record = _build_record(
                candidate_id=candidate_id, candidate_timestamp=candidate_timestamp, evaluated_at=evaluated_at,
                source_hint=source_hint, pre_status=pre_result.status, pre_codes=pre_result.reason_codes,
                post_status=post_gate_mod.STATUS_REJECT, post_codes=[rc.REJECT_CONTEXT_HASH_MISMATCH],
                final_status=FINAL_REJECT, diagnostics={},
                context_snapshot_id=context_snapshot_id, context_snapshot_hash=context_snapshot_hash,
            )
            dedupe_store.record_gated(
                identity.candidate_event_id, record["gate_id"], evaluated_at, dedupe_path,
                scan_id=identity.scan_id, symbol=identity.symbol, source_component=source_component,
            )
            return record

        post_result = post_gate_mod.run_post_context_gate(identity, context_snapshot, v1_snapshot)

        # Hard invariant, enforced here in code (not just documentation):
        # a SHADOW-origin candidate can NEVER reach plain AI_READY, no
        # matter how clean the gate result - Stage1 V2 is explicitly
        # frozen/shadow-only for this whole project. Any source_mode this
        # module doesn't explicitly recognize fails closed to REJECT,
        # never silently to AI_READY.
        if post_result.status == post_gate_mod.STATUS_PASS:
            if pre_result.source_mode == identity_adapter.PRODUCTION:
                final_status = FINAL_AI_READY
            elif pre_result.source_mode == identity_adapter.SHADOW:
                final_status = FINAL_SHADOW_AI_READY
            else:
                final_status = FINAL_REJECT
        else:
            final_status = FINAL_REJECT

        record = _build_record(
            candidate_id=candidate_id, candidate_timestamp=candidate_timestamp, evaluated_at=evaluated_at,
            source_hint=source_hint, pre_status=pre_result.status, pre_codes=pre_result.reason_codes,
            post_status=post_result.status, post_codes=post_result.reason_codes, final_status=final_status,
            diagnostics=post_result.diagnostics,
            context_snapshot_id=context_snapshot_id, context_snapshot_hash=context_snapshot_hash,
        )
        dedupe_store.record_gated(
            identity.candidate_event_id, record["gate_id"], evaluated_at, dedupe_path,
            scan_id=identity.scan_id, symbol=identity.symbol, source_component=source_component,
        )
        return record

    except Exception as exc:  # noqa: BLE001 - fail-closed boundary, never propagate/crash the caller
        return _build_record(
            candidate_id=candidate_id, candidate_timestamp=candidate_timestamp, evaluated_at=evaluated_at,
            source_hint=source_hint, pre_status=pre_gate_mod.STATUS_REJECT, pre_codes=[rc.REJECT_INTERNAL_ERROR],
            post_status=NOT_RUN, post_codes=[], final_status=FINAL_REJECT,
            diagnostics={"internal_error": repr(exc)},
        )
