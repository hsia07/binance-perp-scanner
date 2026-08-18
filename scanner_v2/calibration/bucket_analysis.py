"""Part E - score-bucket analysis. Buckets are PRE-REGISTERED here, fixed
before any outcome data existed (this file is written in the same
commit/session as the freeze manifest, before a single forward outcome had
matured) - never adjusted after seeing results. LONG and SHORT analyzed
separately, every one of the 5 horizons computed, no cherry-picking a
favorite.
"""

from typing import Dict, List

from . import outcome_engine, stats_utils

# Pre-registered buckets - the exact example given in the task spec.
SCORE_BUCKETS = [
    (12, 15), (15, 18), (18, 21), (21, 24), (24, 27), (27, float("inf")),
]


def _bucket_label(lo: float, hi: float) -> str:
    return f"{lo}-{hi}" if hi != float("inf") else f"{lo}+"


def _bucket_for_score(score: float):
    for lo, hi in SCORE_BUCKETS:
        if lo <= score < hi:
            return _bucket_label(lo, hi)
    return None


def index_outcomes(outcomes: List[Dict]) -> Dict[str, Dict[str, Dict]]:
    by_event: Dict[str, Dict[str, Dict]] = {}
    for o in outcomes:
        by_event.setdefault(o["event_id"], {})[o["horizon"]] = o
    return by_event


def horizon_stats(outcomes_for_bucket: List[Dict]) -> Dict:
    completed = [o for o in outcomes_for_bucket if o and o["status"] == outcome_engine.STATUS_COMPLETED]
    n = len(completed)
    gross = [o["gross_return"] for o in completed]
    net = [o["net_return"] for o in completed]
    mfe = [o["mfe"] for o in completed]
    mae = [o["mae"] for o in completed]
    return {
        "n": n,
        "sample_status": stats_utils.sample_status(n),
        "mean_gross_return": stats_utils.safe_mean(gross),
        "median_gross_return": stats_utils.safe_median(gross),
        "mean_net_return": stats_utils.safe_mean(net),
        "median_net_return": stats_utils.safe_median(net),
        "win_rate": stats_utils.win_rate(gross),
        "mean_mfe": stats_utils.safe_mean(mfe),
        "mean_mae": stats_utils.safe_mean(mae),
    }


def analyze_score_buckets(candidate_events: List[Dict], outcomes: List[Dict]) -> Dict:
    """candidate_events: CANDIDATE-status events (from event_log, any
    source - raw or deduped, caller's choice - Part I requires both to be
    reported separately by calling this twice)."""
    outcomes_by_event = index_outcomes(outcomes)
    report = {"LONG": {}, "SHORT": {}}

    for direction in ("LONG", "SHORT"):
        score_key = "v2_long_score" if direction == "LONG" else "v2_short_score"
        dir_events = [e for e in candidate_events if e.get("v2_direction") == direction]

        for lo, hi in SCORE_BUCKETS:
            label = _bucket_label(lo, hi)
            bucket_events = [e for e in dir_events if e.get(score_key) is not None and lo <= e[score_key] < hi]
            bucket_report = {"n_candidates": len(bucket_events)}
            for horizon in outcome_engine.HORIZONS_SECONDS:
                outcomes_for_bucket = [
                    outcomes_by_event.get(e["event_id"], {}).get(horizon) for e in bucket_events
                ]
                bucket_report[horizon] = horizon_stats(outcomes_for_bucket)
            report[direction][label] = bucket_report

    return report
