"""Immutability, canonicalization, and hashing (Part O). Self-contained -
duplicates the small, proven FrozenDict/canonical-hash pattern already used
independently by decision_snapshot and scanner_v2 rather than importing
either, per the explicit "do not create schema coupling, do not modify
decision_snapshot" constraint for this milestone.
"""

import hashlib
import json
from typing import Any, Dict, Optional

SCHEMA_VERSION = "ai_market_context_v1"

# Fields excluded from the content hash: provenance-about-when, not part of
# the frozen content itself. Excluding them is what makes "same candidate,
# same underlying facts -> same hash" true regardless of exactly when the
# snapshot object was materialized.
HASH_EXCLUDED_KEYS = {"generated_at", "snapshot_hash"}


class FrozenDict(dict):
    """A dict subclass that raises on any mutation attempt. Still a real
    dict for isinstance checks and json.dumps."""

    __slots__ = ()

    def _immutable(self, *_a, **_k):
        raise TypeError("ai_market_context snapshot is immutable")

    __setitem__ = _immutable
    __delitem__ = _immutable
    clear = _immutable
    pop = _immutable
    popitem = _immutable
    setdefault = _immutable
    update = _immutable


def deep_freeze(obj: Any) -> Any:
    if isinstance(obj, dict):
        return FrozenDict({k: deep_freeze(v) for k, v in obj.items()})
    if isinstance(obj, list):
        return tuple(deep_freeze(v) for v in obj)
    return obj


def canonical_json_bytes(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def content_hash(obj: Any) -> str:
    return sha256_hex(canonical_json_bytes(obj))


def compute_snapshot_hash(snapshot: Dict) -> str:
    hashable = {k: v for k, v in snapshot.items() if k not in HASH_EXCLUDED_KEYS}
    return content_hash(hashable)


def verify_snapshot_hash(snapshot: Dict) -> bool:
    return snapshot.get("snapshot_hash") == compute_snapshot_hash(snapshot)


def make_snapshot_id(candidate_event_id: str, symbol: str, snapshot_timestamp: str, parent_snapshot_id: Optional[str] = None) -> str:
    """Deterministic, not random: same (candidate, snapshot_timestamp,
    parent) always yields the same id. parent_snapshot_id participates in
    the id so a refresh (Part O) never collides with the snapshot it
    refreshes even if built in the same instant."""
    basis = "|".join([
        SCHEMA_VERSION, candidate_event_id, symbol, snapshot_timestamp, parent_snapshot_id or "",
    ])
    return "ctx_" + sha256_hex(basis.encode("utf-8"))[:32]
