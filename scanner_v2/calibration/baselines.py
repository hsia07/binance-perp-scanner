"""Part F - baselines/controls. Never look at V2's own win rate in
isolation - always compare against what a naive/random alternative would
have produced at the same moment.
"""

import random
from typing import Dict, List

RANDOM_BASELINE_SEED = 42  # fixed, documented, chosen before any outcome data existed


def partition_events(events: List[Dict]) -> Dict[str, List[Dict]]:
    """Partitions ONE scan's (or deduped) event set into the 5 groups
    Part F asks for, plus the non-candidate universe as a 6th control."""
    v2_candidates = [e for e in events if e.get("candidate_status") == "CANDIDATE"]
    old_candidates = [e for e in events if e.get("old_trigger")]

    v2_symbols = {e["symbol"] for e in v2_candidates}
    old_symbols = {e["symbol"] for e in old_candidates}

    overlap_symbols = v2_symbols & old_symbols
    v2_only_symbols = v2_symbols - old_symbols
    old_only_symbols = old_symbols - v2_symbols

    return {
        "v2_candidates": v2_candidates,
        "old_candidates": old_candidates,
        "overlap": [e for e in v2_candidates if e["symbol"] in overlap_symbols],
        "v2_only": [e for e in v2_candidates if e["symbol"] in v2_only_symbols],
        "old_only": [e for e in old_candidates if e["symbol"] in old_only_symbols],
        "non_candidate_universe": [
            e for e in events
            if e.get("candidate_status") != "CANDIDATE" and not e.get("old_trigger")
        ],
    }


def build_direction_matched_random_baseline(
    candidate_events: List[Dict],
    all_events: List[Dict],
    seed: int = RANDOM_BASELINE_SEED,
) -> List[Dict]:
    """For each real V2 candidate event, deterministically (seeded by
    event_id, so fully reproducible) pick a DIFFERENT symbol from the same
    scan's full universe and assign it the SAME direction and
    candidate_timestamp. Controls for "does picking a specific direction
    for a specific symbol beat just picking that direction on a random
    symbol at the same moment" - a direction-matched, not symbol-matched,
    control.
    """
    events_by_scan: Dict[str, List[Dict]] = {}
    for e in all_events:
        events_by_scan.setdefault(e["scan_id"], []).append(e)

    baseline_events = []
    for candidate in candidate_events:
        pool = [
            e for e in events_by_scan.get(candidate["scan_id"], [])
            if e["symbol"] != candidate["symbol"] and e.get("entry_price") is not None
        ]
        if not pool:
            continue
        pool_sorted = sorted(pool, key=lambda e: e["symbol"])  # deterministic order regardless of upstream ordering
        rng = random.Random(f"{seed}:{candidate['event_id']}")
        chosen = rng.choice(pool_sorted)

        baseline_events.append({
            **chosen,
            "event_id": f"baseline::{candidate['event_id']}",
            "v2_direction": candidate["v2_direction"],
            "candidate_timestamp": candidate["candidate_timestamp"],
            "candidate_status": "CANDIDATE",
            "source_candidate_event_id": candidate["event_id"],
            "baseline_symbol": chosen["symbol"],
        })
    return baseline_events
