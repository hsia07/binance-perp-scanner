"""Shadow orchestrator (Parts G/H). Fetches its own independent bulk
snapshot (3 calls total for the whole universe - no per-symbol fetches),
scores every valid symbol, and produces shadow records + a purely
descriptive V1/V2 comparison. Never imports scanner.stage1/deep_scan/
decision_gate. Any exception here must be caught by the *caller*
(runner.py) so a V2 failure can never fail the production scan.
"""

import logging
from datetime import datetime, timezone
from typing import Dict, List, Optional

from . import config, features, gates, schema, setup_family, scoring

logger = logging.getLogger(__name__)

BTC_REFERENCE_SYMBOL = "BTCUSDT"

# V1's exact stage1.py thresholds, duplicated here ONLY to describe (never
# recompute or influence) what V1 already decided, for comparison-artifact
# observability. This module never calls into scanner.stage1.
_V1_PRICE_CHANGE_THRESHOLD = 5
_V1_VOLUME_THRESHOLD = 1_000_000_000
_V1_FUNDING_THRESHOLD = 0.05
_V1_SPREAD_BPS_THRESHOLD = 50


def fetch_bulk_snapshot(client) -> Dict[str, Dict[str, Dict]]:
    """3 bulk (no-symbol) calls covering the entire exchange. Weight
    measured live during planning: ticker/24hr=40, premiumIndex=10,
    bookTicker=5 - the same three calls scanner.bulk_market already makes
    every hourly run, so this is proven-safe, not a new risk."""
    ticker_list = client.get_ticker_24h() or []
    mark_list = client.get_mark_price() or []
    book_list = client.get_book_ticker() or []

    return {
        "ticker": {t["symbol"]: t for t in ticker_list if "symbol" in t},
        "mark": {m["symbol"]: m for m in mark_list if "symbol" in m},
        "book": {b["symbol"]: b for b in book_list if "symbol" in b},
    }


def _old_trigger_reason(stage1_entry: Optional[Dict]) -> List[str]:
    """Read-only description of which V1 stage1.py condition(s) fired for
    this symbol, using V1's own already-computed stage1 output fields
    (never recomputed from raw ticker data, never influences anything)."""
    if not stage1_entry or stage1_entry.get("stage1_status") not in ("STAGE1_TRIGGER", "STAGE1_PASS_NO_TRIGGER"):
        return []
    reasons = []
    price_change = stage1_entry.get("price_change_24h")
    volume = stage1_entry.get("volume_24h")
    funding = stage1_entry.get("funding_rate")
    spread_bps_v1 = stage1_entry.get("spread_bps")

    if price_change is not None and abs(price_change) > _V1_PRICE_CHANGE_THRESHOLD:
        reasons.append("PRICE_MOVE")
    if volume is not None and volume > _V1_VOLUME_THRESHOLD:
        reasons.append("HIGH_VOLUME")
    if funding is not None and abs(funding) > _V1_FUNDING_THRESHOLD:
        reasons.append("EXTREME_FUNDING")
    if spread_bps_v1 is not None and spread_bps_v1 > _V1_SPREAD_BPS_THRESHOLD:
        reasons.append("WIDE_SPREAD")
    return reasons


def _build_feature_inputs(
    symbol: str,
    bulk: Dict[str, Dict[str, Dict]],
    rs_ranks: Dict[str, float],
    volume_ranks: Dict[str, float],
    btc_change_pct: Optional[float],
) -> Optional[Dict]:
    ticker = bulk["ticker"].get(symbol)
    mark = bulk["mark"].get(symbol)
    book = bulk["book"].get(symbol)
    raw = {"ticker": ticker, "mark": mark, "book": book}

    mandatory_ok, dq_reasons = gates.check_data_quality(raw)
    if not mandatory_ok:
        return {"mandatory_ok": False, "reason_codes": dq_reasons}

    price_change_percent = float(ticker["priceChangePercent"])
    high_price = float(ticker["highPrice"])
    low_price = float(ticker["lowPrice"])
    open_price = float(ticker["openPrice"])
    last_price = float(ticker["lastPrice"])
    quote_volume = float(ticker["quoteVolume"])
    mark_price = float(mark["markPrice"])
    funding_rate = float(mark["lastFundingRate"])
    bid_price = float(book["bidPrice"])
    ask_price = float(book["askPrice"])

    spread = features.spread_bps(bid_price, ask_price, mark_price)
    breakout_prox = features.breakout_proximity(last_price, high_price, low_price)
    range_pct_value = features.range_pct(high_price, low_price, open_price)

    return {
        "mandatory_ok": True,
        "reason_codes": [],
        "spread_bps": spread,
        "feature_values": {
            "price_change_percent": price_change_percent,
            "rs_percentile": rs_ranks.get(symbol),
            "breakout_prox": breakout_prox,
            "volume_percentile": volume_ranks.get(symbol),
            "range_pct_value": range_pct_value,
            "funding_rate": funding_rate,
            "btc_price_change_percent": btc_change_pct,
        },
        "data_quality": {
            "spread_bps": spread,
            "quote_volume": quote_volume,
            # Reference price at signal time, for the outcome-calibration
            # engine (scanner_v2/calibration/) to compute forward returns
            # from. Not part of the score/candidate formula - purely an
            # additional already-computed raw value being persisted,
            # exactly like quote_volume/spread_bps already were.
            "mark_price": mark_price,
            "last_price": last_price,
            "funding_rate": funding_rate,
            "turnover_proxy": features.turnover_proxy(quote_volume),
            "open_interest": features.NOT_INCLUDED_AT_STAGE1,
        },
    }


def run_shadow(valid_symbols: List[str], stage1_results: Dict[str, Dict], client) -> Dict:
    """Full V2 shadow pass over the canonical valid-perpetual universe
    (reused from scanner.universe, never rederived). Returns
    {"shadow_records": [...], "comparison": {...}}. Raises on total
    failure (e.g. all 3 bulk calls empty) - caller must catch."""
    run_timestamp = datetime.now(timezone.utc).isoformat()
    bulk = fetch_bulk_snapshot(client)

    if not bulk["ticker"] or not bulk["mark"] or not bulk["book"]:
        raise RuntimeError("V2 shadow: one or more bulk endpoints returned no data")

    price_change_map = {
        s: float(bulk["ticker"][s]["priceChangePercent"])
        for s in valid_symbols if s in bulk["ticker"] and bulk["ticker"][s].get("priceChangePercent") is not None
    }
    volume_map = {
        s: float(bulk["ticker"][s]["quoteVolume"])
        for s in valid_symbols if s in bulk["ticker"] and bulk["ticker"][s].get("quoteVolume") is not None
    }
    rs_ranks = features.cross_sectional_rank(price_change_map)
    volume_ranks = features.cross_sectional_rank(volume_map)

    btc_ticker = bulk["ticker"].get(BTC_REFERENCE_SYMBOL)
    btc_change_pct = float(btc_ticker["priceChangePercent"]) if btc_ticker and btc_ticker.get("priceChangePercent") is not None else None

    shadow_records = []

    for symbol in valid_symbols:
        stage1_entry = stage1_results.get(symbol)
        old_trigger = bool(stage1_entry and stage1_entry.get("stage1_status") == "STAGE1_TRIGGER")
        old_reason = _old_trigger_reason(stage1_entry)

        built = _build_feature_inputs(symbol, bulk, rs_ranks, volume_ranks, btc_change_pct)

        if not built["mandatory_ok"]:
            record = schema.build_shadow_record(
                symbol=symbol, candidate_timestamp=run_timestamp,
                old_trigger=old_trigger, old_trigger_reason=old_reason,
                scores={"long_score": 0.0, "short_score": 0.0, "components": {}},
                candidate_status="VETO", direction=None,
                setup_family=setup_family.UNCLASSIFIED,
                execution_gate=gates.EXECUTION_VETO,
                data_quality={"mandatory_ok": False},
                reason_codes=built["reason_codes"],
            )
            shadow_records.append(record)
            continue

        execution_gate, exec_reasons = gates.check_execution_gate(built["spread_bps"])
        scores = scoring.compute_scores(built["feature_values"], execution_gate)
        status = scoring.classify_candidate_status(scores["long_score"], scores["short_score"], execution_gate)

        family = (
            setup_family.classify(scores["components"], status["direction"])
            if status["direction"]
            else setup_family.UNCLASSIFIED
        )

        record = schema.build_shadow_record(
            symbol=symbol, candidate_timestamp=run_timestamp,
            old_trigger=old_trigger, old_trigger_reason=old_reason,
            scores=scores, candidate_status=status["candidate_status"],
            direction=status["direction"], setup_family=family,
            execution_gate=execution_gate,
            data_quality=built["data_quality"],
            reason_codes=exec_reasons,
        )
        shadow_records.append(record)

    comparison = build_comparison(shadow_records, universe_count=len(valid_symbols))
    return {"shadow_records": shadow_records, "comparison": comparison, "btc_regime": btc_change_pct}


def _percentile(sorted_values: List[float], pct: float) -> Optional[float]:
    if not sorted_values:
        return None
    idx = min(len(sorted_values) - 1, max(0, round(pct / 100 * (len(sorted_values) - 1))))
    return sorted_values[idx]


def build_comparison(shadow_records: List[Dict], universe_count: int) -> Dict:
    """Purely descriptive observed differences between V1 and V2 candidate
    sets. Contains no comparative-quality language anywhere ("better",
    "worse", "improved") - only counts."""
    old_candidates = {r["symbol"] for r in shadow_records if r["old_trigger"]}
    v2_candidates = {r["symbol"] for r in shadow_records if r["candidate_status"] == "CANDIDATE"}

    overlap = old_candidates & v2_candidates
    old_only = old_candidates - v2_candidates
    v2_only = v2_candidates - old_candidates

    v2_long = [r for r in shadow_records if r["candidate_status"] == "CANDIDATE" and r["v2_direction"] == "LONG"]
    v2_short = [r for r in shadow_records if r["candidate_status"] == "CANDIDATE" and r["v2_direction"] == "SHORT"]

    all_scores = sorted(
        max(r["v2_long_score"], r["v2_short_score"]) for r in shadow_records
    )
    execution_veto_count = sum(1 for r in shadow_records if r["execution_gate"] == gates.EXECUTION_VETO)
    missing_data_count = sum(1 for r in shadow_records if r["data_quality"].get("mandatory_ok") is False)

    return {
        "universe_count": universe_count,
        "old_candidate_count": len(old_candidates),
        "v2_candidate_count": len(v2_candidates),
        "overlap_count": len(overlap),
        "old_only_count": len(old_only),
        "v2_only_count": len(v2_only),
        "v2_long_count": len(v2_long),
        "v2_short_count": len(v2_short),
        "score_percentiles": {
            "p50": _percentile(all_scores, 50),
            "p75": _percentile(all_scores, 75),
            "p90": _percentile(all_scores, 90),
            "p99": _percentile(all_scores, 99),
            "max": all_scores[-1] if all_scores else None,
        },
        "execution_veto_count": execution_veto_count,
        "missing_data_count": missing_data_count,
    }
