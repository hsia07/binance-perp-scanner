"""Versioned, machine-readable reason code registry (Part Q). Every
rejection/pass/defer decision this package emits must carry one of these
codes - never bare natural-language text as the primary logic signal.
"""

REASON_CODE_VERSION = "v1"

# --- PASS ---
PASS_PRE_CONTEXT = "PASS_PRE_CONTEXT"
PASS_POST_CONTEXT = "PASS_POST_CONTEXT"

# --- PRE_CONTEXT_GATE rejections ---
REJECT_INVALID_CANDIDATE = "REJECT_INVALID_CANDIDATE"
REJECT_STALE_CANDIDATE = "REJECT_STALE_CANDIDATE"
REJECT_DUPLICATE = "REJECT_DUPLICATE"
REJECT_DIRECTION_CONFLICT = "REJECT_DIRECTION_CONFLICT"
REJECT_UPSTREAM_INVALID = "REJECT_UPSTREAM_INVALID"
REJECT_INSTRUMENT_INVALID = "REJECT_INSTRUMENT_INVALID"

# --- POST_CONTEXT_GATE rejections ---
REJECT_DATA_QUALITY = "REJECT_DATA_QUALITY"
REJECT_SPREAD = "REJECT_SPREAD"
REJECT_LIQUIDITY = "REJECT_LIQUIDITY"
REJECT_CROSSED_BOOK = "REJECT_CROSSED_BOOK"
REJECT_VOLATILITY_PATHOLOGY = "REJECT_VOLATILITY_PATHOLOGY"
REJECT_GEOMETRY = "REJECT_GEOMETRY"
REJECT_UPSTREAM_VETO_DIRECTION = "REJECT_UPSTREAM_VETO_DIRECTION"

# --- Cross-cutting ---
REJECT_CONTEXT_HASH_MISMATCH = "REJECT_CONTEXT_HASH_MISMATCH"
REJECT_INTERNAL_ERROR = "REJECT_INTERNAL_ERROR"
DEFER_RESOURCE_BUDGET = "DEFER_RESOURCE_BUDGET"
DEFER_CANDIDATE_NOT_PERSISTED = "DEFER_CANDIDATE_NOT_PERSISTED"

# --- Non-fatal diagnostics (never cause a REJECT by themselves) ---
GEOMETRY_NOT_AVAILABLE = "GEOMETRY_NOT_AVAILABLE"
MARKET_ACTIVITY_CHECK_NOT_IMPLEMENTED = "MARKET_ACTIVITY_CHECK_NOT_IMPLEMENTED"
STRUCTURAL_CONTRADICTION_CHECK_NOT_IMPLEMENTED = "STRUCTURAL_CONTRADICTION_CHECK_NOT_IMPLEMENTED"

DESCRIPTIONS = {
    PASS_PRE_CONTEXT: "Candidate passed all PRE_CONTEXT_GATE hygiene checks.",
    PASS_POST_CONTEXT: "Candidate passed all POST_CONTEXT_GATE checks using the built ai_market_context snapshot.",
    REJECT_INVALID_CANDIDATE: "Candidate identity could not be resolved (missing/invalid candidate_id, symbol, direction, timestamp, or source version).",
    REJECT_STALE_CANDIDATE: "candidate_age_ms exceeds config.MAX_CANDIDATE_AGE_MS.",
    REJECT_DUPLICATE: "This exact candidate_event_id has already been gated before (dedupe store).",
    REJECT_DIRECTION_CONFLICT: "Candidate identity carries contradictory/ambiguous direction information.",
    REJECT_UPSTREAM_INVALID: "Upstream Stage1/Deep Scan/Decision Gate status is explicitly FAILED/INVALID/VETO/NO_CANDIDATE for this candidate.",
    REJECT_INSTRUMENT_INVALID: "Instrument is not a valid tradeable perpetual per already-available upstream evidence.",
    REJECT_DATA_QUALITY: "ai_market_context data_quality.ai_eligible is False - never overridden by this gate.",
    REJECT_SPREAD: "Live spread_bps exceeds config.SPREAD_VETO_BPS.",
    REJECT_LIQUIDITY: "Bid/ask/spread data required for the liquidity check is missing.",
    REJECT_CROSSED_BOOK: "Order book is crossed or inverted (bid >= ask).",
    REJECT_VOLATILITY_PATHOLOGY: "Mandatory 1h ATR is missing or non-positive - execution/geometry cannot be judged, not merely 'high volatility'.",
    REJECT_GEOMETRY: "Computed trade geometry fails MIN_RR or MAX_PRICE_DISTANCE_ATR.",
    REJECT_UPSTREAM_VETO_DIRECTION: "Upstream explicitly vetoed this exact symbol+direction.",
    REJECT_CONTEXT_HASH_MISMATCH: "The ai_market_context snapshot's own recomputed hash does not match its stored snapshot_hash, or does not match the id/hash this gate record claims to be bound to.",
    REJECT_INTERNAL_ERROR: "An unexpected exception occurred during gate evaluation; fail-closed to REJECT rather than propagate.",
    DEFER_RESOURCE_BUDGET: "Candidate passed PRE_CONTEXT_GATE but the per-run routing budget (MAX_CONTEXT_BUILDS_PER_RUN) was already exhausted - not disqualified, just not evaluated this run.",
    DEFER_CANDIDATE_NOT_PERSISTED: "PRODUCTION_EVENT_STORE_ISOLATION_M1: this run's candidate_event_id could not be confirmed present in this run's own successfully-persisted candidate_events batch - gate evaluation is not recorded to the production store rather than create an unlinkable orphan (production writers only; isolated/test callers are unaffected).",
    GEOMETRY_NOT_AVAILABLE: "No deterministic trade geometry could be computed for this candidate (non-fatal diagnostic, does not by itself cause REJECT).",
    MARKET_ACTIVITY_CHECK_NOT_IMPLEMENTED: "No defensible non-alpha dead-market/activity threshold exists in this repo yet; this check is intentionally not implemented rather than inventing one.",
    STRUCTURAL_CONTRADICTION_CHECK_NOT_IMPLEMENTED: "Neither V1 nor V2's current schema carries an independent opposite-direction veto signal distinct from the candidate's own direction field; checking against it would be a tautology, so this check is intentionally not implemented.",
}
