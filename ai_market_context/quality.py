"""Deterministic data-quality classification (Part N). Each data family
gets its OWN freshness thresholds - a single arbitrary threshold across
unrelated data types (price ticks vs. funding settlements, which only
update every 8h) would misclassify one or the other.
"""

from typing import Dict, Optional

FRESH = "FRESH"
DEGRADED = "DEGRADED"
STALE = "STALE"
MISSING = "MISSING"
INVALID = "INVALID"

# (degraded_after_ms, stale_after_ms) per family. Chosen from each family's
# own natural update cadence, not one arbitrary number for everything:
#  - price/book: should reflect near-real-time market state
#  - oi: Binance's own OI-history granularity is >=5m, updates slower
#  - funding: settles once per 8h, so "fresh" has a much longer natural window
# ("kline" is intentionally absent here - see classify_kline_freshness:
# a closed candle's natural age depends entirely on its own timeframe
# duration, e.g. a 1d candle being 20h old is completely normal, not
# stale, so it cannot share one flat threshold with a 5m candle.)
FRESHNESS_THRESHOLDS_MS = {
    "price": (5_000, 30_000),
    "book": (5_000, 30_000),
    "oi": (900_000, 3_600_000),
    "funding": (3_600_000, 8 * 3_600_000 + 300_000),
}

TIMEFRAME_DURATION_MS = {
    "5m": 5 * 60_000,
    "15m": 15 * 60_000,
    "1h": 60 * 60_000,
    "4h": 4 * 60 * 60_000,
    "1d": 24 * 60 * 60_000,
}

# Mandatory families for AI_ELIGIBLE - the 1h/4h/1d structural core (Part
# D). 5m/15m are execution/confirmation context only, never mandatory.
MANDATORY_FAMILIES = {"price", "book", "kline_1h", "kline_4h", "kline_1d"}


def classify_freshness(family_base: str, data_age_ms: Optional[float]) -> str:
    """family_base must be one of FRESHNESS_THRESHOLDS_MS's keys."""
    if data_age_ms is None:
        return MISSING
    if data_age_ms < 0:
        return INVALID
    degraded_after, stale_after = FRESHNESS_THRESHOLDS_MS[family_base]
    if data_age_ms <= degraded_after:
        return FRESH
    if data_age_ms <= stale_after:
        return DEGRADED
    return STALE


def classify_kline_freshness(timeframe: str, data_age_ms: Optional[float]) -> str:
    """A closed candle's age is naturally bounded by its own timeframe
    duration (a 1h candle's last close is always 0-60min old in normal
    operation; a 1d candle's is 0-24h old) - thresholds scale with the
    timeframe instead of one flat number, so a 1d candle being many hours
    "old" is correctly FRESH, not misclassified as stale."""
    if data_age_ms is None:
        return MISSING
    if data_age_ms < 0:
        return INVALID
    duration = TIMEFRAME_DURATION_MS[timeframe]
    # One full period past the boundary is still entirely normal (the
    # feed just hasn't produced the next close yet); genuine staleness
    # starts multiple periods beyond that.
    if data_age_ms <= duration * 1.5:
        return FRESH
    if data_age_ms <= duration * 3:
        return DEGRADED
    return STALE


def build_data_quality_block(family_statuses: Dict[str, str]) -> Dict:
    """family_statuses: e.g. {"price": "FRESH", "book": "FRESH",
    "kline_5m": "FRESH", "kline_1h": "FRESH", ..., "oi": "MISSING", ...}.
    Returns the overall data_quality block including AI_ELIGIBLE, computed
    deterministically from the mandatory-family statuses only.
    """
    mandatory_bad = [
        fam for fam in MANDATORY_FAMILIES
        if family_statuses.get(fam, MISSING) in (STALE, MISSING, INVALID)
    ]
    ai_eligible = len(mandatory_bad) == 0

    return {
        "family_status": dict(family_statuses),
        "mandatory_families": sorted(MANDATORY_FAMILIES),
        "mandatory_family_failures": sorted(mandatory_bad),
        "ai_eligible": ai_eligible,
    }
