"""SETUP_AWARE_GEOMETRY_GATE_M1 (Part J2) - setup-family-aware trade
geometry for V2/SHADOW candidates, SHADOW DIAGNOSTIC ONLY.

Root cause this module addresses: geometry_adapter.py's V2/SHADOW path
(unchanged, still production) reuses scanner/trade_geometry.py's
pullback-to-support/resistance entry model unconditionally - LONG always
anchors entry at the 20-period support, SHORT always at resistance. That
model assumes a mean-reversion/pullback setup. It is directionally
correct for TREND_CONTINUATION_* and RELATIVE_STRENGTH/WEAKNESS_* (whose
premise really is "price pulling back within an ongoing move"), but wrong
for BREAKOUT_LONG (price is AT/NEAR the 24h high, breaking UP through
resistance - the natural entry reference is that broken level, not the
opposite side of the range) and symmetrically wrong for BREAKDOWN_SHORT
(price AT/NEAR the 24h low, breaking DOWN through support). A live
diagnostic sample (RESEARCH_PIPELINE_CHECKPOINT_AUG26) confirmed this
empirically: real RR values were healthy (3.5x-8x, well above MIN_RR)
while price_distance_atr - measured from the WRONG, opposite-side anchor
- was 1.9-6.9 ATR, causing REJECT_GEOMETRY on ~86% of a sample dominated
by BREAKDOWN_SHORT and BREAKOUT_LONG candidates.

This module is purely additive and read-only against production state:
it never modifies geometry_adapter.py, trade_geometry.py, or
post_context_gate.py, is never called from the production gate path, and
never writes to strict_candidate_gate_seen_ids.jsonl or any production
artifact. See scripts/setup_aware_geometry_shadow_diagnostic.py for how
it is actually invoked (a standalone, shadow-only comparison tool).

No threshold value in this module was chosen from outcome data. MIN_RR
and MAX_PRICE_DISTANCE_ATR are imported UNCHANGED from scanner/config.py
- only the anchor each family's price_distance_atr is measured FROM
changes; the threshold itself is untouched, per this milestone's own
explicit instruction not to tune thresholds to raise pass rate.
"""
from typing import Dict, Optional

from scanner import config as scanner_config
from scanner_v2 import setup_family
from . import reason_codes as rc

MIN_RR = scanner_config.MIN_RR
MAX_PRICE_DISTANCE_ATR = scanner_config.MAX_PRICE_DISTANCE_ATR

# Families this module has a defined geometry for. PARABOLIC_EXHAUSTION_SHORT
# is excluded deliberately - scanner_v2.setup_family.classify() is
# structurally incapable of ever assigning it (see that module's own
# docstring), so it does not exist as real data; inventing geometry for a
# family with zero real candidates would be pure speculation.
HANDLED_FAMILIES = {
    setup_family.BREAKOUT_LONG, setup_family.BREAKDOWN_SHORT,
    setup_family.TREND_CONTINUATION_LONG, setup_family.TREND_CONTINUATION_SHORT,
    setup_family.RELATIVE_STRENGTH_LONG, setup_family.RELATIVE_WEAKNESS_SHORT,
}

# BREAKOUT/BREAKDOWN: entry anchor = the level being broken through
# (recent_high for a LONG breakout, recent_low for a SHORT breakdown) -
# the setup's own premise is that price is AT/NEAR that level, not
# pulling back to the opposite side of the range. Target uses the
# classic, deterministic "measured move" (prior range height projected
# beyond the breakout level) - a real, well-known technical construct,
# not fabricated, and computed only from fields already fetched
# (recent_high, recent_low, atr - the same three geometry_adapter.py
# already uses, no new data source).
#
# TREND_CONTINUATION / RELATIVE_STRENGTH / RELATIVE_WEAKNESS: entry
# anchor = the SAME side geometry_adapter.py already uses for that
# direction (support for LONG, resistance for SHORT) - these setups'
# premise genuinely is "pulling back within an ongoing move", which the
# pullback-to-level model fits. rs_rank_signed (the feature that drives
# RELATIVE_STRENGTH/WEAKNESS classification) is a cross-sectional
# percentile rank against other symbols this run, not a price level -
# it carries no geometric anchor of its own, so these two families reuse
# the trend-continuation anchor rather than inventing one from a
# non-price signal.
_ANCHOR_SIDE = {
    setup_family.BREAKOUT_LONG: "resistance",       # entry = recent_high (the broken level)
    setup_family.BREAKDOWN_SHORT: "support",         # entry = recent_low (the broken level)
    setup_family.TREND_CONTINUATION_LONG: "support",
    setup_family.TREND_CONTINUATION_SHORT: "resistance",
    setup_family.RELATIVE_STRENGTH_LONG: "support",
    setup_family.RELATIVE_WEAKNESS_SHORT: "resistance",
}
_IS_BREAKOUT_FAMILY = {setup_family.BREAKOUT_LONG, setup_family.BREAKDOWN_SHORT}
_DIRECTION = {
    setup_family.BREAKOUT_LONG: "LONG", setup_family.TREND_CONTINUATION_LONG: "LONG",
    setup_family.RELATIVE_STRENGTH_LONG: "LONG",
    setup_family.BREAKDOWN_SHORT: "SHORT", setup_family.TREND_CONTINUATION_SHORT: "SHORT",
    setup_family.RELATIVE_WEAKNESS_SHORT: "SHORT",
}


def compute_setup_aware_geometry(family: str, indicators_1h: Optional[Dict]) -> Optional[Dict]:
    """indicators_1h: same shape geometry_adapter.build_indicators_1h_from_context
    already produces ({atr, lowest_20, highest_20, current_price}) - reused
    verbatim, no new fetch. Returns None (never fabricates) if the family
    is unhandled or any required field is missing/non-positive/degenerate -
    same fail-closed contract as trade_geometry.compute_trade_geometry."""
    if family not in HANDLED_FAMILIES:
        return None
    if not indicators_1h:
        return None

    atr = indicators_1h.get("atr")
    support = indicators_1h.get("lowest_20")
    resistance = indicators_1h.get("highest_20")
    reference_price = indicators_1h.get("current_price")

    if atr is None or atr <= 0:
        return None
    if support is None or resistance is None or reference_price is None:
        return None
    if resistance <= support:
        return None

    direction = _DIRECTION[family]
    side = _ANCHOR_SIDE[family]
    range_height = resistance - support

    if side == "resistance":
        entry_anchor = resistance
        invalidation_anchor = resistance + atr if direction == "SHORT" else resistance - atr
    else:
        entry_anchor = support
        invalidation_anchor = support - atr if direction == "LONG" else support + atr

    if family in _IS_BREAKOUT_FAMILY:
        # Measured-move target: prior range height projected beyond the
        # broken level, in the trade direction.
        target_anchor = entry_anchor + range_height if direction == "LONG" else entry_anchor - range_height
    else:
        # Trend-continuation / RS-RW: target the opposite side of the
        # already-established range, exactly as geometry_adapter.py's
        # existing (unchanged) model does for these directions.
        target_anchor = resistance if direction == "LONG" else support

    if direction == "LONG":
        if not (invalidation_anchor < entry_anchor < target_anchor):
            return None
    else:
        if not (target_anchor < entry_anchor < invalidation_anchor):
            return None

    risk_distance = abs(entry_anchor - invalidation_anchor)
    reward_distance = abs(target_anchor - entry_anchor)
    if risk_distance <= 0:
        return None

    rr = round(reward_distance / risk_distance, 4)
    price_distance_atr = round(abs(reference_price - entry_anchor) / atr, 4)

    # Chase-risk / extension diagnostic (DIAGNOSTIC_ONLY - never gates
    # anything this milestone; no defensible market-structure-derived
    # threshold for it exists yet, and one must not be invented just to
    # produce a number - see this milestone's own Phase 6 boundary).
    # Distance of current price from the recent range's OWN base (LONG)
    # or ceiling (SHORT) - distinct from price_distance_atr whenever
    # entry_anchor is the opposite side (trend-continuation/RS-RW cases),
    # and identical to it for breakout/breakdown (where the base IS the
    # entry anchor).
    extension_origin = support if direction == "LONG" else resistance
    extension_from_local_structure_atr = round(abs(reference_price - extension_origin) / atr, 4)

    return {
        "family": family,
        "direction": direction,
        "reference_price": reference_price,
        "entry_anchor": entry_anchor,
        "invalidation_anchor": invalidation_anchor,
        "target_anchor": target_anchor,
        "atr": atr,
        "risk_distance": risk_distance,
        "reward_distance": reward_distance,
        "rr": rr,
        "price_distance_atr": price_distance_atr,
        "extension_from_local_structure_atr": extension_from_local_structure_atr,
    }


def evaluate_setup_aware_geometry(family: str, indicators_1h: Optional[Dict]) -> Dict:
    """Shadow-diagnostic verdict only - never called from the production
    gate. Same PASS/REJECT semantics and same UNCHANGED MIN_RR/
    MAX_PRICE_DISTANCE_ATR thresholds as post_context_gate.py's geometry
    check, applied to the family-appropriate anchor computed above."""
    geometry = compute_setup_aware_geometry(family, indicators_1h)
    if geometry is None:
        return {"status": "GEOMETRY_NOT_AVAILABLE", "reason_codes": [rc.GEOMETRY_NOT_AVAILABLE], "geometry": None}
    if geometry["rr"] < MIN_RR or geometry["price_distance_atr"] > MAX_PRICE_DISTANCE_ATR:
        return {"status": "REJECT", "reason_codes": [rc.REJECT_GEOMETRY], "geometry": geometry}
    return {"status": "PASS", "reason_codes": [], "geometry": geometry}
