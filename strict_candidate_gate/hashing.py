"""Immutability, canonicalization, and hashing for gate records. Self-
contained - a third independent copy of the same small, proven
FrozenDict/canonical-hash pattern already used independently by
decision_snapshot and ai_market_context, consistent with the established
precedent that each contract package stays self-verifiable with zero
schema coupling to the others.
"""

import hashlib
import json
from typing import Any, Dict, Optional

SCHEMA_VERSION = "strict_candidate_gate_v1"

# evaluated_at is provenance-about-when, not part of the frozen decision
# content itself - excluding it (and gate_hash itself) is what makes "same
# candidate, same context, same rules -> same hash" true regardless of
# exactly when the record was materialized. Mirrors ai_market_context's
# generated_at exclusion and decision_snapshot's own precedent.
HASH_EXCLUDED_KEYS = {"evaluated_at", "gate_hash"}


class FrozenDict(dict):
    """A dict subclass that raises on any mutation attempt."""

    __slots__ = ()

    def _immutable(self, *_a, **_k):
        raise TypeError("strict_candidate_gate record is immutable")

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


def compute_gate_hash(record: Dict) -> str:
    hashable = {k: v for k, v in record.items() if k not in HASH_EXCLUDED_KEYS}
    return content_hash(hashable)


def verify_gate_hash(record: Dict) -> bool:
    return record.get("gate_hash") == compute_gate_hash(record)


def make_gate_id(candidate_event_id: str, evaluated_at: str) -> str:
    """Deterministic, not random: same (candidate, evaluated_at) always
    yields the same id."""
    basis = "|".join([SCHEMA_VERSION, candidate_event_id, evaluated_at])
    return "gate_" + sha256_hex(basis.encode("utf-8"))[:32]
