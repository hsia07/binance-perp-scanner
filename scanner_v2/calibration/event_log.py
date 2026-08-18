"""Part B - immutable append-only candidate event log.

Every hourly shadow scan appends one CANDIDATE_EVENT per symbol (matching
`stage1_v2_shadow.json`'s content, whatever candidate_status - "every
valid perpetual" per the universe-coverage invariant, not just eligible
ones, so data-quality/coverage analysis in Part J has the full picture) to
`artifacts/stage1_v2_candidate_events.jsonl`. Lines are only ever appended,
never rewritten - `candidate_timestamp` is set once (already immutable via
scanner_v2.schema.FrozenDict) and this module never opens the file in a
truncating mode.
"""

import hashlib
import json
import os
from typing import Dict, List

from ..schema import _deep_freeze

EVENT_FIELDS = (
    "event_id", "scan_id", "candidate_timestamp", "symbol",
    "entry_price", "v2_long_score", "v2_short_score", "v2_direction",
    "candidate_status", "setup_family", "feature_components",
    "execution_gate", "spread_bps", "funding_rate", "btc_regime",
    "old_trigger", "old_trigger_reason",
)


def make_event_id(scan_id: str, symbol: str) -> str:
    """Deterministic, not random - the same (scan_id, symbol) pair always
    produces the same event_id, so re-running the same scan idempotently
    (e.g. a retry) does not create a duplicate logical event."""
    basis = f"{scan_id}::{symbol}"
    return hashlib.sha256(basis.encode("utf-8")).hexdigest()[:24]


def build_event(scan_id: str, shadow_record: Dict, btc_regime: float) -> Dict:
    """shadow_record is one entry from scanner_v2.shadow.run_shadow's
    shadow_records (a FrozenDict). Extracts exactly the Part-B required
    fields, plus event_id for RAW/DEDUPED reconciliation."""
    symbol = shadow_record["symbol"]
    dq = shadow_record.get("data_quality", {}) or {}
    components = shadow_record.get("v2_feature_components", {}) or {}

    event = {
        "event_id": make_event_id(scan_id, symbol),
        "scan_id": scan_id,
        "candidate_timestamp": shadow_record["candidate_timestamp"],
        "symbol": symbol,
        "entry_price": dq.get("mark_price"),
        "v2_long_score": shadow_record.get("v2_long_score"),
        "v2_short_score": shadow_record.get("v2_short_score"),
        "v2_direction": shadow_record.get("v2_direction"),
        "candidate_status": shadow_record.get("candidate_status"),
        "setup_family": shadow_record.get("setup_family"),
        "feature_components": dict(components),
        "execution_gate": shadow_record.get("execution_gate"),
        "spread_bps": dq.get("spread_bps"),
        "funding_rate": dq.get("funding_rate"),
        "btc_regime": btc_regime,
        "old_trigger": shadow_record.get("old_trigger"),
        "old_trigger_reason": list(shadow_record.get("old_trigger_reason") or []),
    }
    return _deep_freeze(event)


def append_events(events: List[Dict], path: str) -> None:
    if not events:
        return
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        for event in events:
            f.write(json.dumps(event, sort_keys=True) + "\n")


def read_events(path: str) -> List[Dict]:
    if not os.path.exists(path):
        return []
    events = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                events.append(json.loads(line))
    return events
