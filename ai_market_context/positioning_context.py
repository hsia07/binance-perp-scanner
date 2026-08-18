"""Open interest / positioning context (Part H). Candidate-level only -
never full-universe polling. Every classification label is accompanied by
its raw price_change/oi_change inputs, never a label alone.
"""

from typing import Dict, List, Optional

from . import config, provenance as prov

QUADRANT_LONG_BUILDUP = "LONG_BUILDUP"        # price up, OI up
QUADRANT_SHORT_COVERING = "SHORT_COVERING"     # price up, OI down
QUADRANT_SHORT_BUILDUP = "SHORT_BUILDUP"       # price down, OI up
QUADRANT_LONG_LIQUIDATION = "LONG_LIQUIDATION"  # price down, OI down


def classify_price_oi_quadrant(price_change_pct: Optional[float], oi_change_pct: Optional[float]) -> Optional[Dict]:
    if price_change_pct is None or oi_change_pct is None:
        return None
    if price_change_pct > 0 and oi_change_pct > 0:
        label = QUADRANT_LONG_BUILDUP
    elif price_change_pct > 0 and oi_change_pct <= 0:
        label = QUADRANT_SHORT_COVERING
    elif price_change_pct <= 0 and oi_change_pct > 0:
        label = QUADRANT_SHORT_BUILDUP
    else:
        label = QUADRANT_LONG_LIQUIDATION
    return {"label": label, "price_change_pct": price_change_pct, "oi_change_pct": oi_change_pct}


def _closest_hist_point(hist: List[Dict], target_ms: int) -> Optional[Dict]:
    if not hist:
        return None
    return min(hist, key=lambda p: abs(int(p["timestamp"]) - target_ms))


def build_positioning_block(client, budget, symbol: str, current_price: Optional[float], price_1h_ago: Optional[float], fetch_ts: str, now_ms: int) -> Dict:
    oi_provenance = prov.make_provenance("/fapi/v1/openInterest", symbol, fetch_ts, is_derived=False)
    current_oi = None
    try:
        oi_data = budget.call(client.get_open_interest, symbol)
        if oi_data and oi_data.get("openInterest") is not None:
            current_oi = float(oi_data["openInterest"])
            oi_provenance["exchange_timestamp"] = oi_data.get("time")
    except Exception:
        pass

    hist_provenance = prov.make_provenance(
        f"/futures/data/openInterestHist?period={config.OI_HIST_PERIOD}", symbol, fetch_ts, is_derived=False
    )
    oi_history = None
    try:
        hist = budget.call(client.get_open_interest_hist, symbol, config.OI_HIST_PERIOD, config.OI_HIST_LIMIT)
        if hist:
            oi_history = [
                {"timestamp": int(p["timestamp"]), "sum_open_interest": float(p["sumOpenInterest"])}
                for p in hist
            ]
    except Exception:
        pass

    oi_change = {}
    for horizon, seconds in (("15m", 900), ("1h", 3600), ("4h", 14400)):
        if not oi_history or current_oi is None:
            oi_change[horizon] = None
            continue
        target_ms = now_ms - seconds * 1000
        point = _closest_hist_point(oi_history, target_ms)
        if point is None or point["sum_open_interest"] == 0:
            oi_change[horizon] = None
            continue
        oi_change[horizon] = round((current_oi - point["sum_open_interest"]) / point["sum_open_interest"] * 100, 4)

    price_change_1h_pct = None
    if current_price is not None and price_1h_ago:
        price_change_1h_pct = (current_price - price_1h_ago) / price_1h_ago * 100

    quadrant_1h = classify_price_oi_quadrant(price_change_1h_pct, oi_change.get("1h"))

    return {
        "current_open_interest": current_oi,
        "oi_history_available": oi_history is not None,
        "oi_change_pct": oi_change,
        "price_oi_quadrant_1h": quadrant_1h,
        "provenance": {"open_interest": oi_provenance, "open_interest_history": hist_provenance},
    }


def build_funding_block(mark_data: Optional[Dict], funding_history: Optional[List[Dict]], fetch_ts: str, symbol: str) -> Dict:
    """Funding is context only - this function never emits a trading
    conclusion, just current rate / next settlement time / recent history."""
    current_rate = None
    next_funding_time = None
    if mark_data:
        raw_rate = mark_data.get("lastFundingRate")
        current_rate = float(raw_rate) if raw_rate is not None else None
        next_funding_time = mark_data.get("nextFundingTime")

    recent = None
    if funding_history:
        recent = [
            {"funding_time": int(f.get("fundingTime")), "funding_rate": float(f.get("fundingRate", 0))}
            for f in funding_history
        ]

    return {
        "current_funding_rate": current_rate,
        "next_funding_time": next_funding_time,
        "recent_funding_history": recent,
        "provenance": prov.make_provenance("/fapi/v1/premiumIndex", symbol, fetch_ts, is_derived=False),
    }
