"""build_ai_market_context (Part R) - the ONLY entry point this package
exposes for producing a snapshot. Answers exactly one question: "what is
the objective market data for this candidate at this timestamp?"

Structurally cannot produce a trading conclusion: no field here is ever a
BUY/SELL action, a confidence score, a position size, or a stop-loss price
(the closest thing, structure.atr_normalized_extension, is a descriptive
distance measure, not an instruction). Never imports an LLM SDK or a BingX
client - enforced by a static AST-import test, same pattern already used
for decision_snapshot/scanner_v2.
"""

from datetime import datetime
from typing import Dict, Optional

from . import (
    config, flow_context, identity, klines_context, liquidity_context,
    payload, positioning_context, provenance as prov, quality,
    rate_limit, regime_context, schema, structure, volatility_context,
    volume_context,
)

BTC_SYMBOL = regime_context.BTC_REFERENCE_SYMBOL


def _iso_to_ms(iso_ts: str) -> int:
    ts = iso_ts[:-1] + "+00:00" if iso_ts.endswith("Z") else iso_ts
    return int(datetime.fromisoformat(ts).timestamp() * 1000)


def build_ai_market_context(
    candidate: identity.CandidateIdentity,
    origin_trace: Dict,
    client,
    budget: Optional[rate_limit.RequestBudget] = None,
    parent_snapshot_id: Optional[str] = None,
    snapshot_timestamp: Optional[str] = None,
    generated_at: Optional[str] = None,
) -> Dict:
    """snapshot_timestamp/generated_at default to real wall-clock time for
    live use, but are injectable so tests/golden fixtures (which use a
    FakeBinanceClient with fixed canned data) get fully reproducible
    hashes - same pattern decision_snapshot.schema.build_frozen_snapshot
    already uses for its `generated_at` parameter. snapshot_timestamp
    participates in the content hash (it is meaningful market-fact
    content: exactly which wall-clock moment this frozen data reflects -
    Part C's "must be able to see the 30s gap" requirement); generated_at
    does not (pure finalization bookkeeping, like decision_snapshot's)."""
    budget = budget or rate_limit.RequestBudget()
    snapshot_timestamp = snapshot_timestamp or identity.now_iso()
    # Derived from snapshot_timestamp itself (not a separate time.time()
    # call) so is_closed/data_age_ms - which feed the hashed data_quality
    # block - are fully determined by snapshot_timestamp alone. Two calls
    # with the same injected snapshot_timestamp and the same canned client
    # data always produce the same now_ms, hence the same hash.
    now_ms = _iso_to_ms(snapshot_timestamp)
    symbol = candidate.symbol

    # --- klines (5m/15m/1h/4h/1d) for the candidate symbol - ONE fetch per
    # timeframe; both the display block and the raw closed-candle series
    # used by structure/volume/volatility come from that same fetch. ---
    raw_closed_by_tf: Dict[str, list] = {}
    tf_blocks = {}
    for tf in (*klines_context.TIMEFRAMES_EXECUTION, *klines_context.TIMEFRAMES_CORE):
        block = klines_context.build_timeframe_block(client, budget, symbol, tf, snapshot_timestamp, now_ms)
        tf_blocks[tf] = block
        raw_closed_by_tf[tf] = block["raw_closed"]

    # --- price/book/mark ---
    fetch_ts = snapshot_timestamp
    bid = ask = mark_price = index_price = None
    try:
        book = budget.call(client.get_book_ticker, symbol)
        if book:
            bid = float(book.get("bidPrice")) if book.get("bidPrice") is not None else None
            ask = float(book.get("askPrice")) if book.get("askPrice") is not None else None
    except Exception:
        pass

    mark_data = None
    try:
        mark_data = budget.call(client.get_mark_price, symbol)
        if mark_data:
            mark_price = float(mark_data.get("markPrice")) if mark_data.get("markPrice") is not None else None
            index_price = float(mark_data.get("indexPrice")) if mark_data.get("indexPrice") is not None else None
    except Exception:
        pass

    last_1h_closed = raw_closed_by_tf.get("1h", [])
    reference_price = mark_price or (last_1h_closed[-1]["close"] if last_1h_closed else None) or ((bid + ask) / 2 if bid and ask else None)

    price_block = {
        "reference_price": reference_price,
        "mark_price": mark_price,
        "index_price": index_price,
        "timeframes": {tf: tf_blocks[tf]["data"] for tf in tf_blocks},
    }

    # --- structure / volume / volatility (core timeframes + execution timeframes) ---
    structure_block, volume_block, volatility_block = {}, {}, {}
    for tf in (*klines_context.TIMEFRAMES_EXECUTION, *klines_context.TIMEFRAMES_CORE):
        closed = raw_closed_by_tf.get(tf, [])
        atr_for_structure = None
        if len(closed) >= 2:
            highs = [c["high"] for c in closed]
            lows = [c["low"] for c in closed]
            closes = [c["close"] for c in closed]
            from scanner.indicators import TechnicalIndicators
            atr_for_structure = TechnicalIndicators.atr(highs, lows, closes, config.ATR_PERIOD)
        structure_block[tf] = structure.build_structure_block(closed, reference_price, atr_for_structure)
        volume_block[tf] = volume_context.build_volume_block(closed, tf)
        volatility_block[tf] = volatility_context.build_volatility_block(closed, tf)

    # --- positioning (OI + funding) ---
    price_1h_ago = raw_closed_by_tf["1h"][-2]["close"] if len(raw_closed_by_tf.get("1h", [])) >= 2 else None
    positioning_block = positioning_context.build_positioning_block(
        client, budget, symbol, reference_price, price_1h_ago, fetch_ts, now_ms
    )
    funding_history = None
    try:
        funding_history = budget.call(client.get_funding_rate, symbol, 8)
    except Exception:
        pass
    positioning_block["funding"] = positioning_context.build_funding_block(mark_data, funding_history, fetch_ts, symbol)

    # --- taker flow (derived from klines already fetched, no extra call) ---
    flow_block = flow_context.build_flow_block(raw_closed_by_tf)

    # --- liquidity / execution context ---
    liquidity_block = liquidity_context.build_liquidity_block(client, budget, symbol, bid, ask, mark_price, fetch_ts)

    # --- market regime (BTC reference; reuse candidate's own klines if candidate IS BTCUSDT) ---
    if symbol == BTC_SYMBOL:
        btc_1h, btc_4h, btc_1d = raw_closed_by_tf.get("1h", []), raw_closed_by_tf.get("4h", []), raw_closed_by_tf.get("1d", [])
    else:
        btc_1h = _raw_closed_candles(client, budget, BTC_SYMBOL, "1h", now_ms)
        btc_4h = _raw_closed_candles(client, budget, BTC_SYMBOL, "4h", now_ms)
        btc_1d = _raw_closed_candles(client, budget, BTC_SYMBOL, "1d", now_ms)
    regime_block = regime_context.build_regime_block(btc_1h, btc_4h, btc_1d)

    # --- data quality rollup ---
    family_statuses = {
        "price": quality.classify_freshness("price", 0 if reference_price is not None else None),
        "book": quality.classify_freshness("book", 0 if (bid is not None and ask is not None) else None),
        "oi": quality.classify_freshness("oi", 0 if positioning_block.get("current_open_interest") is not None else None),
        "funding": quality.classify_freshness("funding", 0 if positioning_block["funding"].get("current_funding_rate") is not None else None),
    }
    for tf in (*klines_context.TIMEFRAMES_EXECUTION, *klines_context.TIMEFRAMES_CORE):
        age = tf_blocks[tf].get("data_age_ms")
        family_statuses[f"kline_{tf}"] = quality.classify_kline_freshness(tf, age)
    data_quality_block = quality.build_data_quality_block(family_statuses)

    snapshot_id = schema.make_snapshot_id(candidate.candidate_event_id, symbol, snapshot_timestamp, parent_snapshot_id)

    snapshot = {
        "schema_version": schema.SCHEMA_VERSION,
        "snapshot_id": snapshot_id,
        "snapshot_timestamp": snapshot_timestamp,   # when THIS context began building
        "generated_at": generated_at or identity.now_iso(),  # when it finished

        "candidate": candidate.as_dict(),
        "instrument": {
            "symbol": symbol,
            "contract_type": candidate.contract_type,
            "quote_asset": candidate.quote_asset,
        },
        "price": price_block,
        "structure": structure_block,
        "volume": volume_block,
        "volatility": volatility_block,
        "positioning": positioning_block,
        "flow": flow_block,
        "liquidity": liquidity_block,
        "market_regime": regime_block,
        "stage1": origin_trace,
        "deep_scan": origin_trace,  # same trace object - upstream systems don't separate the two distinctly per-candidate; kept as two keys to match the required schema shape
        "data_quality": data_quality_block,

        "provenance": {
            "candidate_source": candidate.source_system,
            "fetch_count": budget.fetches_used,
        },
        "parent_snapshot_id": parent_snapshot_id,
    }

    snapshot["snapshot_hash"] = schema.compute_snapshot_hash(snapshot)
    return schema.deep_freeze(snapshot)


def _raw_closed_candles(client, budget, symbol: str, timeframe: str, now_ms: int) -> list:
    """Internal: a fresh fetch of the closed-candle series for a timeframe
    that was NOT already fetched for the candidate itself (currently only
    used for BTC regime context when the candidate isn't BTCUSDT). Never
    itself stored verbatim in the final snapshot."""
    limit = config.KLINE_LIMITS[timeframe]
    try:
        raw = budget.call(client.get_klines, symbol, timeframe, limit=limit)
    except Exception:
        return []
    if not raw:
        return []
    candles = [klines_context._parse_candle(k, now_ms) for k in raw]
    return [c for c in candles if c["is_closed"]]


def refresh(previous_snapshot: Dict, candidate: identity.CandidateIdentity, origin_trace: Dict, client, budget: Optional[rate_limit.RequestBudget] = None) -> Dict:
    """Builds a NEW snapshot with parent_snapshot_id set to the previous
    one's snapshot_id. Never mutates or overwrites previous_snapshot."""
    return build_ai_market_context(candidate, origin_trace, client, budget=budget, parent_snapshot_id=previous_snapshot["snapshot_id"])
