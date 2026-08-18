"""Trade-geometry feasibility (Part J) - reuses scanner/trade_geometry.py
UNMODIFIED. That function expects an indicators_1h-shaped dict
({atr, lowest_20, highest_20, current_price}) which today only Deep Scan
produces natively - and V2/SHADOW candidates are never Deep-Scanned. This
module is a pure field-rename adapter mapping ai_market_context's own
already-fetched 1h structure/volatility blocks into that exact shape, so
compute_trade_geometry can be called for V2 candidates too without any new
fetch and without modifying trade_geometry.py itself.

For V1-origin candidates, geometry is already known-valid (decision_gate.py
only lets a decision_snapshot exist once geometry already passed MIN_RR/
MAX_PRICE_DISTANCE_ATR - decision_snapshot/schema.py:139-143 fail-closed
asserts geometry is not None) - so V1 reads the already-computed trade_plan
straight off the decision_snapshot dict, no recompute.
"""

from typing import Dict, List, Optional, Tuple

from scanner.trade_geometry import compute_trade_geometry
from . import reason_codes as rc


def build_indicators_1h_from_context(context_snapshot: Dict) -> Optional[Dict]:
    """Field-rename adapter: ai_market_context's structure["1h"]/
    volatility["1h"]/price -> trade_geometry's expected shape. Returns None
    (never fabricates) if any required field is missing."""
    structure_1h = (context_snapshot.get("structure") or {}).get("1h") or {}
    volatility_1h = (context_snapshot.get("volatility") or {}).get("1h") or {}
    price = context_snapshot.get("price") or {}

    atr = volatility_1h.get("atr")
    lowest_20 = structure_1h.get("recent_low")
    highest_20 = structure_1h.get("recent_high")
    current_price = price.get("reference_price")

    if atr is None or lowest_20 is None or highest_20 is None or current_price is None:
        return None

    return {
        "atr": atr,
        "lowest_20": lowest_20,
        "highest_20": highest_20,
        "current_price": current_price,
    }


def _geometry_from_v1_snapshot(v1_snapshot: Dict) -> Optional[Dict]:
    trade_plan = (v1_snapshot or {}).get("trade_plan") or {}
    entry = trade_plan.get("proposed_entry")
    stop = trade_plan.get("proposed_stop")
    targets = trade_plan.get("targets") or []
    rr = trade_plan.get("rr")
    if entry is None or stop is None or not targets or rr is None:
        return None
    reference_price = ((v1_snapshot.get("market") or {}).get("reference_price"))
    atr = ((v1_snapshot.get("indicators") or {}).get("1h") or {}).get("atr")
    risk_distance = abs(entry - stop)
    price_distance_atr = (abs(reference_price - entry) / atr) if (reference_price is not None and atr) else None
    return {
        "reference_price": reference_price,
        "ideal_entry": entry,
        "stop_price": stop,
        "target_price": targets[0],
        "atr": atr,
        "risk_distance": risk_distance,
        "reward_distance": abs(targets[0] - entry) if targets[0] is not None else None,
        "rr": rr,
        "price_distance_atr": price_distance_atr,
    }


def resolve_geometry(identity, v1_snapshot: Optional[Dict], context_snapshot: Dict) -> Tuple[Optional[Dict], List[str]]:
    """Returns (geometry_dict_or_None, diagnostic_codes). Never fabricates:
    a missing/infeasible geometry always comes back as (None,
    [GEOMETRY_NOT_AVAILABLE]), never a guessed number."""
    if identity.source_system == "STAGE1_V1":
        geometry = _geometry_from_v1_snapshot(v1_snapshot) if v1_snapshot else None
        if geometry is None:
            return None, [rc.GEOMETRY_NOT_AVAILABLE]
        return geometry, []

    # V2/SHADOW path
    indicators_1h = build_indicators_1h_from_context(context_snapshot)
    if indicators_1h is None:
        return None, [rc.GEOMETRY_NOT_AVAILABLE]
    geometry = compute_trade_geometry(identity.direction, indicators_1h)
    if geometry is None:
        return None, [rc.GEOMETRY_NOT_AVAILABLE]
    return geometry, []
