"""Volume context (Part F). Every number is tagged with timeframe/lookback/
formula - never a bare qualitative label like "high" with no deterministic
source.
"""

from typing import Dict, List, Optional

from scanner.indicators import TechnicalIndicators

from . import config


def build_volume_block(closed_candles: List[Dict], timeframe: str) -> Dict:
    if not closed_candles:
        return {
            "timeframe": timeframe, "lookback": config.RVOL_PERIOD,
            "current_closed_volume": None, "current_closed_quote_volume": None,
            "rolling_avg_volume": None, "rvol": None, "formula": "rvol = current_volume / mean(volume[-lookback:])",
        }

    volumes = [c["volume"] for c in closed_candles]
    quote_volumes = [c["quote_volume"] for c in closed_candles]
    last = closed_candles[-1]

    lookback = min(config.RVOL_PERIOD, len(volumes))
    rolling_avg = sum(volumes[-lookback:]) / lookback if lookback else None
    rvol = TechnicalIndicators.rvol(volumes, config.RVOL_PERIOD)

    return {
        "timeframe": timeframe,
        "lookback": lookback,
        "current_closed_volume": last["volume"],
        "current_closed_quote_volume": last["quote_volume"],
        "rolling_avg_volume": rolling_avg,
        "rvol": rvol,  # None if fewer than RVOL_PERIOD closed candles available - never fabricated
        "formula": "rvol = current_volume / mean(volume[-lookback:]) (scanner.indicators.TechnicalIndicators.rvol)",
    }
