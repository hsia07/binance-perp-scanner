"""Volatility context (Part G). Real ATR via scanner.indicators (the same
proven implementation Deep Scan already uses), named `atr`/`atr_pct` -
never conflated with Stage1 V2's cheap cross-sectional range_pct proxy,
which if it ever needs to appear here would get a distinct field name
(it does not appear in this block at all).
"""

from typing import Dict, List, Optional

from scanner.indicators import TechnicalIndicators

from . import config


def build_volatility_block(closed_candles: List[Dict], timeframe: str) -> Dict:
    if len(closed_candles) < 2:
        return {
            "timeframe": timeframe, "lookback": config.ATR_PERIOD,
            "atr": None, "atr_pct": None, "realized_range_pct": None, "volatility_expansion_ratio": None,
            "formula": "Wilder ATR(period) (scanner.indicators.TechnicalIndicators.atr)",
        }

    highs = [c["high"] for c in closed_candles]
    lows = [c["low"] for c in closed_candles]
    closes = [c["close"] for c in closed_candles]
    last_close = closes[-1]

    atr = TechnicalIndicators.atr(highs, lows, closes, config.ATR_PERIOD)
    atr_pct = (atr / last_close * 100) if atr is not None and last_close else None

    # realized range over the same lookback window actually available
    lookback = min(config.ATR_PERIOD, len(closed_candles))
    window = closed_candles[-lookback:]
    realized_range = (max(c["high"] for c in window) - min(c["low"] for c in window))
    realized_range_pct = (realized_range / last_close * 100) if last_close else None

    # expansion: most recent bar's true range vs. the ATR baseline - >1
    # means the latest bar was wider than "typical"
    volatility_expansion_ratio = None
    if atr and atr > 0:
        last_tr = max(
            highs[-1] - lows[-1],
            abs(highs[-1] - closes[-2]),
            abs(lows[-1] - closes[-2]),
        )
        volatility_expansion_ratio = round(last_tr / atr, 4)

    return {
        "timeframe": timeframe,
        "lookback": lookback,
        "atr": atr,
        "atr_pct": atr_pct,
        "realized_range_pct": realized_range_pct,
        "volatility_expansion_ratio": volatility_expansion_ratio,
        "formula": "Wilder ATR(period) (scanner.indicators.TechnicalIndicators.atr); expansion = last_true_range / atr",
    }
