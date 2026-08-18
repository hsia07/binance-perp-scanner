"""POST_CONTEXT_GATE (Part F/G/I/J/K) - uses only the already-built
ai_market_context snapshot. Zero additional Binance calls.
"""

from dataclasses import dataclass
from typing import Dict, List, Optional

from . import config, geometry_adapter, reason_codes as rc

STATUS_PASS = "PASS"
STATUS_REJECT = "REJECT"


@dataclass
class PostContextResult:
    status: str
    reason_codes: List[str]
    diagnostics: Dict


def _reject(codes, diagnostics) -> PostContextResult:
    return PostContextResult(status=STATUS_REJECT, reason_codes=list(codes), diagnostics=diagnostics)


def run_post_context_gate(identity, context_snapshot: Dict, v1_snapshot: Optional[Dict] = None) -> PostContextResult:
    diagnostics: Dict = {}

    # 1. Data quality - ai_market_context's own verdict is authoritative,
    # never overridden by this gate.
    data_quality = context_snapshot.get("data_quality") or {}
    diagnostics["data_quality_family_status"] = dict(data_quality.get("family_status") or {})
    if not data_quality.get("ai_eligible", False):
        return _reject([rc.REJECT_DATA_QUALITY], diagnostics)

    # 2. Liquidity: bid/ask presence and crossed/inverted book first -
    # ai_market_context's own compute_spread() returns spread_bps=None
    # whenever the book is crossed (bid>=ask), so checking spread validity
    # before crossed-book would misclassify a crossed book as generic
    # REJECT_LIQUIDITY instead of the more specific REJECT_CROSSED_BOOK.
    execution_context = (context_snapshot.get("liquidity") or {}).get("execution_context") or {}
    bid = execution_context.get("bid")
    ask = execution_context.get("ask")
    spread_bps = execution_context.get("spread_bps")
    diagnostics["spread_bps"] = spread_bps
    diagnostics["bid"] = bid
    diagnostics["ask"] = ask
    if bid is None or ask is None:
        return _reject([rc.REJECT_LIQUIDITY], diagnostics)
    if bid >= ask:
        return _reject([rc.REJECT_CROSSED_BOOK], diagnostics)

    # 3. Spread - reuse the LIVE spread_bps ai_market_context just fetched
    # (fresher than any candidate-time execution_gate field), against the
    # same SPREAD_VETO_BPS already used in production
    # (scanner_v2/config.py:16), not a newly invented number.
    if spread_bps is None:
        return _reject([rc.REJECT_LIQUIDITY], diagnostics)
    if spread_bps > config.SPREAD_VETO_BPS:
        return _reject([rc.REJECT_SPREAD], diagnostics)

    # Mandatory-ATR pathology - unambiguous structural pathology only.
    # "High ATR" alone is never a rejection reason here (normal breakout
    # behavior, not execution pathology).
    atr_1h = ((context_snapshot.get("volatility") or {}).get("1h") or {}).get("atr")
    diagnostics["atr_1h"] = atr_1h
    if atr_1h is None or atr_1h <= 0:
        return _reject([rc.REJECT_VOLATILITY_PATHOLOGY], diagnostics)

    # 4. Market activity / dead-market - NOT_IMPLEMENTED (config.py's own
    # citation: no defensible non-alpha threshold exists in this repo).
    diagnostics["market_activity_check"] = "NOT_IMPLEMENTED"
    diagnostics["market_activity_min_quote_volume"] = config.MARKET_ACTIVITY_MIN_QUOTE_VOLUME
    non_fatal_diagnostics: List[str] = [rc.MARKET_ACTIVITY_CHECK_NOT_IMPLEMENTED]

    # 5. Trade geometry feasibility - reuses scanner/trade_geometry.py
    # unmodified via geometry_adapter; a missing geometry is a non-fatal
    # diagnostic (V2/SHADOW candidates were never designed to carry
    # Deep-Scan-grade geometry - hard-vetoing the whole SHADOW population
    # on that structural gap would be wrong for a hygiene gate).
    geometry, geometry_diagnostics = geometry_adapter.resolve_geometry(identity, v1_snapshot, context_snapshot)
    diagnostics["geometry"] = geometry
    non_fatal_diagnostics.extend(geometry_diagnostics)
    if geometry is not None:
        if geometry["rr"] < config.MIN_RR or geometry["price_distance_atr"] > config.MAX_PRICE_DISTANCE_ATR:
            return _reject([rc.REJECT_GEOMETRY], diagnostics)

    # 6. Structural contradiction - only an exact-symbol-exact-direction
    # explicit upstream veto, never an indicator opinion. Audited: neither
    # origin's current schema carries an independent opposite-direction
    # veto signal distinct from the very direction the identity was built
    # from (V2's stage1 trace direction is literally event["v2_direction"]
    # itself - ai_market_context/identity.py::extract_v2_trace; V1's
    # decision_snapshot sets scanner.verdict and scanner.direction to the
    # same value - decision_snapshot/schema.py:185-186). Checking either
    # against identity.direction would be a tautology that always passes,
    # not a real contradiction test - so, honestly, this check is left
    # NOT_IMPLEMENTED rather than ship dead logic that looks meaningful but
    # can never fire. REJECT_UPSTREAM_VETO_DIRECTION stays in the registry
    # for a future milestone if/when an independent signal exists.
    diagnostics["structural_contradiction_check"] = "NOT_IMPLEMENTED"
    non_fatal_diagnostics.append(rc.STRUCTURAL_CONTRADICTION_CHECK_NOT_IMPLEMENTED)

    diagnostics["non_fatal_diagnostics"] = non_fatal_diagnostics
    return PostContextResult(status=STATUS_PASS, reason_codes=[rc.PASS_POST_CONTEXT] + non_fatal_diagnostics, diagnostics=diagnostics)
