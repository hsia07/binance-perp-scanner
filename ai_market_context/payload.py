"""Payload-size policy (Part P). Never hand an LLM thousands of raw
candles - the snapshot itself only carries the last closed candle + a
summary per timeframe (see klines_context.py). This module just measures
and reports what actually got produced, so token blowups are caught, not
guessed at.
"""

from typing import Dict

from . import config, schema


def count_fields(obj) -> int:
    if isinstance(obj, dict):
        return sum(1 + count_fields(v) for v in obj.values())
    if isinstance(obj, (list, tuple)):
        return sum(count_fields(v) for v in obj)
    return 0


def build_payload_report(snapshot: Dict) -> Dict:
    plain = {k: v for k, v in snapshot.items()}
    total_bytes = len(schema.canonical_json_bytes(plain))

    block_sizes = {}
    for key, value in plain.items():
        block_sizes[key] = len(schema.canonical_json_bytes(value))

    largest_blocks = sorted(block_sizes.items(), key=lambda kv: -kv[1])[:5]

    return {
        "total_bytes": total_bytes,
        "field_count": count_fields(plain),
        "largest_blocks": [{"block": k, "bytes": v} for k, v in largest_blocks],
        "within_bound": total_bytes <= config.MAX_SNAPSHOT_BYTES,
        "max_snapshot_bytes": config.MAX_SNAPSHOT_BYTES,
    }
