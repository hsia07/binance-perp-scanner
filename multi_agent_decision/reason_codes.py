"""Versioned, machine-readable reason code registry for the multi-agent
decision pipeline. Every reject/fail-closed/defer outcome carries one of
these codes - never bare natural-language text as the primary logic
signal.
"""

REASON_CODE_VERSION = "v1"

# --- Proposer ---
PROPOSER_INVALID_DIRECTION = "PROPOSER_INVALID_DIRECTION"
PROPOSER_MALFORMED = "PROPOSER_MALFORMED"
PROPOSER_TIMEOUT = "PROPOSER_TIMEOUT"
PROPOSER_EXCEPTION = "PROPOSER_EXCEPTION"
PROPOSER_SNAPSHOT_MISMATCH = "PROPOSER_SNAPSHOT_MISMATCH"
# Added for REAL_PROPOSER_SHADOW_M1's real OpenAIProposerProvider (additive
# only - mirrors the equivalent CRITIC_* codes already below).
PROPOSER_RATE_LIMIT = "PROPOSER_RATE_LIMIT"
PROPOSER_HTTP_ERROR = "PROPOSER_HTTP_ERROR"

# --- Critic ---
CRITIC_FAIL_CLOSED = "CRITIC_FAIL_CLOSED"
CRITIC_MALFORMED_JSON = "CRITIC_MALFORMED_JSON"
CRITIC_TIMEOUT = "CRITIC_TIMEOUT"
CRITIC_HTTP_ERROR = "CRITIC_HTTP_ERROR"
CRITIC_RATE_LIMIT = "CRITIC_RATE_LIMIT"
CRITIC_SCHEMA_INVALID = "CRITIC_SCHEMA_INVALID"

# --- Cross-cutting ---
GATE_HASH_MISMATCH = "GATE_HASH_MISMATCH"
SNAPSHOT_HASH_MISMATCH = "SNAPSHOT_HASH_MISMATCH"
DECISION_HASH_MISMATCH = "DECISION_HASH_MISMATCH"
CANDIDATE_NOT_AI_READY = "CANDIDATE_NOT_AI_READY"
DEFERRED_API_BUDGET = "DEFERRED_API_BUDGET"
INTERNAL_ERROR = "INTERNAL_ERROR"

DESCRIPTIONS = {
    PROPOSER_INVALID_DIRECTION: "Proposer proposed a direction opposite the upstream candidate's own direction - forced invalid, never silently corrected.",
    PROPOSER_MALFORMED: "Proposer output failed schema validation (missing/extra/invalid-enum field).",
    PROPOSER_TIMEOUT: "Proposer call did not complete within the configured timeout.",
    PROPOSER_EXCEPTION: "Proposer provider raised an unexpected exception.",
    PROPOSER_SNAPSHOT_MISMATCH: "Proposer output references a snapshot_id/hash that does not match the bundle's own context snapshot.",
    PROPOSER_RATE_LIMIT: "Proposer provider returned a rate-limit error.",
    PROPOSER_HTTP_ERROR: "Proposer provider returned an HTTP error.",
    CRITIC_FAIL_CLOSED: "Critic call failed in some way (timeout/HTTP/rate-limit/malformed/schema-invalid) - treated as a hard stop, never as PASS.",
    CRITIC_MALFORMED_JSON: "Critic response was not valid JSON.",
    CRITIC_TIMEOUT: "Critic call did not complete within the configured timeout.",
    CRITIC_HTTP_ERROR: "Critic provider returned an HTTP error.",
    CRITIC_RATE_LIMIT: "Critic provider returned a rate-limit error.",
    CRITIC_SCHEMA_INVALID: "Critic response failed schema validation after JSON parsing.",
    GATE_HASH_MISMATCH: "The strict_candidate_gate record's own recomputed gate_hash does not match its stored value, or does not match what a downstream record claims to be bound to.",
    SNAPSHOT_HASH_MISMATCH: "The ai_market_context snapshot's own recomputed snapshot_hash does not match its stored value, or does not match what a downstream record claims to be bound to.",
    DECISION_HASH_MISMATCH: "A reconciliation input's hash binding (candidate_id/gate_id/gate_hash/snapshot_id/snapshot_hash) does not agree across proposal/critic/gate/context.",
    CANDIDATE_NOT_AI_READY: "The strict_candidate_gate record's final_status is not AI_READY or SHADOW_AI_READY - candidate may not enter this pipeline.",
    DEFERRED_API_BUDGET: "The hourly/daily critic-call cap or the daily USD budget was already exhausted - not disqualified, just not evaluated this run.",
    INTERNAL_ERROR: "An unexpected exception occurred during orchestration; fail-closed to DECISION_ERROR rather than propagate.",
}
