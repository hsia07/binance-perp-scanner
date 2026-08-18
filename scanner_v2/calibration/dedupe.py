"""Part I - overlapping signal (dedupe) policy.

DEDUPE_WINDOW_HOURS is fixed here, in this file, BEFORE any outcome data
has been examined (see the freeze manifest, which is generated in the same
commit as this file - no analysis run has happened yet that could bias the
choice). Rationale: an hourly shadow scan can re-flag the same symbol+
direction on consecutive hours purely because the underlying price move
hasn't fully played out yet - these are naturally the same underlying
market event, not independent signals. 4 hours is a round, defensible
choice (matches the shortest "multi-hour" forward horizon bucket used in
Part C) and is config'able for later, principled revision - never for
picking whichever number makes results look best after the fact.
"""

from typing import Dict, List

DEDUPE_WINDOW_HOURS = 4


def _parse_ts(ts: str):
    from datetime import datetime
    v = ts[:-1] + "+00:00" if ts.endswith("Z") else ts
    return datetime.fromisoformat(v)


def dedupe_events(events: List[Dict], window_hours: float = DEDUPE_WINDOW_HOURS) -> List[Dict]:
    """Deterministic: for each (symbol, direction) group, sorted by
    candidate_timestamp ascending, an event starts a NEW de-duped cohort
    only if more than `window_hours` have elapsed since the last event in
    that (symbol, direction) group. Returns one representative event per
    cohort - the FIRST (earliest) observation, since that's the actual
    signal moment; later re-flags within the window are the same event
    continuing, not new information.
    """
    directional = [e for e in events if e.get("candidate_status") == "CANDIDATE" and e.get("v2_direction")]
    groups: Dict[tuple, List[Dict]] = {}
    for e in directional:
        key = (e["symbol"], e["v2_direction"])
        groups.setdefault(key, []).append(e)

    deduped = []
    for key, group in groups.items():
        group_sorted = sorted(group, key=lambda e: (e["candidate_timestamp"], e.get("scan_id", "")))
        cohort_start = None
        for e in group_sorted:
            ts = _parse_ts(e["candidate_timestamp"])
            if cohort_start is None or (ts - cohort_start).total_seconds() / 3600.0 > window_hours:
                deduped.append(e)
                cohort_start = ts
    return deduped
