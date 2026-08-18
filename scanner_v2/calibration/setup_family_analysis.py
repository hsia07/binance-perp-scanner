"""Part G - setup family analysis. Same per-horizon stats as bucket
analysis, grouped by setup_family instead of score bucket.
PARABOLIC_EXHAUSTION_SHORT stays research-only/inactive: it is never
assigned by scanner_v2.setup_family.classify() (enforced/tested
elsewhere), so it will structurally always show n=0 here too - this module
does not special-case it, the upstream guarantee is what keeps it inert.
"""

from typing import Dict, List

from .. import setup_family
from . import outcome_engine
from .bucket_analysis import horizon_stats, index_outcomes


def analyze_setup_families(candidate_events: List[Dict], outcomes: List[Dict]) -> Dict:
    outcomes_by_event = index_outcomes(outcomes)
    report = {}

    for family in sorted(setup_family.ALL_FAMILIES):
        family_events = [e for e in candidate_events if e.get("setup_family") == family]
        scores = [
            (e["v2_long_score"] if e.get("v2_direction") == "LONG" else e["v2_short_score"])
            for e in family_events
            if e.get("v2_long_score") is not None and e.get("v2_short_score") is not None
        ]
        family_report = {
            "n_candidates": len(family_events),
            "score_distribution": {
                "min": min(scores) if scores else None,
                "max": max(scores) if scores else None,
                "mean": (sum(scores) / len(scores)) if scores else None,
            },
        }
        for horizon in outcome_engine.HORIZONS_SECONDS:
            outcomes_for_family = [
                outcomes_by_event.get(e["event_id"], {}).get(horizon) for e in family_events
            ]
            family_report[horizon] = horizon_stats(outcomes_for_family)
        report[family] = family_report

    return report
