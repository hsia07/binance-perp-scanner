"""Part H - feature information audit. Reports observed correlations only
- this milestone does not change any feature weight based on what it
finds here (scanner_v2/scoring.py, features.py, config.py are frozen, see
freeze.py).
"""

from typing import Dict, List

from . import stats_utils
from .bucket_analysis import index_outcomes

FEATURE_KEYS = (
    "momentum", "rs_rank_signed", "breakout_signed",
    "volume_bonus", "volatility_bonus",
)
TILT_KEYS = ("funding_tilt_long", "funding_tilt_short", "regime_tilt_long", "regime_tilt_short")


def _feature_series(events: List[Dict], key: str) -> List:
    return [(e.get("feature_components") or {}).get(key) for e in events]


def build_feature_correlation_matrix(events: List[Dict]) -> Dict:
    """Pairwise Pearson correlation across all logged candidate-eligible
    events (any candidate_status - correlation of the raw features doesn't
    require a directional score to exist)."""
    keys = FEATURE_KEYS + TILT_KEYS
    series = {k: _feature_series(events, k) for k in keys}

    matrix = {}
    for k1 in keys:
        matrix[k1] = {}
        for k2 in keys:
            matrix[k1][k2] = stats_utils.pearson_correlation(series[k1], series[k2])
    return matrix


def feature_vs_score(events: List[Dict]) -> Dict:
    """Correlation of each raw feature against the FULL score (long_score
    for LONG-direction events, short_score for SHORT) - checks whether a
    feature is actually moving the score in the direction its design
    intends."""
    directional = [e for e in events if e.get("v2_direction") in ("LONG", "SHORT")]
    scores = [
        (e["v2_long_score"] if e["v2_direction"] == "LONG" else e["v2_short_score"])
        for e in directional
    ]
    result = {}
    for key in FEATURE_KEYS:
        feat_series = _feature_series(directional, key)
        result[key] = stats_utils.pearson_correlation(feat_series, scores)
    return result


def feature_vs_forward_return(events: List[Dict], outcomes: List[Dict], horizon: str) -> Dict:
    """Correlation of each raw feature against realized forward directional
    return at one horizon, for candidate events only (need a direction to
    have a directional return)."""
    outcomes_by_event = index_outcomes(outcomes)
    candidate_events = [e for e in events if e.get("candidate_status") == "CANDIDATE"]

    returns = []
    feature_series = {k: [] for k in FEATURE_KEYS}
    for e in candidate_events:
        outcome = outcomes_by_event.get(e["event_id"], {}).get(horizon)
        ret = outcome["gross_return"] if outcome and outcome["status"] == "COMPLETED" else None
        returns.append(ret)
        for k in FEATURE_KEYS:
            feature_series[k].append((e.get("feature_components") or {}).get(k))

    return {
        k: stats_utils.pearson_correlation(feature_series[k], returns)
        for k in FEATURE_KEYS
    }


def build_feature_audit_report(events: List[Dict], outcomes: List[Dict]) -> Dict:
    return {
        "n_events": len(events),
        "n_outcomes_available": len(outcomes),
        "correlation_matrix": build_feature_correlation_matrix(events),
        "feature_vs_score": feature_vs_score(events),
        "feature_vs_forward_return": {
            horizon: feature_vs_forward_return(events, outcomes, horizon)
            for horizon in ("15m", "1h", "4h", "12h", "24h")
        },
        "note": (
            "Observation only - no weight in scanner_v2/scoring.py was changed based on "
            "this audit. Momentum/RS/breakout are known-correlated by construction "
            "(see scanner_v2/REDUNDANCY_AUDIT.md); this matrix reports the OBSERVED "
            "correlation from actual logged events, which may still be statistically "
            "unreliable with a small n_events."
        ),
    }
