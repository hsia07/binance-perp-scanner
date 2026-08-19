"""Append-only audit log (Part M) + cost/rate budget enforcement (Part N).
Budget counters are recomputed by scanning the append-only log's own
timestamps (rolling 1h/24h windows) - one source of truth, no separate
counter file that could drift from the log if a crash happens between
incrementing a counter and appending the record it was counting.
"""

import json
import os
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

from . import config, pricing

_API_KEY_LEAK_MARKERS = ("sk-",)  # OpenAI API keys always start with this prefix


@dataclass
class BudgetStatus:
    allowed: bool
    hourly_count: int
    daily_count: int
    daily_cost_usd: float
    reason_code: Optional[str]


def parse_iso(ts: str) -> Optional[datetime]:
    if not ts:
        return None
    try:
        s = ts[:-1] + "+00:00" if ts.endswith("Z") else ts
        dt = datetime.fromisoformat(s)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except (ValueError, TypeError):
        return None


def _read_records(path: str) -> List[Dict]:
    if not os.path.exists(path):
        return []
    records = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return records


def check_budget(now: datetime, path: Optional[str] = None) -> BudgetStatus:
    path = path or config.AUDIT_LOG_PATH
    records = _read_records(path)
    critic_records = [r for r in records if r.get("provider") == "OPENAI"]

    hour_ago = now - timedelta(hours=1)
    day_ago = now - timedelta(days=1)
    hourly_count = 0
    daily_count = 0
    daily_cost = 0.0
    for r in critic_records:
        ts = parse_iso(r.get("created_at", ""))
        if ts is None:
            continue
        if ts >= day_ago:
            daily_count += 1
            daily_cost += r.get("estimated_api_cost") or 0.0
        if ts >= hour_ago:
            hourly_count += 1

    if hourly_count >= config.MAX_CRITIC_CALLS_PER_HOUR:
        return BudgetStatus(False, hourly_count, daily_count, daily_cost, "HOURLY_CAP")
    if daily_count >= config.MAX_CRITIC_CALLS_PER_DAY:
        return BudgetStatus(False, hourly_count, daily_count, daily_cost, "DAILY_CAP")
    if daily_cost >= config.DAILY_OPENAI_BUDGET_USD:
        return BudgetStatus(False, hourly_count, daily_count, daily_cost, "DAILY_USD_BUDGET")
    return BudgetStatus(True, hourly_count, daily_count, daily_cost, None)


def estimate_cost(model: str, input_tokens: Optional[int], output_tokens: Optional[int]) -> Optional[float]:
    return pricing.estimate_cost_usd(model, input_tokens, output_tokens)


def append_record(record: Dict, path: Optional[str] = None) -> None:
    path = path or config.AUDIT_LOG_PATH
    serialized = json.dumps(record, sort_keys=True, default=str)
    # Explicit redaction guard: the real OPENAI_API_KEY (if set) must never
    # appear in what we're about to write, and no OpenAI-shaped key
    # ("sk-...") should ever appear regardless.
    if config.OPENAI_API_KEY and config.OPENAI_API_KEY in serialized:
        raise RuntimeError("refusing to write audit record: contains the real OPENAI_API_KEY value")
    for marker in _API_KEY_LEAK_MARKERS:
        if marker in serialized:
            raise RuntimeError(f"refusing to write audit record: contains a potential API-key-shaped string ({marker!r})")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(serialized + "\n")


def build_audit_entry(*, candidate_id, gate_record, context_snapshot, proposal, critic, decision,
                       provider, model, latency_ms, input_tokens, output_tokens, created_at) -> Dict:
    estimated_cost = estimate_cost(model, input_tokens, output_tokens) if provider == "OPENAI" else None
    return {
        "candidate_id": candidate_id,
        "gate_id": (gate_record or {}).get("gate_id"), "gate_hash": (gate_record or {}).get("gate_hash"),
        "snapshot_id": (context_snapshot or {}).get("snapshot_id"), "snapshot_hash": (context_snapshot or {}).get("snapshot_hash"),
        "proposal_id": (proposal or {}).get("proposal_id"), "proposal_hash": (proposal or {}).get("proposal_hash"),
        "critic_id": (critic or {}).get("critic_id"), "critic_hash": (critic or {}).get("critic_hash"),
        "decision_id": (decision or {}).get("decision_id"), "decision_hash": (decision or {}).get("decision_hash"),
        "provider": provider, "model": model,
        "created_at": created_at, "latency_ms": latency_ms,
        "token_usage": {"input_tokens": input_tokens, "output_tokens": output_tokens},
        "estimated_api_cost": estimated_cost,
        "status": (decision or {}).get("final_status"),
        "reason_codes": (decision or {}).get("reason_codes", []),
    }
