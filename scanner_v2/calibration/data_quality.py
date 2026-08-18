"""Part J - data quality / survivorship tracking. An observation whose
outcome turned out badly (or whose symbol got delisted) is never silently
dropped from the denominator - it is retained and explicitly counted as
MISSING, so eligible_n always accounts for every observation that should
have an outcome by now.
"""

from datetime import datetime, timezone
from typing import Dict, List, Optional

from . import outcome_engine


def build_data_quality_report(
    candidate_events: List[Dict],
    outcomes: List[Dict],
    now: Optional[datetime] = None,
) -> Dict:
    now = now or datetime.now(timezone.utc)
    outcomes_by_key = {(o["event_id"], o["horizon"]): o for o in outcomes}

    report = {}
    for horizon in outcome_engine.HORIZONS_SECONDS:
        eligible_n = completed_n = missing_n = pending_n = 0
        for event in candidate_events:
            status = outcome_engine.horizon_status(event["candidate_timestamp"], horizon, now=now)
            if status == outcome_engine.STATUS_PENDING:
                pending_n += 1
                continue
            eligible_n += 1
            outcome = outcomes_by_key.get((event["event_id"], horizon))
            if outcome is None:
                # eligible (horizon elapsed) but the filler hasn't run yet /
                # hasn't reached it - counted as missing-for-now, not silently
                # dropped from the denominator.
                missing_n += 1
            elif outcome["status"] == outcome_engine.STATUS_COMPLETED:
                completed_n += 1
            else:
                missing_n += 1

        report[horizon] = {
            "eligible_n": eligible_n,
            "completed_n": completed_n,
            "missing_n": missing_n,
            "pending_n": pending_n,
        }

    report["total_candidate_events"] = len(candidate_events)
    return report
