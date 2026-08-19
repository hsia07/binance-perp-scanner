"""AI_DECISION_MODE=SHADOW_ONLY hard invariant (spec Part I). This module
is the ONLY place in the entire codebase allowed to compute
shadow_capped_status - never contracts.py, never event_log.py, never
pipeline.py directly. Never mutates multi_agent_decision's own frozen
ReconciliationDecisionV1 dict, never touches
multi_agent_decision.contracts.DECISION_STATUSES or reconciliation.py.

Today's actual routing (Step 8b in scanner/runner.py) only ever passes
V2/SHADOW-origin candidates through this pipeline - decision_snapshot
(V1/PRODUCTION) is not auto-generated hourly, so a PRODUCTION-source
DECISION_PASS cannot occur via today's wiring. This module still enforces
the cap unconditionally regardless, as real defense-in-depth for a future
caller (e.g. if V1 routing is ever added), not as unused code.
"""

from typing import Dict

SHADOW_RESEARCH_DECISION_PASS = "SHADOW_RESEARCH_DECISION_PASS"
_PASS_STATUSES = {"DECISION_PASS"}


def enforce_shadow_only(raw_decision: Dict) -> Dict:
    """Returns {"shadow_capped_status": str, "is_execution_eligible": False,
    "ai_decision_mode": "SHADOW_ONLY"} derived from raw_decision - never
    mutates raw_decision itself (kept verbatim elsewhere for audit
    fidelity). Only DECISION_PASS is ever remapped (to
    SHADOW_RESEARCH_DECISION_PASS); every other status
    (SHADOW_DECISION_PASS/WATCH/VETO/ABSTAIN/ERROR/DEFERRED) already
    blocks any action regardless of source_mode, so it passes through
    unchanged - but is_execution_eligible is hardcoded False on every
    single one, unconditionally, no exceptions."""
    final_status = raw_decision.get("final_status")
    if final_status in _PASS_STATUSES:
        shadow_capped_status = SHADOW_RESEARCH_DECISION_PASS
    else:
        shadow_capped_status = final_status
    return {
        "shadow_capped_status": shadow_capped_status,
        "is_execution_eligible": False,
        "ai_decision_mode": "SHADOW_ONLY",
    }


def assert_never_execution_eligible(shadow_event: Dict) -> None:
    """Defense-in-depth guard called immediately before every write to
    ai_shadow_decision_events.jsonl - a backstop against a future bug
    anywhere in this codebase, not just this module's own logic."""
    if shadow_event.get("is_execution_eligible") is not False:
        raise RuntimeError(
            f"REFUSING TO WRITE: is_execution_eligible={shadow_event.get('is_execution_eligible')!r} "
            "(must always be exactly False) for event candidate_id="
            f"{shadow_event.get('candidate_id')!r}"
        )
    if shadow_event.get("shadow_capped_status") == "DECISION_PASS":
        raise RuntimeError(
            "REFUSING TO WRITE: raw DECISION_PASS leaked through as shadow_capped_status "
            f"for event candidate_id={shadow_event.get('candidate_id')!r} - must be "
            "SHADOW_RESEARCH_DECISION_PASS"
        )
