"""Price/kline context (Part D). Fetches 5m/15m/1h/4h/1d closed-candle
context for one symbol. A candle is NEVER treated as closed confirmation
unless its close_time has actually elapsed - the still-forming current
candle, if returned by Binance, is kept but explicitly marked
`is_closed: false` so the AI cannot mistake it for a confirmed close.
"""

from typing import Dict, List, Optional

from . import config, provenance as prov

# Binance kline array indices
IDX_OPEN_TIME, IDX_OPEN, IDX_HIGH, IDX_LOW, IDX_CLOSE = 0, 1, 2, 3, 4
IDX_VOLUME, IDX_CLOSE_TIME, IDX_QUOTE_VOLUME, IDX_TRADES = 5, 6, 7, 8
IDX_TAKER_BUY_BASE, IDX_TAKER_BUY_QUOTE = 9, 10

TIMEFRAMES_CORE = ("1h", "4h", "1d")       # AI-decision structure core (Part D)
TIMEFRAMES_EXECUTION = ("5m", "15m")        # execution/confirmation context only


def _parse_candle(k: List, now_ms: int) -> Dict:
    close_time = int(k[IDX_CLOSE_TIME])
    return {
        "open_time": int(k[IDX_OPEN_TIME]),
        "close_time": close_time,
        "open": float(k[IDX_OPEN]),
        "high": float(k[IDX_HIGH]),
        "low": float(k[IDX_LOW]),
        "close": float(k[IDX_CLOSE]),
        "volume": float(k[IDX_VOLUME]),
        "quote_volume": float(k[IDX_QUOTE_VOLUME]),
        "num_trades": int(k[IDX_TRADES]),
        "taker_buy_base_volume": float(k[IDX_TAKER_BUY_BASE]),
        "taker_buy_quote_volume": float(k[IDX_TAKER_BUY_QUOTE]),
        "is_closed": close_time < now_ms,
    }


def summarize_previous_closed(closed_candles: List[Dict]) -> Optional[Dict]:
    """Deterministic summary of closed candles EXCLUDING the most recent
    one (which is reported separately as last_closed_candle)."""
    if len(closed_candles) < 2:
        return None
    prior = closed_candles[:-1]
    highs = [c["high"] for c in prior]
    lows = [c["low"] for c in prior]
    return {
        "count": len(prior),
        "period_high": max(highs),
        "period_low": min(lows),
        "period_open": prior[0]["open"],
        "period_close": prior[-1]["close"],
        "total_volume": sum(c["volume"] for c in prior),
        "total_quote_volume": sum(c["quote_volume"] for c in prior),
    }


def build_timeframe_block(client, budget, symbol: str, timeframe: str, fetch_ts: str, now_ms: int) -> Dict:
    """Returns {"data": {...} | None, "provenance": {...}, "family_key": ...}."""
    limit = config.KLINE_LIMITS[timeframe]
    endpoint = f"/fapi/v1/klines?interval={timeframe}"

    try:
        raw = budget.call(client.get_klines, symbol, timeframe, limit=limit)
    except Exception:
        raw = None

    if not raw:
        return {
            "data": None,
            "raw_closed": [],
            "provenance": prov.make_provenance(endpoint, symbol, fetch_ts, is_derived=False),
        }

    candles = [_parse_candle(k, now_ms) for k in raw]
    closed = [c for c in candles if c["is_closed"]]
    forming = candles[-1] if candles and not candles[-1]["is_closed"] else None
    last_closed = closed[-1] if closed else None

    data_age_ms = (now_ms - last_closed["close_time"]) if last_closed else None

    return {
        "data": {
            "timeframe": timeframe,
            "is_ai_decision_core": timeframe in TIMEFRAMES_CORE,
            "last_closed_candle": last_closed,
            "forming_candle": forming,  # explicitly separate field - never confused with last_closed_candle
            "previous_closed_candles_summary": summarize_previous_closed(closed),
            "closed_candle_count": len(closed),
        },
        # Full closed-candle series for THIS fetch, reused by structure/
        # volume/volatility so they never trigger a second klines request
        # for the same timeframe - not itself part of the final snapshot
        # (payload-size policy, Part P), just an internal build-time value.
        "raw_closed": closed,
        "provenance": prov.make_provenance(
            endpoint, symbol, fetch_ts,
            exchange_timestamp=last_closed["close_time"] if last_closed else None,
            data_age_ms=data_age_ms,
            is_derived=False,
        ),
        "data_age_ms": data_age_ms,
    }


def build_all_timeframes(client, budget, symbol: str, fetch_ts: str, now_ms: int) -> Dict[str, Dict]:
    return {
        tf: build_timeframe_block(client, budget, symbol, tf, fetch_ts, now_ms)
        for tf in (*TIMEFRAMES_EXECUTION, *TIMEFRAMES_CORE)
    }
