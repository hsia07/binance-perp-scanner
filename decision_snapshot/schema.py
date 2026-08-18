"""FrozenDecisionSnapshotV1 construction (STEP 3 + STEP 6).

Builds one immutable, content-hashed snapshot per eligible candidate from
an already-loaded scanner artifact dict. Never touches the network. Every
rejection is a DecisionSnapshotRejected with a STEP-6 reason code - callers
must catch it and emit DECISION_SNAPSHOT_REJECTED rather than letting a
malformed candidate through.
"""

import math
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from . import errors
from .hashing import content_hash, sha256_hex

SCHEMA_VERSION = "FrozenDecisionSnapshotV1"

# Fields excluded from the content hash: both are provenance about *when*
# this snapshot object was materialized, not about the frozen content it
# describes. Excluding them is what makes "same artifact + same candidate +
# same schema version -> same hash" true regardless of when you replay it
# (STEP 7 item 14).
_HASH_EXCLUDED_KEYS = {"generated_at", "snapshot_sha256"}

ELIGIBLE_DECISIONS = {"LONG", "SHORT"}


class FrozenDict(dict):
    """A dict subclass that raises on any mutation attempt. Still a real
    dict for isinstance checks and json.dumps, so hashing/serialization
    code needs no special-casing - it just can't be written to."""

    __slots__ = ()

    def _immutable(self, *_args, **_kwargs):
        raise TypeError("FrozenDecisionSnapshotV1 is immutable")

    __setitem__ = _immutable
    __delitem__ = _immutable
    clear = _immutable
    pop = _immutable
    popitem = _immutable
    setdefault = _immutable
    update = _immutable


def _deep_freeze(obj: Any) -> Any:
    if isinstance(obj, dict):
        return FrozenDict({k: _deep_freeze(v) for k, v in obj.items()})
    if isinstance(obj, list):
        return tuple(_deep_freeze(v) for v in obj)
    return obj


def make_candidate_id(scan_run_id: str, symbol: str) -> str:
    return f"{scan_run_id}::{symbol}"


def make_snapshot_id(scan_run_id: str, candidate_id: str, source_artifact_sha256: str) -> str:
    """Deterministic, not random - so replay reproduces the same id."""
    basis = "|".join([SCHEMA_VERSION, scan_run_id, candidate_id, source_artifact_sha256])
    return "snap_" + sha256_hex(basis.encode("utf-8"))[:32]


def _is_finite_number(x: Any) -> bool:
    if isinstance(x, bool):
        return False
    if not isinstance(x, (int, float)):
        return False
    return math.isfinite(x)


def _parse_iso8601(value: Any) -> Optional[datetime]:
    if not isinstance(value, str) or not value:
        return None
    try:
        v = value[:-1] + "+00:00" if value.endswith("Z") else value
        return datetime.fromisoformat(v)
    except ValueError:
        return None


def _check_numeric_fields(obj: Dict, path: str = "") -> None:
    """Recursively reject NaN/inf anywhere in a nested dict of numbers."""
    for key, value in obj.items():
        full_path = f"{path}.{key}" if path else key
        if isinstance(value, dict):
            _check_numeric_fields(value, full_path)
        elif isinstance(value, float):
            if not math.isfinite(value):
                raise errors.DecisionSnapshotRejected(
                    errors.INVALID_NUMERIC_VALUE, f"{full_path} = {value}"
                )


def build_frozen_snapshot(
    artifact: Dict,
    candidate_record: Dict,
    source_artifact_sha256: str,
    source_artifact_path: str,
    generated_at: Optional[str] = None,
) -> Dict:
    """Build one FrozenDecisionSnapshotV1 for a single candidate record
    (the shape produced by scanner.runner.ScannerRunner._build_candidates).

    Raises DecisionSnapshotRejected (never returns a partially-built dict)
    on any STEP-6 fail-closed condition.
    """
    scan_run_id = artifact.get("scan_id")
    if not scan_run_id:
        raise errors.DecisionSnapshotRejected(errors.SCHEMA_INVALID, "artifact missing scan_id")

    symbol = candidate_record.get("symbol")
    if not symbol:
        raise errors.DecisionSnapshotRejected(errors.MISSING_REQUIRED_FIELD, "candidate missing symbol")

    decision_block = candidate_record.get("decision") or {}
    decision = decision_block.get("decision")
    if decision not in ELIGIBLE_DECISIONS:
        raise errors.DecisionSnapshotRejected(
            errors.INVALID_CANDIDATE_STATE, f"{symbol}: decision={decision!r}"
        )

    stage1 = candidate_record.get("stage1") or {}
    deep_scan = candidate_record.get("deep_scan") or {}
    indicators_1h = deep_scan.get("indicators_1h") or {}
    geometry = decision_block.get("geometry")

    # --- required fields (STEP 6) ---
    mark_price = stage1.get("mark_price")
    if mark_price is None:
        raise errors.DecisionSnapshotRejected(errors.MISSING_REQUIRED_FIELD, f"{symbol}: stage1.mark_price")

    atr = indicators_1h.get("atr")
    if atr is None:
        raise errors.DecisionSnapshotRejected(errors.MISSING_REQUIRED_FIELD, f"{symbol}: deep_scan.indicators_1h.atr")

    if geometry is None:
        # decision_gate only lets LONG/SHORT survive when geometry was
        # successfully computed and passed the RR/ATR gates - if it is
        # absent here the upstream contract has drifted; fail closed.
        raise errors.DecisionSnapshotRejected(errors.MISSING_REQUIRED_FIELD, f"{symbol}: decision.geometry")

    # --- staleness (STEP 6): use the scan's own freshness verdict, not
    # wall-clock "now", so this check is replay-stable ---
    if deep_scan.get("deep_scan_status") != "DEEP_SCAN_COMPLETE":
        raise errors.DecisionSnapshotRejected(errors.STALE_CORE_TIMEFRAME, f"{symbol}: deep_scan_status")
    if artifact.get("audit", {}).get("all_fresh") is not True:
        raise errors.DecisionSnapshotRejected(errors.STALE_CORE_TIMEFRAME, f"{symbol}: audit.all_fresh != true")

    # --- timestamps sanity ---
    started = _parse_iso8601(artifact.get("started_at"))
    completed = _parse_iso8601(artifact.get("completed_at"))
    if started is None or completed is None or completed < started:
        raise errors.DecisionSnapshotRejected(
            errors.IMPOSSIBLE_TIMESTAMP, f"started_at={artifact.get('started_at')} completed_at={artifact.get('completed_at')}"
        )

    candidate_id = make_candidate_id(scan_run_id, symbol)
    snapshot_id = make_snapshot_id(scan_run_id, candidate_id, source_artifact_sha256)

    missing_fields = []

    def present(value, field_path):
        if value is None:
            missing_fields.append(field_path)
        return value

    indicators_5m = deep_scan.get("indicators_5m") or {}
    indicators_15m = deep_scan.get("indicators_15m") or {}

    snapshot: Dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "snapshot_id": snapshot_id,
        "scan_run_id": scan_run_id,
        "candidate_id": candidate_id,
        "source_artifact_sha256": source_artifact_sha256,

        "symbol": symbol,
        "market_type": "USDM_PERPETUAL",
        "contract_type": candidate_record.get("contract_type", "PERPETUAL"),

        "scanner": {
            "verdict": decision,
            "direction": decision,
            "setup_type": present(decision_block.get("setup_quality"), "scanner.setup_type"),
            "score": present(decision_block.get("score"), "scanner.score"),
            "reason_codes": decision_block.get("reasons") or [],
        },

        "market": {
            "reference_price": present(stage1.get("last_price"), "market.reference_price"),
            "mark_price": mark_price,
            "index_price": present(stage1.get("index_price"), "market.index_price"),
        },

        "klines": {
            "5m": {"count": deep_scan.get("klines_5m_count")} if "klines_5m_count" in deep_scan else None,
            "15m": {"count": deep_scan.get("klines_15m_count")} if "klines_15m_count" in deep_scan else None,
            "1h": {"count": deep_scan.get("klines_1h_count")} if "klines_1h_count" in deep_scan else None,
            "4h": None,  # not computed upstream - see GAPS
            "1d": None,  # not computed upstream - see GAPS
        },

        "volume": {
            "raw": present(stage1.get("volume_24h"), "volume.raw"),
            "relative": indicators_1h.get("rvol"),
            "expansion_metrics": None,  # not computed upstream - see GAPS
        },

        "open_interest": {
            "current": deep_scan.get("open_interest"),
            "historical_points": None,  # not computed upstream - see GAPS
            "trajectory": None,         # not computed upstream - see GAPS
        },

        "taker_flow": None,  # not computed upstream - see GAPS

        "funding": {
            "current_rate": stage1.get("funding_rate"),
            "avg_funding_24h": deep_scan.get("avg_funding"),
        },

        "microstructure": {
            "spread": stage1.get("spread"),
            "spread_bps": stage1.get("spread_bps"),
            "bid_depth": deep_scan.get("bid_depth"),
            "ask_depth": deep_scan.get("ask_depth"),
        },

        "regime": None,  # not computed upstream - see GAPS

        "trade_plan": {
            "proposed_entry": geometry.get("ideal_entry"),
            "proposed_stop": geometry.get("stop_price"),
            "targets": [geometry.get("target_price")],
            "rr": geometry.get("rr"),
            "invalidation": f"price crosses stop_price ({geometry.get('stop_price')})",
        },

        "indicators": {
            "5m": indicators_5m or None,
            "15m": indicators_15m or None,
            "1h": indicators_1h or None,
        },

        "data_quality": {
            "scan_started_at": artifact.get("started_at"),
            "scan_completed_at": artifact.get("completed_at"),
            "max_data_age_seconds": artifact.get("audit", {}).get("max_data_age_seconds"),
            "all_fresh": artifact.get("audit", {}).get("all_fresh"),
            "missing_fields": missing_fields,
            "quality_flags": [],
        },

        "provenance": {
            "scan_id": artifact.get("scan_id"),
            "scan_status": artifact.get("scan_status"),
            "source_artifact_path": source_artifact_path,
        },

        "generated_at": generated_at or datetime.now(timezone.utc).isoformat(),
    }

    _check_numeric_fields(snapshot)

    snapshot["snapshot_sha256"] = compute_content_hash(snapshot)
    return _deep_freeze(snapshot)


def compute_content_hash(snapshot: Dict) -> str:
    """Hash everything except the provenance-only excluded keys."""
    hashable = {k: v for k, v in snapshot.items() if k not in _HASH_EXCLUDED_KEYS}
    return content_hash(hashable)


def verify_content_hash(snapshot: Dict) -> bool:
    claimed = snapshot.get("snapshot_sha256")
    return claimed == compute_content_hash(snapshot)
