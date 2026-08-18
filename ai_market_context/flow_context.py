"""Taker flow context (Part I). Derived entirely from klines already
fetched for the price/structure blocks - no extra endpoint. Never named
"CVD" anywhere - no real cumulative volume delta is computed this round,
only a per-window taker buy/sell ratio, which is a different, simpler
statistic.
"""

from typing import Dict, List, Optional

TAKER_FLOW_TIMEFRAMES = ("5m", "15m", "1h")


def build_taker_flow_for_timeframe(closed_candles: List[Dict], timeframe: str) -> Dict:
    if not closed_candles:
        return {
            "timeframe": timeframe, "taker_buy_quote_volume": None, "taker_sell_quote_volume": None,
            "taker_buy_sell_ratio": None,
            "formula": "taker_sell_quote_volume = quote_volume - taker_buy_quote_volume",
        }

    total_buy = sum(c["taker_buy_quote_volume"] for c in closed_candles)
    total_quote = sum(c["quote_volume"] for c in closed_candles)
    total_sell = total_quote - total_buy
    ratio = (total_buy / total_sell) if total_sell > 0 else None

    return {
        "timeframe": timeframe,
        "bars": len(closed_candles),
        "taker_buy_quote_volume": total_buy,
        "taker_sell_quote_volume": total_sell,
        # NOT a CVD - a per-window ratio only, explicitly not cumulative/signed.
        "taker_buy_sell_ratio": ratio,
        "formula": "taker_sell_quote_volume = sum(quote_volume) - sum(taker_buy_quote_volume) over the window; ratio = buy/sell",
    }


def build_flow_block(closed_candles_by_timeframe: Dict[str, List[Dict]]) -> Dict:
    return {
        tf: build_taker_flow_for_timeframe(closed_candles_by_timeframe.get(tf, []), tf)
        for tf in TAKER_FLOW_TIMEFRAMES
    }
