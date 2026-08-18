"""Structure features (Part E). Deterministic code only - no LLM guesses
from raw candles. True fractal/pivot swing-high/low detection is
explicitly NOT_IMPLEMENTED this round (no reliable algorithm exists yet in
this codebase) rather than faked with a naive proxy relabeled as "swing".
"""

from typing import Dict, List, Optional

from . import config

NOT_IMPLEMENTED = "NOT_IMPLEMENTED"


def _closed_closes_highs_lows(candles: List[Dict]):
    closes = [c["close"] for c in candles]
    highs = [c["high"] for c in candles]
    lows = [c["low"] for c in candles]
    return closes, highs, lows


def build_structure_block(closed_candles: List[Dict], current_price: Optional[float], atr: Optional[float]) -> Dict:
    """closed_candles: chronological list of CLOSED candles for one
    timeframe (caller passes only closed candles - a forming candle must
    never leak into recent-high/low or breakout math)."""
    if not closed_candles or current_price is None:
        return {
            "recent_high": None, "recent_low": None,
            "distance_to_recent_high_pct": None, "distance_to_recent_low_pct": None,
            "breakout_status": None,
            "atr_normalized_extension": None,
            "swing_high": NOT_IMPLEMENTED, "swing_low": NOT_IMPLEMENTED,
            "lookback_bars": config.RECENT_HIGH_LOW_LOOKBACK,
        }

    window = closed_candles[-config.RECENT_HIGH_LOW_LOOKBACK:]
    _, highs, lows = _closed_closes_highs_lows(window)
    recent_high = max(highs)
    recent_low = min(lows)

    distance_to_high_pct = ((current_price - recent_high) / recent_high * 100) if recent_high else None
    distance_to_low_pct = ((current_price - recent_low) / recent_low * 100) if recent_low else None

    if current_price >= recent_high:
        breakout_status = "BREAKOUT_ABOVE_RECENT_HIGH"
    elif current_price <= recent_low:
        breakout_status = "BREAKDOWN_BELOW_RECENT_LOW"
    else:
        breakout_status = "WITHIN_RANGE"

    atr_normalized_extension = None
    if atr and atr > 0:
        # Distance from the nearer structural boundary, in ATR units -
        # a deterministic "how extended is price" measure.
        nearer_boundary = recent_high if abs(current_price - recent_high) < abs(current_price - recent_low) else recent_low
        atr_normalized_extension = round((current_price - nearer_boundary) / atr, 4)

    return {
        "recent_high": recent_high,
        "recent_low": recent_low,
        "distance_to_recent_high_pct": distance_to_high_pct,
        "distance_to_recent_low_pct": distance_to_low_pct,
        "breakout_status": breakout_status,
        "atr_normalized_extension": atr_normalized_extension,
        # True fractal/pivot swing-point detection is a genuinely different,
        # more complex algorithm than rolling recent-high/low above - not
        # implemented yet. Explicitly flagged rather than silently reusing
        # recent_high/low under a "swing" label.
        "swing_high": NOT_IMPLEMENTED,
        "swing_low": NOT_IMPLEMENTED,
        "lookback_bars": len(window),
    }
