"""Market regime context (Part K). BTCUSDT reference only this round - no
ML regime model, no broad-market breadth (schema leaves room for it, not
built). Deterministic returns/volatility computed the same way as any
other symbol's structure/volatility blocks, just anchored to BTCUSDT.
"""

from typing import Dict, List, Optional

from scanner.indicators import TechnicalIndicators

BTC_REFERENCE_SYMBOL = "BTCUSDT"


def _return_pct(closed_candles: List[Dict], bars_back: int) -> Optional[float]:
    if len(closed_candles) <= bars_back:
        return None
    current = closed_candles[-1]["close"]
    past = closed_candles[-1 - bars_back]["close"]
    return (current - past) / past * 100 if past else None


def build_regime_block(btc_1h_closed: List[Dict], btc_4h_closed: List[Dict], btc_1d_closed: List[Dict]) -> Dict:
    btc_1h_return = _return_pct(btc_1h_closed, 1)
    btc_4h_return = _return_pct(btc_4h_closed, 1)
    btc_24h_return = _return_pct(btc_1h_closed, 24) if len(btc_1h_closed) > 24 else _return_pct(btc_1d_closed, 1)

    atr_1h = None
    if len(btc_1h_closed) >= 2:
        highs = [c["high"] for c in btc_1h_closed]
        lows = [c["low"] for c in btc_1h_closed]
        closes = [c["close"] for c in btc_1h_closed]
        atr_1h = TechnicalIndicators.atr(highs, lows, closes, 14)

    return {
        "reference_symbol": BTC_REFERENCE_SYMBOL,
        "btc_return_1h_pct": btc_1h_return,
        "btc_return_4h_pct": btc_4h_return,
        "btc_return_24h_pct": btc_24h_return,
        "btc_atr_1h": atr_1h,
        # Reserved for future broad-market breadth (e.g. % of universe
        # above/below a moving average) - not built this round, schema
        # slot only, never fabricated.
        "market_breadth": None,
    }
