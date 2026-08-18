"""Symmetric LONG/SHORT scoring with feature-family contribution caps
(Part D). LONG_SCORE and SHORT_SCORE are both derived from the *same*
signed `core` value through one shared, mirrored formula - this is what
makes them symmetric by construction, not by promise.
"""

from typing import Dict, Optional

from . import config, features, gates


def price_component(momentum_signed: Optional[float], rs_rank_signed_v: Optional[float], breakout_signed: Optional[float]) -> Optional[float]:
    """Sum of the three PRICE sub-features, then capped at FAMILY_CAP_PRICE.
    This cap is the redundancy mitigation: the three sub-features are
    naturally correlated (a strong-momentum symbol is often also
    high-RS-rank and near its 24h high), so summing them uncapped would let
    correlated features triple-stack into a fake high-conviction score.
    """
    parts = [v for v in (momentum_signed, rs_rank_signed_v, breakout_signed) if v is not None]
    if not parts:
        return None
    total = sum(parts)
    return max(-config.FAMILY_CAP_PRICE, min(config.FAMILY_CAP_PRICE, total))


def confirmation_multiplier(volume_bonus: Optional[float], volatility_bonus: Optional[float], execution_gate: str) -> float:
    """1 + volume_bonus + volatility_bonus, both >= 0, so this only ever
    amplifies an already-directional price_component - it can never invent
    direction on its own (VOLUME/VOLATILITY are confirmation-only per the
    plan, not independent directional axes). EXECUTION_PENALTY dampens the
    bonus portion (not the base 1.0) so a wide-but-not-vetoed spread still
    reduces conviction without ever flipping direction."""
    bonus = (volume_bonus or 0.0) + (volatility_bonus or 0.0)
    if execution_gate == gates.EXECUTION_PENALTY:
        bonus *= config.EXECUTION_PENALTY_DAMPENING
    return 1.0 + bonus


def compute_scores(feature_values: Dict, execution_gate: str) -> Dict:
    """feature_values must contain the raw inputs needed by features.py:
    price_change_percent, rs_percentile, breakout_prox, volume_percentile,
    range_pct_value, funding_rate, btc_price_change_percent.

    Returns a dict with long_score, short_score, and every intermediate
    component (for shadow-record observability / debugging), all of which
    are None wherever an upstream input was missing - never a fabricated
    number standing in for missing data.
    """
    momentum_v = features.momentum(feature_values.get("price_change_percent"))
    rs_v = features.rs_rank_signed(feature_values.get("rs_percentile"))
    breakout_v = features.breakout_proximity_signed(feature_values.get("breakout_prox"))
    price_comp = price_component(momentum_v, rs_v, breakout_v)

    volume_bonus = features.volume_rank_bonus(feature_values.get("volume_percentile"))
    volatility_bonus = features.volatility_bonus(feature_values.get("range_pct_value"))

    funding_raw = features.funding_tilt_raw(feature_values.get("funding_rate"))
    f_long = features.funding_tilt_long(funding_raw)
    f_short = features.funding_tilt_short(funding_raw)

    regime_raw = features.regime_tilt_raw(feature_values.get("btc_price_change_percent"))
    r_long = features.regime_tilt_long(regime_raw)
    r_short = features.regime_tilt_short(regime_raw)

    if price_comp is None:
        # No PRICE-family signal at all -> no directional core is
        # computable. Funding/regime tilts are still reported for
        # observability but cannot alone produce a candidate (see
        # config.V2_CANDIDATE_THRESHOLD invariant).
        core = None
        long_score = (f_long or 0.0) + (r_long or 0.0)
        short_score = (f_short or 0.0) + (r_short or 0.0)
    else:
        mult = confirmation_multiplier(volume_bonus, volatility_bonus, execution_gate)
        core = price_comp * mult
        long_score = max(0.0, core) + (f_long or 0.0) + (r_long or 0.0)
        short_score = max(0.0, -core) + (f_short or 0.0) + (r_short or 0.0)

    return {
        "long_score": round(long_score, 4),
        "short_score": round(short_score, 4),
        "components": {
            "momentum": momentum_v,
            "rs_rank_signed": rs_v,
            "breakout_signed": breakout_v,
            "price_component": price_comp,
            "volume_bonus": volume_bonus,
            "volatility_bonus": volatility_bonus,
            "funding_tilt_long": f_long,
            "funding_tilt_short": f_short,
            "regime_tilt_long": r_long,
            "regime_tilt_short": r_short,
            "core": core,
        },
    }


def classify_candidate_status(long_score: float, short_score: float, execution_gate: str) -> Dict:
    """Returns {"candidate_status": ..., "direction": ...}. VETO from the
    execution gate always wins regardless of score - execution/data-quality
    gates contribute zero alpha and can only ever suppress, never promote."""
    if execution_gate == gates.EXECUTION_VETO:
        return {"candidate_status": "VETO", "direction": None}

    if long_score >= config.V2_CANDIDATE_THRESHOLD and long_score >= short_score:
        return {"candidate_status": "CANDIDATE", "direction": "LONG"}
    if short_score >= config.V2_CANDIDATE_THRESHOLD and short_score > long_score:
        return {"candidate_status": "CANDIDATE", "direction": "SHORT"}
    return {"candidate_status": "NO_CANDIDATE", "direction": None}
