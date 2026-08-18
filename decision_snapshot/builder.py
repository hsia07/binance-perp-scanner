"""Orchestrates: load artifact -> select candidates -> build frozen
snapshots -> fail closed on any violation -> emit audit events (STEP 8).

This module is the only place that touches the filesystem for artifact
input and event-log output. It never calls Binance or an LLM.
"""

import json
import os
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

from . import candidate_selector, errors, schema
from .hashing import file_sha256

REQUIRED_ARTIFACT_KEYS = {
    "scan_id", "started_at", "completed_at", "scan_status",
    "universe", "audit", "roster",
}


def load_artifact(path: str) -> Tuple[Dict, str]:
    """Read the artifact file and return (parsed_dict, source_artifact_sha256).
    Raises DecisionSnapshotRejected on any integrity/schema problem.
    """
    if not os.path.exists(path):
        raise errors.DecisionSnapshotRejected(errors.ARTIFACT_INTEGRITY_FAIL, f"not found: {path}")

    source_sha256 = file_sha256(path)

    try:
        with open(path, "r", encoding="utf-8") as f:
            artifact = json.load(f)
    except (OSError, json.JSONDecodeError) as e:
        raise errors.DecisionSnapshotRejected(errors.ARTIFACT_INTEGRITY_FAIL, str(e))

    if not isinstance(artifact, dict):
        raise errors.DecisionSnapshotRejected(errors.SCHEMA_INVALID, "artifact root is not an object")

    missing = REQUIRED_ARTIFACT_KEYS - set(artifact.keys())
    if missing:
        raise errors.DecisionSnapshotRejected(errors.SCHEMA_INVALID, f"missing keys: {sorted(missing)}")

    return artifact, source_sha256


def verify_candidate_belongs_to_run(candidate_id: str, scan_run_id: str) -> None:
    if not candidate_id.startswith(f"{scan_run_id}::"):
        raise errors.DecisionSnapshotRejected(
            errors.CANDIDATE_RUN_MISMATCH, f"candidate_id={candidate_id} scan_run_id={scan_run_id}"
        )


def emit_created_event(snap: Dict) -> Dict:
    return {
        "event": "DECISION_SNAPSHOT_CREATED",
        "scan_run_id": snap["scan_run_id"],
        "candidate_id": snap["candidate_id"],
        "snapshot_id": snap["snapshot_id"],
        "snapshot_sha256": snap["snapshot_sha256"],
        "source_artifact_sha256": snap["source_artifact_sha256"],
        "created_at": datetime.now(timezone.utc).isoformat(),
        "schema_version": snap["schema_version"],
    }


def emit_rejected_event(
    scan_run_id: Optional[str],
    symbol: Optional[str],
    reason_code: str,
    detail: str = "",
) -> Dict:
    return {
        "event": "DECISION_SNAPSHOT_REJECTED",
        "scan_run_id": scan_run_id,
        "symbol": symbol,
        "reason_code": reason_code,
        "detail": detail,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "schema_version": schema.SCHEMA_VERSION,
    }


def append_events(events: List[Dict], path: str) -> None:
    if not events:
        return
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        for event in events:
            f.write(json.dumps(event, sort_keys=True) + "\n")


def build_snapshots_for_run(
    artifact_path: str,
    candidate_cap: Optional[int] = None,
    events_log_path: Optional[str] = None,
    generated_at: Optional[str] = None,
) -> Dict:
    """Full M1A pipeline for one artifact. Returns:
      {
        "scan_run_id": str | None,
        "source_artifact_sha256": str | None,
        "snapshots": [FrozenDecisionSnapshotV1, ...],
        "rejections": [{"symbol":..., "reason_code":..., "detail":...}, ...],
        "events": [DECISION_SNAPSHOT_CREATED | DECISION_SNAPSHOT_REJECTED, ...],
      }
    Never raises for per-candidate problems - those become rejections.
    Only artifact-level integrity/schema failures raise, since there is
    nothing safe to iterate at that point.
    """
    events: List[Dict] = []

    try:
        artifact, source_sha256 = load_artifact(artifact_path)
    except errors.DecisionSnapshotRejected as e:
        event = emit_rejected_event(None, None, e.reason_code, e.detail)
        events.append(event)
        if events_log_path:
            append_events(events, events_log_path)
        return {
            "scan_run_id": None,
            "source_artifact_sha256": None,
            "snapshots": [],
            "rejections": [{"symbol": None, "reason_code": e.reason_code, "detail": e.detail}],
            "events": events,
        }

    scan_run_id = artifact["scan_id"]
    candidates = candidate_selector.select(artifact, candidate_cap=candidate_cap)

    snapshots: List[Dict] = []
    rejections: List[Dict] = []
    seen_candidate_ids = set()
    seen_snapshot_ids = set()

    for candidate_record in candidates:
        symbol = candidate_record.get("symbol")
        try:
            candidate_id = schema.make_candidate_id(scan_run_id, symbol)
            if candidate_id in seen_candidate_ids:
                raise errors.DecisionSnapshotRejected(errors.DUPLICATE_CANDIDATE_ID, candidate_id)

            snap = schema.build_frozen_snapshot(
                artifact, candidate_record, source_sha256, artifact_path, generated_at=generated_at
            )

            if not schema.verify_content_hash(snap):
                raise errors.DecisionSnapshotRejected(errors.SNAPSHOT_HASH_FAIL, snap["snapshot_id"])

            if snap["snapshot_id"] in seen_snapshot_ids:
                raise errors.DecisionSnapshotRejected(errors.SNAPSHOT_ID_COLLISION, snap["snapshot_id"])

            seen_candidate_ids.add(candidate_id)
            seen_snapshot_ids.add(snap["snapshot_id"])
            snapshots.append(snap)
            events.append(emit_created_event(snap))

        except errors.DecisionSnapshotRejected as e:
            rejections.append({"symbol": symbol, "reason_code": e.reason_code, "detail": e.detail})
            events.append(emit_rejected_event(scan_run_id, symbol, e.reason_code, e.detail))

    if events_log_path:
        append_events(events, events_log_path)

    return {
        "scan_run_id": scan_run_id,
        "source_artifact_sha256": source_sha256,
        "snapshots": snapshots,
        "rejections": rejections,
        "events": events,
    }
