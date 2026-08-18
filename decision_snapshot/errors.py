"""Fail-closed rejection reason codes (STEP 6).

Every rejection produced anywhere in this package uses one of these codes,
so DECISION_SNAPSHOT_REJECTED events are machine-readable and stable.
"""

# Source artifact itself is unusable
ARTIFACT_INTEGRITY_FAIL = "ARTIFACT_INTEGRITY_FAIL"
SCHEMA_INVALID = "SCHEMA_INVALID"

# Candidate-level rejections
CANDIDATE_RUN_MISMATCH = "CANDIDATE_RUN_MISMATCH"
INVALID_CANDIDATE_STATE = "INVALID_CANDIDATE_STATE"
MISSING_REQUIRED_FIELD = "MISSING_REQUIRED_FIELD"
STALE_CORE_TIMEFRAME = "STALE_CORE_TIMEFRAME"
INVALID_NUMERIC_VALUE = "INVALID_NUMERIC_VALUE"
IMPOSSIBLE_TIMESTAMP = "IMPOSSIBLE_TIMESTAMP"
DUPLICATE_CANDIDATE_ID = "DUPLICATE_CANDIDATE_ID"

# Snapshot-level rejections (after construction, before hand-off)
SNAPSHOT_HASH_FAIL = "SNAPSHOT_HASH_FAIL"
SNAPSHOT_ID_COLLISION = "SNAPSHOT_ID_COLLISION"

ALL_REASON_CODES = {
    ARTIFACT_INTEGRITY_FAIL,
    SCHEMA_INVALID,
    CANDIDATE_RUN_MISMATCH,
    INVALID_CANDIDATE_STATE,
    MISSING_REQUIRED_FIELD,
    STALE_CORE_TIMEFRAME,
    INVALID_NUMERIC_VALUE,
    IMPOSSIBLE_TIMESTAMP,
    DUPLICATE_CANDIDATE_ID,
    SNAPSHOT_HASH_FAIL,
    SNAPSHOT_ID_COLLISION,
}


class DecisionSnapshotRejected(Exception):
    """Raised internally to fail closed. Callers should catch this and
    convert it into a DECISION_SNAPSHOT_REJECTED audit event rather than
    letting a candidate through in an unknown state."""

    def __init__(self, reason_code: str, detail: str = ""):
        if reason_code not in ALL_REASON_CODES:
            raise ValueError(f"Unknown reason_code: {reason_code}")
        self.reason_code = reason_code
        self.detail = detail
        super().__init__(f"{reason_code}: {detail}")
