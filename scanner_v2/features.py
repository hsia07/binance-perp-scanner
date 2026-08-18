"""Cheap cross-sectional feature layer (Part C). Every feature is a pure
function of the current run's bulk snapshot - no per-symbol Deep-Scan-style
fetches, no history beyond what a single set of bulk calls returns.

Each feature is normalized to a comparable ~[-10, 10] scale (for the PRICE
family) or a bounded [0, 1]-ish fraction (for confirmation multipliers)
BEFORE scoring.py applies caps - caps on wildly different native scales
would be meaningless.
"""

import math
from typing import Dict, List, Optional, Tuple

from . import config

NOT_INCLUDED_AT_STAGE1 = "NOT_INCLUDED_AT_STAGE1"  # OI: no bulk endpoint exists


def _clip(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


def _safe_float(x) -> Optional[float]:
    if x is None:
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


# ---------------------------------------------------------------------
# PRICE family
# ---------------------------------------------------------------------
def momentum(price_change_percent: Optional[float]) -> Optional[float]:
    """24h % move, already directional. Clipped to the family's comparable
    scale so a single outlier can't dominate the sum before FAMILY_CAP_PRICE
    even applies."""
    v = _safe_float(price_change_percent)
    if v is None:
        return None
    return _clip(v, -config.CAP_MOMENTUM, config.CAP_MOMENTUM)


def cross_sectional_rank(values: Dict[str, float]) -> Dict[str, float]:
    """Deterministic percentile rank in [0, 1] for every symbol in `values`,
    ties broken by symbol name ascending so the ranking is fully
    reproducible regardless of dict iteration order."""
    if not values:
        return {}
    ordered = sorted(values.items(), key=lambda kv: (kv[1], kv[0]))
    n = len(ordered)
    ranks = {}
    for i, (symbol, _) in enumerate(ordered):
        ranks[symbol] = i / (n - 1) if n > 1 else 0.5
    return ranks


def rs_rank_signed(percentile_rank: Optional[float]) -> Optional[float]:
    """percentile_rank in [0,1] (0=weakest in the universe this run,
    1=strongest) -> signed [-CAP_RS_RANK, +CAP_RS_RANK]."""
    if percentile_rank is None:
        return None
    return _clip((percentile_rank - 0.5) * 2 * config.CAP_RS_RANK, -config.CAP_RS_RANK, config.CAP_RS_RANK)


def breakout_proximity(last_price: Optional[float], high_price: Optional[float], low_price: Optional[float]) -> Optional[float]:
    """(-1..+1): +1 = sitting at the 24h high (breakout setup), -1 = sitting
    at the 24h low (breakdown setup). None if high==low (no range) or any
    input missing."""
    lp, hp, lo = _safe_float(last_price), _safe_float(high_price), _safe_float(low_price)
    if lp is None or hp is None or lo is None:
        return None
    rng = hp - lo
    if rng <= 0:
        return None
    proximity = (2 * (lp - lo) / rng) - 1  # maps lo->-1, hp->+1
    return _clip(proximity, -1.0, 1.0)


def breakout_proximity_signed(proximity: Optional[float]) -> Optional[float]:
    if proximity is None:
        return None
    return proximity * config.CAP_BREAKOUT


# ---------------------------------------------------------------------
# VOLUME family (confirmation multiplier only - see scoring.py)
# ---------------------------------------------------------------------
def volume_rank_bonus(percentile_rank: Optional[float]) -> Optional[float]:
    """[0, CAP_VOLUME_MULT]: only above-median relative volume adds
    confirmation; below-median contributes 0, never a penalty (V2 does not
    claim low volume is bearish/bullish evidence)."""
    if percentile_rank is None:
        return None
    return _clip(max(0.0, percentile_rank - 0.5) * 2 * config.CAP_VOLUME_MULT, 0.0, config.CAP_VOLUME_MULT)


# ---------------------------------------------------------------------
# VOLATILITY family (confirmation multiplier only)
# ---------------------------------------------------------------------
def range_pct(high_price, low_price, open_price) -> Optional[float]:
    """Cheap 24h-range proxy - NOT a true ATR (real ATR stays
    Deep-Scan-only). (high-low)/open."""
    hp, lo, op = _safe_float(high_price), _safe_float(low_price), _safe_float(open_price)
    if hp is None or lo is None or op is None or op <= 0:
        return None
    return (hp - lo) / op


def volatility_bonus(range_pct_value: Optional[float]) -> Optional[float]:
    if range_pct_value is None:
        return None
    frac = _clip(range_pct_value / config.VOLATILITY_SATURATION_RANGE_PCT, 0.0, 1.0)
    return frac * config.CAP_VOLATILITY_MULT


# ---------------------------------------------------------------------
# POSITIONING (funding context only - never independently directional)
# ---------------------------------------------------------------------
def funding_tilt_raw(funding_rate: Optional[float]) -> Optional[float]:
    """Contrarian tilt: positive funding (crowded long) tilts toward
    SHORT context; negative funding (crowded short) tilts toward LONG
    context. Scale grounded in the real measured market-wide max funding
    (see config.FUNDING_TILT_SCALE docstring)."""
    fr = _safe_float(funding_rate)
    if fr is None:
        return None
    return -fr * config.FUNDING_TILT_SCALE


def funding_tilt_long(tilt_raw: Optional[float]) -> Optional[float]:
    if tilt_raw is None:
        return None
    return _clip(tilt_raw, 0.0, config.CAP_FUNDING_TILT)


def funding_tilt_short(tilt_raw: Optional[float]) -> Optional[float]:
    if tilt_raw is None:
        return None
    return _clip(-tilt_raw, 0.0, config.CAP_FUNDING_TILT)


# ---------------------------------------------------------------------
# REGIME (market-wide, same value applied to every symbol this run)
# ---------------------------------------------------------------------
def regime_tilt_raw(btc_price_change_percent: Optional[float]) -> Optional[float]:
    v = _safe_float(btc_price_change_percent)
    if v is None:
        return None
    frac = _clip(v / config.REGIME_SATURATION_PCT, -1.0, 1.0)
    return frac * config.CAP_REGIME_TILT


def regime_tilt_long(tilt_raw: Optional[float]) -> Optional[float]:
    if tilt_raw is None:
        return None
    return _clip(tilt_raw, 0.0, config.CAP_REGIME_TILT)


def regime_tilt_short(tilt_raw: Optional[float]) -> Optional[float]:
    if tilt_raw is None:
        return None
    return _clip(-tilt_raw, 0.0, config.CAP_REGIME_TILT)


# ---------------------------------------------------------------------
# EXECUTION
# ---------------------------------------------------------------------
def spread_bps(bid_price, ask_price, mark_price) -> Optional[float]:
    bid, ask, mark = _safe_float(bid_price), _safe_float(ask_price), _safe_float(mark_price)
    if bid is None or ask is None or mark is None or mark <= 0 or ask <= bid:
        return None
    return (ask - bid) / mark * 10000


def turnover_proxy(quote_volume) -> Optional[float]:
    """Documented approximation: no independent turnover metric is
    available cheaply, so this reuses quoteVolume directly. Not a distinct
    signal from `momentum`'s underlying data source - kept separate in the
    schema for future replacement, not treated as new independent alpha."""
    return _safe_float(quote_volume)
