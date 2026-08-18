"""Setup family interface (Part F). Extensible tagging of *which* feature
dominated a candidate's score - infrastructure for future strategy-specific
families, not a claim that any family here has edge.
"""

TREND_CONTINUATION_LONG = "TREND_CONTINUATION_LONG"
TREND_CONTINUATION_SHORT = "TREND_CONTINUATION_SHORT"
BREAKOUT_LONG = "BREAKOUT_LONG"
BREAKDOWN_SHORT = "BREAKDOWN_SHORT"
RELATIVE_STRENGTH_LONG = "RELATIVE_STRENGTH_LONG"
RELATIVE_WEAKNESS_SHORT = "RELATIVE_WEAKNESS_SHORT"

# Placeholder / research-status only this milestone. classify() below is
# structurally incapable of returning this - no code path assigns it.
# Promotion out of placeholder status requires, per instructions, ALL of:
#   price extension + RVOL + OI divergence + taker/CVD divergence +
#   volume climax + failed-breakout/structure confirmation
# none of which this cheap Stage1 V2 layer computes. Must not be assigned
# merely because RSI is high, 24h change is large, or funding is extreme.
PARABOLIC_EXHAUSTION_SHORT = "PARABOLIC_EXHAUSTION_SHORT"

UNCLASSIFIED = "UNCLASSIFIED"

ALL_FAMILIES = {
    TREND_CONTINUATION_LONG, TREND_CONTINUATION_SHORT,
    BREAKOUT_LONG, BREAKDOWN_SHORT,
    RELATIVE_STRENGTH_LONG, RELATIVE_WEAKNESS_SHORT,
    PARABOLIC_EXHAUSTION_SHORT, UNCLASSIFIED,
}

# Only families classify() can actually assign this milestone.
ASSIGNABLE_FAMILIES = ALL_FAMILIES - {PARABOLIC_EXHAUSTION_SHORT}


def classify(components: dict, direction: str) -> str:
    """direction: "LONG" or "SHORT". Tags by whichever normalized
    sub-feature had the largest magnitude among momentum/rs_rank/breakout -
    a simple, deterministic, explainable dominant-feature rule; not a
    learned classifier."""
    if direction not in ("LONG", "SHORT"):
        return UNCLASSIFIED

    momentum_v = components.get("momentum") or 0.0
    rs_v = components.get("rs_rank_signed") or 0.0
    breakout_v = components.get("breakout_signed") or 0.0

    magnitudes = {
        "breakout": abs(breakout_v),
        "rs": abs(rs_v),
        "momentum": abs(momentum_v),
    }
    dominant = max(magnitudes, key=lambda k: magnitudes[k])

    if dominant == "breakout":
        return BREAKOUT_LONG if direction == "LONG" else BREAKDOWN_SHORT
    if dominant == "rs":
        return RELATIVE_STRENGTH_LONG if direction == "LONG" else RELATIVE_WEAKNESS_SHORT
    return TREND_CONTINUATION_LONG if direction == "LONG" else TREND_CONTINUATION_SHORT
