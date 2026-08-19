"""Immutability, canonicalization, and hashing for Proposer/Critic/
Reconciliation records. Self-contained - a 4th independent copy of the
same small, proven FrozenDict/canonical-hash pattern already used
independently by decision_snapshot, ai_market_context, and
strict_candidate_gate, consistent with the established precedent that
each contract package stays self-verifiable with zero schema coupling to
the others.
"""

import hashlib
import json
from typing import Any, Dict

SCHEMA_VERSION = "multi_agent_decision_v1"

PROPOSAL_HASH_EXCLUDED_KEYS = {"created_at", "proposal_hash"}
CRITIC_HASH_EXCLUDED_KEYS = {"created_at", "critic_hash"}
DECISION_HASH_EXCLUDED_KEYS = {"created_at", "decision_hash"}


class FrozenDict(dict):
    """A dict subclass that raises on any mutation attempt."""

    __slots__ = ()

    def _immutable(self, *_a, **_k):
        raise TypeError("multi_agent_decision record is immutable")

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


def _compute_hash(record: Dict, exclude_keys: set) -> str:
    hashable = {k: v for k, v in record.items() if k not in exclude_keys}
    return content_hash(hashable)


def compute_proposal_hash(record: Dict) -> str:
    return _compute_hash(record, PROPOSAL_HASH_EXCLUDED_KEYS)


def verify_proposal_hash(record: Dict) -> bool:
    return record.get("proposal_hash") == compute_proposal_hash(record)


def compute_critic_hash(record: Dict) -> str:
    return _compute_hash(record, CRITIC_HASH_EXCLUDED_KEYS)


def verify_critic_hash(record: Dict) -> bool:
    return record.get("critic_hash") == compute_critic_hash(record)


def compute_decision_hash(record: Dict) -> str:
    return _compute_hash(record, DECISION_HASH_EXCLUDED_KEYS)


def verify_decision_hash(record: Dict) -> bool:
    return record.get("decision_hash") == compute_decision_hash(record)


def _make_id(prefix: str, *parts: str) -> str:
    """Deterministic, not random: same parts always yield the same id."""
    basis = "|".join([SCHEMA_VERSION, *parts])
    return f"{prefix}_" + sha256_hex(basis.encode("utf-8"))[:32]


def make_proposal_id(candidate_id: str, gate_id: str, created_at: str) -> str:
    return _make_id("prop", candidate_id, gate_id, created_at)


def make_critic_id(candidate_id: str, proposal_id: str, created_at: str) -> str:
    return _make_id("crit", candidate_id, proposal_id, created_at)


def make_decision_id(candidate_id: str, proposal_id: str, critic_id: str, created_at: str) -> str:
    return _make_id("dec", candidate_id, proposal_id, critic_id, created_at)
