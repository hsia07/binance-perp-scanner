#!/usr/bin/env python3
"""GEOMETRY_INPUT_AVAILABILITY_DIAGNOSTIC_M1 - read-only, diagnostic-only.

Traces exactly why build_indicators_1h_from_context() returns None for a
real candidate, classifying into a machine-readable failure_reason
instead of a single opaque GEOMETRY_NOT_AVAILABLE. Never writes to any
production artifact, never modifies the gate, never tunes a threshold.

Traced pipeline (Phase 1):
  candidate (stage1_v2_candidate_events.jsonl)
  -> ai_market_context.builder.build_ai_market_context
       -> klines_context.build_timeframe_block (1h) -> raw_closed_by_tf["1h"]
       -> structure.build_structure_block(closed, reference_price, atr) -> recent_high/recent_low
       -> volatility_context.build_volatility_block(closed, "1h") -> atr
            -> scanner.indicators.TechnicalIndicators.atr (requires len(highs) >= ATR_PERIOD=14)
  -> geometry_adapter.build_indicators_1h_from_context(snapshot)
       requires ALL of: volatility.1h.atr, structure.1h.recent_high,
       structure.1h.recent_low, price.reference_price to be non-None
  -> geometry_adapter.resolve_geometry / setup_aware_geometry.compute_setup_aware_geometry
"""
import json
import sys
import time
from pathlib import Path
from collections import Counter, defaultdict

sys.path.insert(0, str(Path(__file__).parent.parent))

from scanner import config
from scanner.binance_client import BinanceClient
from ai_market_context import builder as amc_builder
from ai_market_context import identity as amc_identity
from strict_candidate_gate import identity_adapter, geometry_adapter
from strict_candidate_gate import pre_context_gate as pre_gate_mod

KNOWN_TEST_IDS = {
    "ec28651ecd22898fe7d3e49e", "a318a56fb1020da4907228f3",
    "7c78059c406465c1e71c8985", "345adb194983763b226a2b58",
    "adf4a0e6819726372fc65973",
}
REQUEST_PACING_SECONDS = 0.3

# ------------------------------------------------------------------
# Phase 2: failure reason registry - each reason is determined from an
# actual, real field in the built snapshot, never guessed.
# ------------------------------------------------------------------
MISSING_1H_CANDLES = "MISSING_1H_CANDLES"                # raw_closed for 1h is empty (fetch failed or returned nothing)
INSUFFICIENT_1H_LOOKBACK = "INSUFFICIENT_1H_LOOKBACK"    # >=1 but <ATR_PERIOD closed candles - not enough for Wilder ATR
MISSING_ATR = "MISSING_ATR"                              # volatility.1h.atr is None despite >=ATR_PERIOD candles (unexpected)
INVALID_ATR = "INVALID_ATR"                               # atr present but <= 0
MISSING_SUPPORT = "MISSING_SUPPORT"                       # structure.1h.recent_low is None
MISSING_RESISTANCE = "MISSING_RESISTANCE"                 # structure.1h.recent_high is None
MISSING_RECENT_HIGH = MISSING_RESISTANCE                  # same field, alias for the milestone's own naming
MISSING_RECENT_LOW = MISSING_SUPPORT
INVALID_PRICE = "INVALID_PRICE"                            # price.reference_price is None
INVERTED_RANGE = "INVERTED_RANGE"                          # recent_high <= recent_low (not in original registry list, but a real, distinct, code-verifiable case)
UNSUPPORTED_SETUP_FAMILY = "UNSUPPORTED_SETUP_FAMILY"
BUDGET_EXHAUSTED = "BUDGET_EXHAUSTED"                      # RequestBudget raised mid-build
FETCH_EXCEPTION = "FETCH_EXCEPTION"                        # any other exception during context build
OTHER = "OTHER"
AVAILABLE = "AVAILABLE"


def classify_failure(snapshot, indicators_1h, closed_candle_count) -> str:
    """closed_candle_count comes from klines_context.build_timeframe_block's
    own "closed_candle_count" field (len(closed) at fetch time) - the
    reliable source. volatility_context.build_volatility_block's own
    "lookback" field is NOT reliable for this distinction: its early-return
    branch (len(closed_candles) < 2) hardcodes lookback=ATR_PERIOD as a
    default value, which would misleadingly look like "enough candles" if
    used here."""
    if indicators_1h is not None:
        return AVAILABLE
    structure_1h = (snapshot.get("structure") or {}).get("1h") or {}
    volatility_1h = (snapshot.get("volatility") or {}).get("1h") or {}
    price = snapshot.get("price") or {}

    reference_price = price.get("reference_price")
    atr = volatility_1h.get("atr")
    recent_high = structure_1h.get("recent_high")
    recent_low = structure_1h.get("recent_low")

    if reference_price is None:
        return INVALID_PRICE
    if atr is None:
        if closed_candle_count is None or closed_candle_count == 0:
            return MISSING_1H_CANDLES
        if closed_candle_count < ATR_PERIOD:
            return INSUFFICIENT_1H_LOOKBACK
        return MISSING_ATR  # >=ATR_PERIOD candles but atr still None - unexpected, worth a closer look
    if atr <= 0:
        return INVALID_ATR
    if recent_low is None:
        return MISSING_SUPPORT
    if recent_high is None:
        return MISSING_RESISTANCE
    if recent_high <= recent_low:
        return INVERTED_RANGE
    return OTHER


import ai_market_context.config as amc_config
ATR_PERIOD = amc_config.ATR_PERIOD


def main():
    artifacts = Path(config.ARTIFACTS_DIR)
    seen_path = artifacts / "strict_candidate_gate_seen_ids.jsonl"
    events_path = artifacts / "stage1_v2_candidate_events.jsonl"
    out_path = artifacts / "geometry_input_availability_diagnostic.jsonl"

    real_ids = []
    with open(seen_path, encoding="utf-8") as f:
        for line in f:
            d = json.loads(line)
            cid = d.get("candidate_event_id")
            if cid and cid not in KNOWN_TEST_IDS:
                real_ids.append((cid, d.get("evaluated_at")))
    real_id_set = {cid for cid, _ in real_ids}

    by_id = {}
    with open(events_path, encoding="utf-8") as f:
        for line in f:
            d = json.loads(line)
            eid = d.get("event_id")
            if eid in real_id_set:
                by_id[eid] = d

    not_found = [(cid, ts) for cid, ts in real_ids if cid not in by_id]
    matched = [(cid, ts) for cid, ts in real_ids if cid in by_id]
    print(f"real_gate_evaluated: {len(real_ids)}  matched: {len(matched)}  NOT_REPLAYABLE_LINEAGE: {len(not_found)}")

    throwaway_dedupe = "/tmp/geometry_input_diag_dedupe_scratch.jsonl"
    if Path(throwaway_dedupe).exists():
        Path(throwaway_dedupe).unlink()

    client = BinanceClient()
    reason_counts = Counter()
    reason_by_family = defaultdict(Counter)
    reason_by_direction = defaultdict(Counter)
    rows_written = 0
    errors = 0

    with open(out_path, "w", encoding="utf-8") as out_f:
        for i, (cid, evaluated_at) in enumerate(matched):
            raw = by_id[cid]
            family = raw.get("setup_family")
            direction = raw.get("v2_direction")
            row = {
                "candidate_event_id": cid, "symbol": raw.get("symbol"), "direction": direction,
                "setup_family": family, "replay_classification": "PARTIAL_REPLAY",
            }
            try:
                pre_result = pre_gate_mod.run_pre_context_gate(
                    raw, identity_adapter.SOURCE_V2_SHADOW,
                    evaluated_at or raw.get("candidate_timestamp"),
                    dedupe_path=throwaway_dedupe,
                )
                if pre_result.status != pre_gate_mod.STATUS_PASS:
                    row["failure_reason"] = "SKIPPED_PRE_CONTEXT_NOT_PASS"
                    out_f.write(json.dumps(row, default=str) + "\n")
                    continue
                origin_trace = amc_identity.extract_v2_trace(raw)
                snapshot = amc_builder.build_ai_market_context(
                    pre_result.identity, origin_trace, client,
                    snapshot_timestamp=evaluated_at or raw.get("candidate_timestamp"),
                )
                indicators_1h = geometry_adapter.build_indicators_1h_from_context(snapshot)

                structure_1h = (snapshot.get("structure") or {}).get("1h") or {}
                volatility_1h = (snapshot.get("volatility") or {}).get("1h") or {}
                price = snapshot.get("price") or {}
                tf_1h_data = ((price.get("timeframes") or {}).get("1h")) or {}
                closed_candle_count = tf_1h_data.get("closed_candle_count")

                reason = classify_failure(snapshot, indicators_1h, closed_candle_count)

                row.update({
                    "geometry_available": reason == AVAILABLE,
                    "failure_reason": reason,
                    "closed_candle_count_1h": tf_1h_data.get("closed_candle_count"),
                    "atr_1h": volatility_1h.get("atr"),
                    "atr_lookback_1h": volatility_1h.get("lookback"),
                    "recent_high_1h": structure_1h.get("recent_high"),
                    "recent_low_1h": structure_1h.get("recent_low"),
                    "reference_price": price.get("reference_price"),
                })
                reason_counts[reason] += 1
                reason_by_family[family][reason] += 1
                reason_by_direction[direction][reason] += 1
                out_f.write(json.dumps(row, default=str) + "\n")
                rows_written += 1
            except Exception as e:
                row["failure_reason"] = "FETCH_EXCEPTION"
                row["error"] = repr(e)
                out_f.write(json.dumps(row, default=str) + "\n")
                errors += 1
                reason_counts["FETCH_EXCEPTION"] += 1

            if i % 20 == 0:
                print(f"  progress: {i+1}/{len(matched)}  written={rows_written}  errors={errors}", flush=True)
            time.sleep(REQUEST_PACING_SECONDS)

    if Path(throwaway_dedupe).exists():
        Path(throwaway_dedupe).unlink()

    print("\n=== failure_reason distribution (overall) ===")
    total = sum(reason_counts.values())
    for reason, n in reason_counts.most_common():
        print(f"  {reason}: {n} ({n/total*100:.1f}%)")

    print("\n=== by setup_family ===")
    for fam, counts in reason_by_family.items():
        print(f"  {fam}: {dict(counts)}")

    print("\n=== by direction ===")
    for d, counts in reason_by_direction.items():
        print(f"  {d}: {dict(counts)}")

    print(f"\nWrote {rows_written} rows to {out_path} (errors: {errors})")
    print(f"NOT_REPLAYABLE_LINEAGE (not in candidate_events.jsonl): {len(not_found)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
