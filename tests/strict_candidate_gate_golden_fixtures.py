"""Deterministic fixture builders for strict_candidate_gate (Part T-style,
mirrors tests/ai_market_context_golden_fixtures.py's proven pattern): a
FakeBinanceClient with fixed canned data + a fixed evaluated_at/snapshot
timestamp always reproduces a byte-identical gate record and the same
gate_hash - any unintentional behavior drift shows up as a hash mismatch.

The 1h candle series used by the two "clean pass" fixtures is hand-
constructed (not random/formulaic) so trade_geometry's rr/price_distance_atr
land inside MIN_RR/MAX_PRICE_DISTANCE_ATR by deliberate, verified
construction, not luck. FakeBinanceClient.get_klines() ignores `interval`
and always returns the same series regardless of which timeframe is
requested (tests/conftest.py:89-92), so one series serves 5m/15m/1h/4h/1d
alike - the same simplification tests/ai_market_context_golden_fixtures.py
already relies on.
"""

import tempfile
from datetime import datetime
from typing import Dict, List, Tuple

from tests.conftest import FakeBinanceClient
from ai_market_context import rate_limit as amc_rate_limit
from strict_candidate_gate import identity_adapter
from strict_candidate_gate.resource_budget import RoutingBudget

FIXED_TS = "2026-08-18T12:00:00Z"
_FIXED_MS = int(datetime.fromisoformat(FIXED_TS[:-1] + "+00:00").timestamp() * 1000)


def _fast_context_budget():
    return amc_rate_limit.RequestBudget(throttle_seconds=0.0, max_fetches=50)


def _fresh_dedupe_path() -> str:
    """A brand-new, never-before-seen temp file path (not created) - each
    golden/test fixture gets its own isolated dedupe log so fixtures never
    see each other's state and nothing pollutes the repo (unlike
    artifacts/*.jsonl, OS temp files aren't tracked by git)."""
    fd, path = tempfile.mkstemp(suffix=".jsonl", prefix="scg_dedupe_")
    import os
    os.close(fd)
    os.remove(path)
    return path


def _to_kline_row(bar: Tuple[float, float, float, float], open_ms: int, close_ms: int) -> List:
    o, h, l, c = bar
    volume = 1000.0
    quote_volume = volume * c
    return [open_ms, str(o), str(h), str(l), str(c), str(volume), close_ms, str(quote_volume), 100, str(volume * 0.6), str(quote_volume * 0.6), "0"]


def _warmup_bars(n: int) -> List[Tuple[float, float, float, float]]:
    bars = []
    for i in range(n):
        o = 101.0 + (0.2 if i % 2 == 0 else -0.2)
        c = 101.0 - (0.2 if i % 2 == 0 else -0.2)
        h = max(o, c) + 0.15
        l = min(o, c) - 0.15
        bars.append((o, h, l, c))
    return bars


def _oscillating_bars(n: int, mid: float, amp: float) -> List[Tuple[float, float, float, float]]:
    bars = []
    for i in range(n):
        o = mid + (amp if i % 2 == 0 else -amp)
        c = mid - (amp if i % 2 == 0 else -amp)
        h = max(o, c) + 0.2
        l = min(o, c) - 0.2
        bars.append((o, h, l, c))
    return bars


def _controlled_geometry_bars(direction: str) -> List[Tuple[float, float, float, float]]:
    """20-bar window verified (see session construction script) to produce
    rr~3.6-3.7 and price_distance_atr~0.24-0.25 for the given direction -
    comfortably inside MIN_RR=1.5 / MAX_PRICE_DISTANCE_ATR=1.0."""
    if direction == "LONG":
        window = [
            (101.0, 101.2, 98.0, 98.5),   # carries recent_low=98.0
            (98.5, 104.0, 98.3, 103.5),   # carries recent_high=104.0
        ]
        window += _oscillating_bars(16, mid=102.0, amp=0.6)
        window += [
            (102.0, 102.8, 101.0, 100.5),
            (100.5, 101.0, 98.2, 98.4),   # closes near recent_low
        ]
        return window
    if direction == "SHORT":
        window = [
            (101.0, 104.0, 100.8, 103.5),  # carries recent_high=104.0
            (103.5, 103.7, 98.0, 98.5),    # carries recent_low=98.0
        ]
        window += _oscillating_bars(16, mid=102.0, amp=0.6)
        window += [
            (102.0, 102.8, 101.0, 102.5),
            (102.5, 103.8, 102.0, 103.6),  # closes near recent_high
        ]
        return window
    raise ValueError(direction)


def _klines_for_bars(bars: List[Tuple[float, float, float, float]], end_ms: int, bar_ms: int = 3_600_000) -> List[List]:
    last_close_ms = end_ms - 30_000
    first_open_ms = last_close_ms - len(bars) * bar_ms
    rows = []
    for i, bar in enumerate(bars):
        open_ms = first_open_ms + i * bar_ms
        close_ms = open_ms + bar_ms - 1
        rows.append(_to_kline_row(bar, open_ms, close_ms))
    return rows


def _client_for_v2(symbol: str, direction: str, spread_bps: float = 20.0, mandatory_ok: bool = True) -> FakeBinanceClient:
    bars = _warmup_bars(10) + _controlled_geometry_bars(direction)
    klines = {symbol: _klines_for_bars(bars, _FIXED_MS), "BTCUSDT": _klines_for_bars(_warmup_bars(30), _FIXED_MS)}
    last_close = bars[-1][3]
    half_spread = last_close * (spread_bps / 10_000.0) / 2
    bid, ask = last_close - half_spread, last_close + half_spread
    ticker = {symbol: {"symbol": symbol, "lastPrice": str(last_close)}}
    mark = {symbol: {"symbol": symbol, "markPrice": str(last_close), "indexPrice": str(last_close), "lastFundingRate": "0.0001", "nextFundingTime": _FIXED_MS + 3_600_000}}
    book = {symbol: {"symbol": symbol, "bidPrice": str(bid), "askPrice": str(ask)}} if mandatory_ok else {}
    orderbook = {symbol: {"bids": [[str(bid), "12"]], "asks": [[str(ask), "9"]]}}
    oi = {symbol: {"openInterest": "45000", "time": _FIXED_MS - 5_000}}
    oi_hist = {symbol: [{"symbol": symbol, "sumOpenInterest": "44000", "timestamp": _FIXED_MS - 900_000}]}
    funding = {symbol: [{"fundingTime": _FIXED_MS - 3_600_000, "fundingRate": "0.0001"}]}
    return FakeBinanceClient(
        ticker_by_symbol=ticker, mark_by_symbol=mark, book_by_symbol=book,
        klines_by_symbol=klines, orderbook_by_symbol=orderbook, oi_by_symbol=oi,
        oi_hist_by_symbol=oi_hist, funding_by_symbol=funding,
    )


def _v2_event(symbol: str, direction: str, event_id: str, candidate_timestamp: str = "2026-08-18T11:58:00Z") -> Dict:
    long_score = 22.5 if direction == "LONG" else 0.5
    short_score = 0.5 if direction == "LONG" else 19.0
    return {
        "event_id": event_id, "scan_id": "golden-scan-1", "candidate_timestamp": candidate_timestamp,
        "symbol": symbol, "v2_direction": direction, "v2_long_score": long_score, "v2_short_score": short_score,
        "candidate_status": "CANDIDATE", "setup_family": "BREAKOUT_LONG" if direction == "LONG" else "BREAKDOWN_SHORT",
        "feature_components": {}, "execution_gate": "EXECUTION_PASS", "spread_bps": 20.0, "funding_rate": 0.0001,
        "btc_regime": 1.0, "old_trigger": False, "old_trigger_reason": [],
    }


def build_golden_v2_long_clean_pass():
    symbol = "SCGLONGUSDT"
    client = _client_for_v2(symbol, "LONG")
    raw = _v2_event(symbol, "LONG", "golden-scg-long-evt")
    kwargs = dict(
        client=client, context_budget=_fast_context_budget(), routing_budget=RoutingBudget(max_builds=25),
        evaluated_at=FIXED_TS, context_snapshot_timestamp=FIXED_TS,
        dedupe_path=_fresh_dedupe_path(),
    )
    return raw, identity_adapter.SOURCE_V2_SHADOW, kwargs


def build_golden_v2_short_clean_pass():
    symbol = "SCGSHORTUSDT"
    client = _client_for_v2(symbol, "SHORT")
    raw = _v2_event(symbol, "SHORT", "golden-scg-short-evt")
    kwargs = dict(
        client=client, context_budget=_fast_context_budget(), routing_budget=RoutingBudget(max_builds=25),
        evaluated_at=FIXED_TS, context_snapshot_timestamp=FIXED_TS,
        dedupe_path=_fresh_dedupe_path(),
    )
    return raw, identity_adapter.SOURCE_V2_SHADOW, kwargs


def build_golden_v2_spread_reject():
    """Deliberately huge spread (500bps, well over SPREAD_VETO_BPS=50) -
    the REJECT_SPREAD hard-veto case."""
    symbol = "SCGREJECTUSDT"
    client = _client_for_v2(symbol, "LONG", spread_bps=500.0)
    raw = _v2_event(symbol, "LONG", "golden-scg-reject-evt")
    kwargs = dict(
        client=client, context_budget=_fast_context_budget(), routing_budget=RoutingBudget(max_builds=25),
        evaluated_at=FIXED_TS, context_snapshot_timestamp=FIXED_TS,
        dedupe_path=_fresh_dedupe_path(),
    )
    return raw, identity_adapter.SOURCE_V2_SHADOW, kwargs


def build_golden_v1_long_clean_pass():
    symbol = "SCGV1LONGUSDT"
    client = _client_for_v2(symbol, "LONG")  # context data only - V1 geometry comes from trade_plan, not context structure
    raw = {
        "schema_version": "decision_snapshot_v1", "snapshot_id": "snap_golden_v1", "scan_run_id": "golden-v1-scan",
        "candidate_id": "golden-scg-v1-long-cand", "symbol": symbol, "market_type": "USDⓈ-M", "contract_type": "PERPETUAL",
        "scanner": {"verdict": "LONG", "direction": "LONG", "setup_type": "TREND", "score": 8.0, "reason_codes": []},
        "market": {"reference_price": 98.4, "mark_price": 98.4, "index_price": 98.4},
        "trade_plan": {"proposed_entry": 98.0, "proposed_stop": 96.36, "targets": [104.0], "rr": 3.65, "invalidation": "price crosses stop_price (96.36)"},
        "indicators": {"5m": None, "15m": None, "1h": {"atr": 1.64}},
        "provenance": {"scan_id": "golden-v1-scan"},
        "generated_at": "2026-08-18T11:59:00Z",
        "snapshot_sha256": "golden_v1_placeholder_hash",
    }
    kwargs = dict(
        client=client, context_budget=_fast_context_budget(), routing_budget=RoutingBudget(max_builds=25),
        evaluated_at=FIXED_TS, context_snapshot_timestamp=FIXED_TS,
        dedupe_path=_fresh_dedupe_path(),
    )
    return raw, identity_adapter.SOURCE_V1, kwargs


GOLDEN_BUILDERS = {
    "v2_long_clean_pass": build_golden_v2_long_clean_pass,
    "v2_short_clean_pass": build_golden_v2_short_clean_pass,
    "v2_spread_reject": build_golden_v2_spread_reject,
    "v1_long_clean_pass": build_golden_v1_long_clean_pass,
}
