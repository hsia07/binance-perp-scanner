"""PRE_CONTEXT_GATE (Part E) - uses only data that already exists. Zero new
Binance calls for any candidate rejected here.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Dict, List, Optional

from ai_market_context.identity import CandidateIdentity
from . import config, dedupe_store, identity_adapter, reason_codes as rc

STATUS_PASS = "PASS"
STATUS_REJECT = "REJECT"


@dataclass
class PreContextResult:
    status: str
    reason_codes: List[str]
    identity: Optional[CandidateIdentity]
    source_mode: Optional[str]


def _iso_to_ms(iso_ts: str) -> int:
    ts = iso_ts[:-1] + "+00:00" if iso_ts.endswith("Z") else iso_ts
    return int(datetime.fromisoformat(ts).timestamp() * 1000)


def _reject(codes) -> PreContextResult:
    return PreContextResult(status=STATUS_REJECT, reason_codes=list(codes), identity=None, source_mode=None)


def run_pre_context_gate(raw_candidate: Dict, source_hint: str, evaluated_at: str, dedupe_path: Optional[str] = None) -> PreContextResult:
    """source_hint must be identity_adapter.SOURCE_V1 or .SOURCE_V2_SHADOW.
    evaluated_at is an injectable ISO timestamp (mirrors ai_market_context's
    injectable snapshot_timestamp) so age/staleness checks are fully
    deterministic in tests."""
    dedupe_path = dedupe_path or config.get_duplicate_log_path()

    if not isinstance(raw_candidate, dict):
        return _reject([rc.REJECT_INVALID_CANDIDATE])

    # 5. Upstream failure - checked on raw fields BEFORE identity
    # resolution so a genuinely-vetoed/non-candidate upstream status gets
    # the specific REJECT_UPSTREAM_INVALID code. This has to happen first:
    # ai_market_context.identity.from_v2_event already raises ValueError
    # for both "malformed" and "not a directional CANDIDATE" alike, so
    # identity resolution alone can't distinguish them - peeking at the raw
    # status here is what makes the distinction possible.
    if source_hint == identity_adapter.SOURCE_V2_SHADOW:
        candidate_status = raw_candidate.get("candidate_status")
        if candidate_status in ("VETO", "NO_CANDIDATE"):
            return _reject([rc.REJECT_UPSTREAM_INVALID])
        if candidate_status != "CANDIDATE":
            return _reject([rc.REJECT_INVALID_CANDIDATE])
    elif source_hint == identity_adapter.SOURCE_V1:
        # decision_snapshot's own construction never actually lets a
        # WATCH/VETO/N8 verdict reach here (geometry is a required,
        # fail-closed field only populated for LONG/SHORT) - checked
        # anyway as defense-in-depth, never auto-promoting anything else.
        raw_direction = (raw_candidate.get("scanner") or {}).get("direction")
        if raw_direction is not None and raw_direction not in ("LONG", "SHORT"):
            return _reject([rc.REJECT_UPSTREAM_INVALID])
    else:
        return _reject([rc.REJECT_INVALID_CANDIDATE])

    # 1. Candidate identity validity (field presence/shape delegated to
    # ai_market_context.identity, reused not duplicated)
    identity = identity_adapter.resolve_identity(raw_candidate, source_hint)
    if identity is None:
        return _reject([rc.REJECT_INVALID_CANDIDATE])
    if identity.direction not in ("LONG", "SHORT"):
        return _reject([rc.REJECT_INVALID_CANDIDATE])
    if not identity.symbol or not identity.candidate_event_id or not identity.candidate_timestamp:
        return _reject([rc.REJECT_INVALID_CANDIDATE])

    try:
        source_mode = identity_adapter.classify_source_mode(identity)
    except ValueError:
        return _reject([rc.REJECT_INVALID_CANDIDATE])

    # 2. Candidate age. A negative age (candidate_timestamp in the future
    # relative to evaluated_at) is exactly as much an age-integrity
    # violation as a too-large positive one - both fail the same window
    # check, both classified REJECT_STALE_CANDIDATE.
    try:
        candidate_ms = _iso_to_ms(identity.candidate_timestamp)
        evaluated_ms = _iso_to_ms(evaluated_at)
    except (ValueError, TypeError):
        return _reject([rc.REJECT_INVALID_CANDIDATE])
    candidate_age_ms = evaluated_ms - candidate_ms
    if candidate_age_ms < 0 or candidate_age_ms > config.MAX_CANDIDATE_AGE_MS:
        return _reject([rc.REJECT_STALE_CANDIDATE])

    # 3. Duplicate protection
    if dedupe_store.has_been_gated(identity.candidate_event_id, dedupe_path):
        return _reject([rc.REJECT_DUPLICATE])

    # 4. Contradictory identity - the raw upstream direction field must
    # agree with the resolved identity's direction (structurally should
    # already hold given how resolve_identity is built; checked
    # defensively rather than trusted blindly).
    if source_hint == identity_adapter.SOURCE_V2_SHADOW:
        if raw_candidate.get("v2_direction") != identity.direction:
            return _reject([rc.REJECT_DIRECTION_CONFLICT])
    elif source_hint == identity_adapter.SOURCE_V1:
        raw_direction = (raw_candidate.get("scanner") or {}).get("direction")
        if raw_direction != identity.direction:
            return _reject([rc.REJECT_DIRECTION_CONFLICT])

    # 6. Instrument validity - reuse upstream evidence only, no new fetch.
    # Both V1 (universe-validated at runner.py Step1) and V2 (built off the
    # same universe/bulk feed) candidates only exist for symbols the
    # upstream universe builder already confirmed are valid, currently
    # trading USDⓈ-M perpetuals.
    if identity.contract_type != "PERPETUAL":
        return _reject([rc.REJECT_INSTRUMENT_INVALID])
    if identity.quote_asset == "UNKNOWN":
        return _reject([rc.REJECT_INSTRUMENT_INVALID])

    return PreContextResult(status=STATUS_PASS, reason_codes=[rc.PASS_PRE_CONTEXT], identity=identity, source_mode=source_mode)
