import logging
from typing import Dict, Optional

logger = logging.getLogger(__name__)


def compute_trade_geometry(direction: str, indicators_1h: Dict) -> Optional[Dict]:
    """Derive deterministic entry/stop/target geometry from 1h structure + ATR.

    Uses only fields already produced by DeepScanner._calculate_indicators:
    lowest_20 (support), highest_20 (resistance), atr, current_price.

    LONG:  stop = support - ATR  <  ideal_entry = support  <  target = resistance
    SHORT: target = support  <  ideal_entry = resistance  <  stop = resistance + ATR

    Returns None when structure/ATR is missing or the resulting geometry is
    not directionally valid (invalid ordering, non-positive ATR, non-positive
    risk). A None result means no defensible entry/stop/target could be
    determined, so the caller must not emit a formal LONG/SHORT.
    """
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

    if direction == "LONG":
        ideal_entry = support
        stop_price = support - atr
        target_price = resistance
        if not (stop_price < ideal_entry < target_price):
            return None
    elif direction == "SHORT":
        ideal_entry = resistance
        stop_price = resistance + atr
        target_price = support
        if not (target_price < ideal_entry < stop_price):
            return None
    else:
        return None

    risk_distance = abs(ideal_entry - stop_price)
    reward_distance = abs(target_price - ideal_entry)

    if risk_distance <= 0:
        return None

    rr = reward_distance / risk_distance
    price_distance_atr = abs(reference_price - ideal_entry) / atr

    return {
        "reference_price": reference_price,
        "ideal_entry": ideal_entry,
        "stop_price": stop_price,
        "target_price": target_price,
        "atr": atr,
        "risk_distance": risk_distance,
        "reward_distance": reward_distance,
        "rr": round(rr, 4),
        "price_distance_atr": round(price_distance_atr, 4),
    }
