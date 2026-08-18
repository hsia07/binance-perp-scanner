"""Part C - forward outcome engine. Computes forward directional return,
MFE, MAE for one candidate event at one horizon, using real historical
1-minute klines strictly AFTER candidate_timestamp - never live/most-recent
price data snuck in early, never data from before the signal.

Window semantics (explicit, since the task requires this):
  - horizon target_time = candidate_timestamp + horizon_seconds
  - a horizon is ELIGIBLE once wall-clock now >= target_time
  - future_price is the close of the last 1-minute candle whose
    close_time <= target_time (never a candle that closes after
    target_time - that would be using information from beyond the horizon)
  - MFE/MAE scan every 1m candle whose open_time is in
    (candidate_timestamp, target_time] - i.e. strictly after the signal,
    up to and including the horizon boundary
"""

from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

from . import cost_model

HORIZONS_SECONDS = {
    "15m": 15 * 60,
    "1h": 60 * 60,
    "4h": 4 * 60 * 60,
    "12h": 12 * 60 * 60,
    "24h": 24 * 60 * 60,
}

STATUS_PENDING = "PENDING"          # horizon not yet elapsed
STATUS_COMPLETED = "COMPLETED"      # successfully computed
STATUS_MISSING = "MISSING"          # eligible but data unavailable (delisted/API failure)


def _parse_ts(ts: str) -> datetime:
    v = ts[:-1] + "+00:00" if ts.endswith("Z") else ts
    return datetime.fromisoformat(v)


def _to_ms(dt: datetime) -> int:
    return int(dt.timestamp() * 1000)


def horizon_status(candidate_timestamp: str, horizon: str, now: Optional[datetime] = None) -> str:
    now = now or datetime.now(timezone.utc)
    entry_dt = _parse_ts(candidate_timestamp)
    target_dt = entry_dt + timedelta(seconds=HORIZONS_SECONDS[horizon])
    return STATUS_PENDING if now < target_dt else "ELIGIBLE"


def compute_forward_outcome(
    candidate_timestamp: str,
    entry_price: float,
    direction: str,
    horizon: str,
    klines_1m: Optional[List],
    funding_rate_at_entry: Optional[float] = None,
) -> Dict:
    """klines_1m: raw Binance 1m klines already fetched by the caller for
    the window (candidate_timestamp, candidate_timestamp+horizon] - this
    function does no network I/O itself (kept separately testable/pure and
    trivially mockable, see tests/test_stage1_v2_calibration.py).

    Returns a dict with status=COMPLETED and all fields filled, or
    status=MISSING with everything else None (never a fabricated 0).
    """
    entry_dt = _parse_ts(candidate_timestamp)
    target_dt = entry_dt + timedelta(seconds=HORIZONS_SECONDS[horizon])
    target_ms = _to_ms(target_dt)
    entry_ms = _to_ms(entry_dt)

    if not klines_1m or direction not in ("LONG", "SHORT") or entry_price is None or entry_price <= 0:
        return _missing_result(horizon)

    # Only candles strictly after entry, up to and including the horizon boundary.
    in_window = [
        k for k in klines_1m
        if int(k[0]) > entry_ms and int(k[6]) <= target_ms
    ]
    if not in_window:
        return _missing_result(horizon)

    # future_price: close of the LAST candle at or before target_time - never
    # a candle whose close_time is after target_time (no peeking past the horizon).
    last_candle = max(in_window, key=lambda k: int(k[6]))
    future_price = float(last_candle[4])

    if direction == "LONG":
        directional_return = future_price / entry_price - 1
        highs = [float(k[2]) for k in in_window]
        lows = [float(k[3]) for k in in_window]
        mfe = (max(highs) / entry_price - 1) if highs else None
        mae = (min(lows) / entry_price - 1) if lows else None
    else:  # SHORT
        directional_return = entry_price / future_price - 1
        highs = [float(k[2]) for k in in_window]
        lows = [float(k[3]) for k in in_window]
        # For SHORT, favorable = price falling (use lows), adverse = price rising (use highs)
        mfe = (entry_price / min(lows) - 1) if lows else None
        mae = (entry_price / max(highs) - 1) if highs else None

    funding_periods_elapsed = HORIZONS_SECONDS[horizon] / (8 * 3600)  # Binance settles funding every 8h
    funding_cost_fraction = (
        (funding_rate_at_entry * funding_periods_elapsed) if funding_rate_at_entry is not None else None
    )
    if direction == "SHORT" and funding_cost_fraction is not None:
        funding_cost_fraction = -funding_cost_fraction  # shorts receive when funding is positive

    cost = cost_model.compute_cost(entry_price, future_price, funding_cost_fraction)
    net_return = directional_return - cost["all_in_cost_fraction"]
    risk_distance = abs(mae) if mae is not None and mae != 0 else None
    r_multiple = (directional_return / risk_distance) if risk_distance else None

    return {
        "horizon": horizon,
        "status": STATUS_COMPLETED,
        "target_time": target_dt.isoformat(),
        "future_price": future_price,
        "gross_return": directional_return,
        "mfe": mfe,
        "mae": mae,
        "cost": cost,
        "net_return": net_return,
        "r_multiple": r_multiple,
    }


def _missing_result(horizon: str) -> Dict:
    return {
        "horizon": horizon,
        "status": STATUS_MISSING,
        "target_time": None,
        "future_price": None,
        "gross_return": None,
        "mfe": None,
        "mae": None,
        "cost": None,
        "net_return": None,
        "r_multiple": None,
    }
