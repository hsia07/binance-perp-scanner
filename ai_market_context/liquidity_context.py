"""Liquidity / execution context (Part J). Explicitly a distinct block
from any alpha-context block elsewhere in the snapshot - wide spread is an
execution-quality fact, never reinterpreted as directional alpha here or
anywhere downstream of this package.
"""

from typing import Dict, List, Optional

from . import config, provenance as prov


def compute_spread(bid: Optional[float], ask: Optional[float], mark_price: Optional[float]) -> Dict:
    if bid is None or ask is None or ask <= bid:
        return {"bid": bid, "ask": ask, "mid": None, "spread_abs": None, "spread_bps": None}
    mid = (bid + ask) / 2
    spread_abs = ask - bid
    ref = mark_price if mark_price else mid
    spread_bps = (spread_abs / ref * 10000) if ref else None
    return {"bid": bid, "ask": ask, "mid": mid, "spread_abs": spread_abs, "spread_bps": spread_bps}


def compute_depth_bands(bids: List[List], asks: List[List], mid: Optional[float], bands_bps: List[int]) -> Dict:
    if not mid:
        return {f"{b}bps": None for b in bands_bps}

    bid_levels = [(float(p), float(q)) for p, q in bids]
    ask_levels = [(float(p), float(q)) for p, q in asks]

    result = {}
    for band in bands_bps:
        lower_bound = mid * (1 - band / 10000)
        upper_bound = mid * (1 + band / 10000)
        bid_qty = sum(q for p, q in bid_levels if p >= lower_bound)
        ask_qty = sum(q for p, q in ask_levels if p <= upper_bound)
        result[f"{band}bps"] = {"bid_qty": bid_qty, "ask_qty": ask_qty, "total_qty": bid_qty + ask_qty}
    return result


def build_liquidity_block(client, budget, symbol: str, bid: Optional[float], ask: Optional[float], mark_price: Optional[float], fetch_ts: str) -> Dict:
    spread = compute_spread(bid, ask, mark_price)

    depth = {f"{b}bps": None for b in config.DEPTH_BANDS_BPS}
    depth_provenance = prov.make_provenance("/fapi/v1/depth", symbol, fetch_ts, is_derived=False)
    try:
        book = budget.call(client.get_order_book, symbol, 50)
        if book and spread["mid"]:
            depth = compute_depth_bands(book.get("bids", []), book.get("asks", []), spread["mid"], config.DEPTH_BANDS_BPS)
    except Exception:
        pass

    return {
        "execution_context": {
            **spread,
            "depth_within_bps": depth,
        },
        "provenance": {
            "book_ticker": prov.make_provenance("/fapi/v1/ticker/bookTicker", symbol, fetch_ts, is_derived=False),
            "depth": depth_provenance,
        },
    }
