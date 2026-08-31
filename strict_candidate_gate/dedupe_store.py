"""Append-only JSONL seen-candidate-id log, same pattern as
scanner_v2/calibration/event_log.py. Guarantees the same candidate_event_id
is never gated twice. Single-process runner - no locking needed, same
assumption event_log.py already makes.

PRODUCTION_EVENT_STORE_ISOLATION_M1: every write now goes through
store_guard.guard_write first (denies any write to the canonical
production path from an unauthorized source_component - see that module)
and carries additive writer-provenance metadata alongside the original
3 fields. candidate_event_id/gate_id/evaluated_at semantics and values
are unchanged; provenance is metadata only, never read by any gate
decision logic."""

import json
import os
import socket
from typing import Optional, Set

from . import store_guard

WRITER_SCHEMA_VERSION = "gate_store_writer_v2"


def _hostname() -> Optional[str]:
    try:
        return socket.gethostname()
    except Exception:
        return None


def _load_seen_ids(path: str) -> Set[str]:
    if not os.path.exists(path):
        return set()
    seen = set()
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            cid = record.get("candidate_event_id")
            if cid:
                seen.add(cid)
    return seen


def has_been_gated(candidate_event_id: str, path: str) -> bool:
    return candidate_event_id in _load_seen_ids(path)


def record_gated(
    candidate_event_id: str,
    gate_id: str,
    evaluated_at: str,
    path: str,
    *,
    scan_id: Optional[str] = None,
    symbol: Optional[str] = None,
    source_component: Optional[str] = None,
) -> None:
    store_guard.guard_write(path, source_component)

    os.makedirs(os.path.dirname(path), exist_ok=True)
    record = {
        "candidate_event_id": candidate_event_id,
        "gate_id": gate_id,
        "evaluated_at": evaluated_at,
        # --- provenance (metadata only - never read by gate decision logic) ---
        "scan_id": scan_id,
        "symbol": symbol,
        "source_component": source_component,
        "writer_pid": os.getpid(),
        "hostname": _hostname(),
        "git_commit": os.environ.get("GITHUB_SHA"),
        "workflow_run_id": os.environ.get("GITHUB_RUN_ID"),
        "writer_schema_version": WRITER_SCHEMA_VERSION,
    }
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(record, sort_keys=True) + "\n")


class InMemoryDedupeCache:
    """Optional in-run cache so a single evaluate_candidate() call doesn't
    re-read the whole file from disk for every candidate in a batch. Not
    required for correctness (the file is still the source of truth) -
    purely a performance convenience for callers processing many
    candidates in one run."""

    def __init__(self, path: str):
        self.path = path
        self._seen: Optional[Set[str]] = None

    def has_been_gated(self, candidate_event_id: str) -> bool:
        if self._seen is None:
            self._seen = _load_seen_ids(self.path)
        return candidate_event_id in self._seen

    def record_gated(
        self, candidate_event_id: str, gate_id: str, evaluated_at: str,
        *, scan_id: Optional[str] = None, symbol: Optional[str] = None, source_component: Optional[str] = None,
    ) -> None:
        record_gated(
            candidate_event_id, gate_id, evaluated_at, self.path,
            scan_id=scan_id, symbol=symbol, source_component=source_component,
        )
        if self._seen is not None:
            self._seen.add(candidate_event_id)
