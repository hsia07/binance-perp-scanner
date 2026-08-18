"""Append-only JSONL seen-candidate-id log, same pattern as
scanner_v2/calibration/event_log.py. Guarantees the same candidate_event_id
is never gated twice. Single-process runner - no locking needed, same
assumption event_log.py already makes.
"""

import json
import os
from typing import Optional, Set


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


def record_gated(candidate_event_id: str, gate_id: str, evaluated_at: str, path: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    record = {"candidate_event_id": candidate_event_id, "gate_id": gate_id, "evaluated_at": evaluated_at}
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

    def record_gated(self, candidate_event_id: str, gate_id: str, evaluated_at: str) -> None:
        record_gated(candidate_event_id, gate_id, evaluated_at, self.path)
        if self._seen is not None:
            self._seen.add(candidate_event_id)
