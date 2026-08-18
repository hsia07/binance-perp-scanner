"""Canonical serialization and content hashing.

All hashes in this package are SHA256 over a canonical JSON encoding:
UTF-8, keys sorted, no insignificant whitespace, ASCII-safe. This is the
one place that encoding lives, so "same content -> same hash" holds for
every caller (STEP 5 / STEP 7 item 13).
"""

import hashlib
import json
from typing import Any


def canonical_json_bytes(obj: Any) -> bytes:
    return json.dumps(
        obj,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("utf-8")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def content_hash(obj: Any) -> str:
    """SHA256 of an object's canonical JSON encoding."""
    return sha256_hex(canonical_json_bytes(obj))


def file_sha256(path: str) -> str:
    """SHA256 of a file's raw bytes (used for source_artifact_sha256 -
    this is the artifact as GitHub Actions produced it, not a re-encoding)."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()
