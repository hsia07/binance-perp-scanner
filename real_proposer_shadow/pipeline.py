"""run_shadow_step - the one function scanner/runner.py's Step 8b calls.
Never lets an exception escape (defense in depth beyond the runner's own
wrapping try/except). candidate -> strict gate -> context -> real
Proposer -> real Blind Critic -> reconciliation -> shadow event log, for
up to MAX_SHADOW_CANDIDATES_PER_RUN admitted V2/SHADOW-origin candidates.

Uses gate_context_binding.evaluate_candidate_with_shared_context (not
strict_candidate_gate.evaluate_candidate directly) so the gate's
POST_CONTEXT_GATE and the AI pipeline evaluate the exact same,
once-built ai_market_context snapshot object - never two independent live
fetches for one candidate. See that module's docstring for why this
matters (Part G's same-snapshot invariant, "不得 refetch market data").
"""

from datetime import datetime, timezone
from typing import Dict, List, Optional

from ai_market_context import identity as amc_identity
from scanner_v2.calibration import event_log as v2_event_log
from strict_candidate_gate import identity_adapter
from strict_candidate_gate.resource_budget import RoutingBudget

from multi_agent_decision import config as mad_config
from multi_agent_decision.orchestrator import run_multi_agent_decision
from multi_agent_decision.providers.mock_proposer import MockProposer
from multi_agent_decision.providers.openai_critic import OpenAICriticProvider
from multi_agent_decision.providers.openai_proposer import OpenAIProposerProvider

from . import budget as shadow_budget
from . import config, event_log, model_manifest
from .gate_context_binding import evaluate_candidate_with_shared_context
from .telemetry_providers import TelemetryCritic, TelemetryProposer

DEDUPE_LOG_PATH_DEFAULT = None  # uses strict_candidate_gate.config.get_duplicate_log_path() by default

# PRODUCTION_EVENT_STORE_ISOLATION_M1: the identity string that authorizes
# a write to the canonical production gate-evaluation store (see
# strict_candidate_gate/store_guard.py's AUTHORIZED_PRODUCTION_WRITERS).
# Deliberately NOT applied automatically inside run_shadow_step below -
# it must be passed in explicitly by a caller that really is the
# scheduled production runner (scanner/runner.py's Step 8b). Any other
# caller (a manual live-verify script, a diagnostic) that does not pass
# it gets run_shadow_step's default (None/unauthorized), so it can never
# write to the real production store even if it happens to resolve a
# dedupe_path there.
SOURCE_COMPONENT_PRODUCTION = "scanner_v2_shadow_step8b"


def _build_proposer_provider():
    if mad_config.PROPOSER_PROVIDER == "OPENAI":
        return OpenAIProposerProvider()
    return MockProposer("VALID_PROPOSE")


def _build_critic_provider():
    return OpenAICriticProvider()


def run_shadow_step(
    scan_id: str,
    shadow_records: List[Dict],
    btc_regime,
    client,
    evaluated_at: Optional[str] = None,
    context_budget=None,
    persisted_candidate_event_ids: Optional[frozenset] = None,
    source_component: Optional[str] = None,
    dedupe_path: Optional[str] = None,
) -> Dict:
    """context_budget is forwarded verbatim to ai_market_context.builder.
    build_ai_market_context's own budget parameter (defaults to real
    throttling for live use) - injectable so tests against a
    FakeBinanceClient run at full speed, exactly mirroring the pattern
    every other package in this repo already uses for the same reason.

    PRODUCTION_EVENT_STORE_ISOLATION_M1: source_component and dedupe_path
    are both forwarded verbatim to gate_context_binding.
    evaluate_candidate_with_shared_context. Neither defaults to the
    production identity/path here - scanner/runner.py's Step 8b (the only
    scheduled-workflow caller) is the one place that explicitly passes
    source_component=SOURCE_COMPONENT_PRODUCTION, so any other caller that
    omits it can never write to the real production store even if
    dedupe_path is left at its own default (store_guard.guard_write denies
    it). persisted_candidate_event_ids should be the exact set of
    event_ids Step 3b just successfully persisted THIS run - for the
    authorized production writer specifically, an empty/None set means no
    gate evaluation gets written to the production store this run (see
    gate_context_binding._may_persist_to_production)."""
    summary = {
        "status": "NOT_RUN",
        "candidates_seen": 0,
        "candidates_processed": 0,
        "by_shadow_capped_status": {},
        "total_estimated_cost_usd": 0.0,
    }

    try:
        if not config.SHADOW_PIPELINE_ENABLED:
            summary["status"] = "DISABLED"
            return summary

        if not model_manifest.verify_manifest_unchanged():
            summary["status"] = "MANIFEST_MISMATCH"
            return summary

        evaluated_at = evaluated_at or amc_identity.now_iso()
        now_dt = datetime.now(timezone.utc)

        day_status = shadow_budget.check_shadow_budget(now_dt)
        if not day_status.allowed:
            summary["status"] = f"DEFERRED_{day_status.reason_code}"
            return summary

        events = [v2_event_log.build_event(scan_id, record, btc_regime) for record in shadow_records]
        events_ordered = sorted(events, key=lambda e: (e.get("candidate_timestamp") or "", e.get("event_id") or ""))
        summary["candidates_seen"] = len(events_ordered)

        routing_budget = RoutingBudget(max_builds=config.MAX_SHADOW_CANDIDATES_PER_RUN)
        counts: Dict[str, int] = {}
        total_cost = 0.0

        for raw_event in events_ordered:
            if routing_budget.remaining() <= 0:
                break
            day_status = shadow_budget.check_shadow_budget(datetime.now(timezone.utc))
            if not day_status.allowed:
                summary["status"] = f"DEFERRED_{day_status.reason_code}"
                break

            # Same-snapshot invariant (Part G): build the context ONCE and
            # share it between the gate's own POST_CONTEXT_GATE and the AI
            # pipeline below - never two independent live fetches for one
            # candidate (see gate_context_binding.py's docstring for why).
            gate_record, context_snapshot = evaluate_candidate_with_shared_context(
                raw_event, identity_adapter.SOURCE_V2_SHADOW, client,
                evaluated_at=evaluated_at, routing_budget=routing_budget, context_budget=context_budget,
                source_component=source_component, persisted_candidate_event_ids=persisted_candidate_event_ids,
                dedupe_path=dedupe_path,
            )
            if gate_record["final_status"] not in ("AI_READY", "SHADOW_AI_READY") or context_snapshot is None:
                continue  # REJECT or DEFERRED at the gate level - no AI call

            bundle = {"gate_record": gate_record, "context_snapshot": context_snapshot}

            proposer = TelemetryProposer(_build_proposer_provider())
            critic = TelemetryCritic(_build_critic_provider())
            raw_decision = run_multi_agent_decision(bundle, proposer, critic, evaluated_at=evaluated_at)

            shadow_event = event_log.build_shadow_event(
                scan_id=scan_id, gate_record=gate_record, context_snapshot=context_snapshot,
                raw_decision=raw_decision, proposer_wrapper=proposer, critic_wrapper=critic,
                model_manifest_id=model_manifest.MODEL_MANIFEST["manifest_id"], evaluated_at=evaluated_at,
            )
            event_log.append_shadow_event(shadow_event)

            status = shadow_event["shadow_capped_status"]
            counts[status] = counts.get(status, 0) + 1
            total_cost += shadow_event["total_estimated_cost_usd"] or 0.0
            summary["candidates_processed"] += 1

        summary["by_shadow_capped_status"] = counts
        summary["total_estimated_cost_usd"] = round(total_cost, 6)
        if summary["status"] == "NOT_RUN":
            summary["status"] = "COMPLETE"
        return summary

    except Exception as exc:
        summary["status"] = "INTERNAL_ERROR"
        summary["error"] = repr(exc)
        return summary
