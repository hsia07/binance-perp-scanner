"""Execution / data-quality gates (Part B). Pure functions, run before any
scoring. Nothing here can add directional alpha - only PASS / PENALTY /
VETO the candidate on execution-quality or data-integrity grounds.
"""

import math
from typing import Dict, Optional, Tuple

from . import config

EXECUTION_PASS = "PASS"
EXECUTION_PENALTY = "EXECUTION_PENALTY"
EXECUTION_VETO = "EXECUTION_VETO"

REASON_MISSING_TICKER = "MISSING_TICKER"
REASON_MISSING_MARK = "MISSING_MARK"
REASON_MISSING_BOOK = "MISSING_BOOK"
REASON_INVALID_NUMERIC = "INVALID_NUMERIC"
REASON_SPREAD_WIDE = "SPREAD_WIDE"
REASON_SPREAD_EXTREME = "SPREAD_EXTREME"


def _is_finite(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def check_data_quality(raw: Dict) -> Tuple[bool, list]:
    """raw is the merged per-symbol dict (ticker+mark+book fields, or None
    for any that were missing from their bulk response). Returns
    (mandatory_data_ok, reason_codes)."""
    reasons = []
    if raw.get("ticker") is None:
        reasons.append(REASON_MISSING_TICKER)
    if raw.get("mark") is None:
        reasons.append(REASON_MISSING_MARK)
    if raw.get("book") is None:
        reasons.append(REASON_MISSING_BOOK)

    if reasons:
        return False, reasons

    numeric_fields = [
        raw["ticker"].get("lastPrice"), raw["ticker"].get("openPrice"),
        raw["ticker"].get("highPrice"), raw["ticker"].get("lowPrice"),
        raw["ticker"].get("quoteVolume"), raw["ticker"].get("priceChangePercent"),
        raw["mark"].get("markPrice"), raw["mark"].get("lastFundingRate"),
        raw["book"].get("bidPrice"), raw["book"].get("askPrice"),
    ]
    for v in numeric_fields:
        if v is None:
            return False, [REASON_INVALID_NUMERIC]
        try:
            fv = float(v)
        except (TypeError, ValueError):
            return False, [REASON_INVALID_NUMERIC]
        if not _is_finite(fv):
            return False, [REASON_INVALID_NUMERIC]

    return True, []


def check_execution_gate(spread_bps: Optional[float]) -> Tuple[str, list]:
    """Spread-based execution gate. Wide spread can only ever penalize or
    veto - it must never itself create or boost a directional candidate
    (this is the direct fix for V1's stage1.py treating spread>50bps as a
    positive trigger reason)."""
    if spread_bps is None:
        return EXECUTION_VETO, [REASON_INVALID_NUMERIC]
    if spread_bps > config.SPREAD_VETO_BPS:
        return EXECUTION_VETO, [REASON_SPREAD_EXTREME]
    if spread_bps > config.SPREAD_PENALTY_BPS:
        return EXECUTION_PENALTY, [REASON_SPREAD_WIDE]
    return EXECUTION_PASS, []
