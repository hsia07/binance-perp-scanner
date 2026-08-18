"""Thin adapter around ai_market_context.identity - reused, not duplicated.

Unlike decision_snapshot/scanner_v2.calibration (explicitly frozen,
hands-off contracts this whole session), ai_market_context is the layer
this gate is designed to sit directly adjacent to and eventually hand a
CandidateIdentity to (ai_market_context.builder.build_ai_market_context
takes exactly this type). Duplicating identity resolution here would risk
two divergent notions of "candidate identity" feeding the same downstream
hash-bound context - so this module only wraps ai_market_context.identity
in fail-closed error handling, it never reimplements it.
"""

from typing import Dict, Optional

from ai_market_context import identity as amc_identity

SOURCE_V1 = amc_identity.SOURCE_V1
SOURCE_V2_SHADOW = amc_identity.SOURCE_V2_SHADOW

PRODUCTION = "PRODUCTION"
SHADOW = "SHADOW"

_SOURCE_MODE = {
    SOURCE_V1: PRODUCTION,
    SOURCE_V2_SHADOW: SHADOW,
}


def resolve_identity(raw_candidate: Dict, source_hint: str) -> Optional[amc_identity.CandidateIdentity]:
    """source_hint must be one of SOURCE_V1/SOURCE_V2_SHADOW. Returns None
    (never raises) on any malformed/ineligible input - the caller treats
    that as REJECT_INVALID_CANDIDATE, not a crash."""
    if not isinstance(raw_candidate, dict):
        return None
    try:
        if source_hint == SOURCE_V2_SHADOW:
            return amc_identity.from_v2_event(raw_candidate)
        if source_hint == SOURCE_V1:
            return amc_identity.from_v1_decision_snapshot(raw_candidate)
    except (ValueError, KeyError, TypeError):
        return None
    return None


def classify_source_mode(identity: amc_identity.CandidateIdentity) -> str:
    """Fail-closed: any source_system this module doesn't explicitly know
    about raises rather than silently defaulting to PRODUCTION - a new
    upstream origin must be deliberately classified, never accidentally
    treated as tradeable."""
    mode = _SOURCE_MODE.get(identity.source_system)
    if mode is None:
        raise ValueError(f"unclassified source_system: {identity.source_system!r}")
    return mode
