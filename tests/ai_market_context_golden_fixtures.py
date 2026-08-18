"""Deterministic fixture builders shared by the golden-fixture generation
script and the test suite (Part T). Each fixture uses a FakeBinanceClient
with fixed canned data and a fixed snapshot_timestamp, so rebuilding it
always produces a byte-identical snapshot and the same SHA256 hash - any
unintentional schema/behavior drift shows up as a hash mismatch.
"""

from datetime import datetime, timedelta, timezone
from typing import Dict, List, Tuple

from tests.conftest import FakeBinanceClient
from ai_market_context import builder, identity, rate_limit

FIXED_SNAPSHOT_TS = "2026-08-18T12:00:00Z"
_FIXED_SNAPSHOT_MS = int(datetime.fromisoformat(FIXED_SNAPSHOT_TS[:-1] + "+00:00").timestamp() * 1000)


def _realistic_klines(count: int, start_price: float, step: float, end_ms: int, bar_ms: int = 60_000) -> List[List]:
    """Candles with REAL close_time values ending just before end_ms (not
    FakeBinanceClient's default near-epoch-0 timestamps) - needed so
    freshness classification (Part N) evaluates these as FRESH relative to
    the fixed snapshot_timestamp, exercising the real "good data" path for
    the LONG/SHORT golden fixtures."""
    klines = []
    price = start_price
    last_close_ms = end_ms - 30_000  # last candle closes 30s before the snapshot moment
    first_open_ms = last_close_ms - count * bar_ms
    for i in range(count):
        open_p = price
        close_p = price + step
        high_p = max(open_p, close_p) + 0.2
        low_p = min(open_p, close_p) - 0.2
        volume = 1000 + i
        quote_volume = volume * close_p
        open_ms = first_open_ms + i * bar_ms
        close_ms = open_ms + bar_ms - 1
        klines.append([
            open_ms, str(open_p), str(high_p), str(low_p), str(close_p),
            str(volume), close_ms, str(quote_volume), 100,
            str(volume * 0.6), str(quote_volume * 0.6), "0",
        ])
        price = close_p
    return klines


def _client_for(symbol: str, mandatory_ok: bool = True) -> FakeBinanceClient:
    klines = {
        symbol: _realistic_klines(60, start_price=100.0, step=0.3, end_ms=_FIXED_SNAPSHOT_MS),
        "BTCUSDT": _realistic_klines(60, start_price=60000.0, step=15, end_ms=_FIXED_SNAPSHOT_MS),
    }
    ticker = {symbol: {"symbol": symbol, "lastPrice": "118"}}
    mark = {symbol: {"symbol": symbol, "markPrice": "118.2", "indexPrice": "118.1", "lastFundingRate": "0.00015", "nextFundingTime": _FIXED_SNAPSHOT_MS + 3_600_000}}
    book = {symbol: {"symbol": symbol, "bidPrice": "117.9", "askPrice": "118.1"}} if mandatory_ok else {}
    orderbook = {symbol: {"bids": [["117.9", "12"], ["117.8", "6"]], "asks": [["118.1", "9"], ["118.2", "5"]]}}
    oi = {symbol: {"openInterest": "45000", "time": _FIXED_SNAPSHOT_MS - 5_000}}
    oi_hist = {symbol: [{"symbol": symbol, "sumOpenInterest": "44000", "timestamp": _FIXED_SNAPSHOT_MS - 900_000}]}
    funding = {symbol: [{"fundingTime": _FIXED_SNAPSHOT_MS - 3_600_000, "fundingRate": "0.0001"}]}
    return FakeBinanceClient(
        ticker_by_symbol=ticker, mark_by_symbol=mark, book_by_symbol=book,
        klines_by_symbol=klines, orderbook_by_symbol=orderbook, oi_by_symbol=oi,
        oi_hist_by_symbol=oi_hist, funding_by_symbol=funding,
    )


def build_golden_long() -> Tuple[Dict, FakeBinanceClient]:
    symbol = "GOLDLONGUSDT"
    client = _client_for(symbol, mandatory_ok=True)
    cand = identity.make_deterministic_fixture_identity(symbol, "LONG", "2026-08-18T11:58:00Z", "golden-long-evt")
    trace = {"version": "scanner_v2", "long_score": 22.5, "short_score": 0.5, "direction": "LONG", "setup_family": "BREAKOUT_LONG"}
    snap = builder.build_ai_market_context(cand, trace, client, snapshot_timestamp=FIXED_SNAPSHOT_TS, budget=rate_limit.RequestBudget(throttle_seconds=0.0, max_fetches=50))
    return snap, client


def build_golden_short() -> Tuple[Dict, FakeBinanceClient]:
    symbol = "GOLDSHORTUSDT"
    client = _client_for(symbol, mandatory_ok=True)
    cand = identity.make_deterministic_fixture_identity(symbol, "SHORT", "2026-08-18T11:58:00Z", "golden-short-evt")
    trace = {"version": "scanner_v2", "long_score": 0.5, "short_score": 19.0, "direction": "SHORT", "setup_family": "BREAKDOWN_SHORT"}
    snap = builder.build_ai_market_context(cand, trace, client, snapshot_timestamp=FIXED_SNAPSHOT_TS, budget=rate_limit.RequestBudget(throttle_seconds=0.0, max_fetches=50))
    return snap, client


def build_golden_data_quality_reject() -> Tuple[Dict, FakeBinanceClient]:
    """Deliberately missing the book ticker (a mandatory family) so
    ai_eligible ends up False - the DATA_QUALITY_REJECT fixture."""
    symbol = "GOLDREJECTUSDT"
    client = _client_for(symbol, mandatory_ok=False)
    cand = identity.make_deterministic_fixture_identity(symbol, "LONG", "2026-08-18T11:58:00Z", "golden-reject-evt")
    trace = {"version": "scanner_v2", "long_score": 15.0, "short_score": 2.0, "direction": "LONG"}
    snap = builder.build_ai_market_context(cand, trace, client, snapshot_timestamp=FIXED_SNAPSHOT_TS, budget=rate_limit.RequestBudget(throttle_seconds=0.0, max_fetches=50))
    return snap, client


GOLDEN_BUILDERS = {
    "long": build_golden_long,
    "short": build_golden_short,
    "reject": build_golden_data_quality_reject,
}
