"""Day-level candidate count + $ sub-budget for this package's own event
log (Part J/K). A local reimplementation of multi_agent_decision.audit.
check_budget's PATTERN (rolling-window log scan, one source of truth, no
separate counter file that could drift) - not an edit to that file, since
it reads a different log with a different schema.
"""

import json
import os
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import List, Optional

from . import config


@dataclass
class ShadowBudgetStatus:
    allowed: bool
    daily_count: int
    daily_cost_usd: float
    reason_code: Optional[str]


def _parse_iso(ts: str):
    if not ts:
        return None
    try:
        s = ts[:-1] + "+00:00" if ts.endswith("Z") else ts
        dt = datetime.fromisoformat(s)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except (ValueError, TypeError):
        return None


def _read_records(path: str) -> List[dict]:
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


def check_shadow_budget(now: datetime, path: Optional[str] = None) -> ShadowBudgetStatus:
    path = path or config.get_event_log_path()
    records = _read_records(path)
    day_ago = now - timedelta(days=1)

    daily_count = 0
    daily_cost = 0.0
    for r in records:
        ts = _parse_iso(r.get("evaluated_at", ""))
        if ts is None or ts < day_ago:
            continue
        daily_count += 1
        daily_cost += r.get("total_estimated_cost_usd") or 0.0

    if daily_count >= config.MAX_SHADOW_CANDIDATES_PER_DAY:
        return ShadowBudgetStatus(False, daily_count, daily_cost, "SHADOW_DAILY_CAP")
    if daily_cost >= config.SHADOW_DAILY_OPENAI_BUDGET_USD:
        return ShadowBudgetStatus(False, daily_count, daily_cost, "SHADOW_DAILY_USD_BUDGET")
    return ShadowBudgetStatus(True, daily_count, daily_cost, None)
