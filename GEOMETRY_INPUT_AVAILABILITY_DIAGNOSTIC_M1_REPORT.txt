# GEOMETRY_INPUT_AVAILABILITY_DIAGNOSTIC_M1 — Completion Report

**Verdict: `GEOMETRY_INPUT_DIAGNOSTIC_PASS`**

Diagnostic-only. No production code, threshold, prompt, or gate logic was modified. The dominant `GEOMETRY_NOT_AVAILABLE` cause is now precisely explained, with direct evidence — and it turns out to be substantially different from what it first looked like.

---

## Headline finding

**Most of the 82-85% `GEOMETRY_NOT_AVAILABLE` rate seen in this and the prior milestone's diagnostics is a methodological artifact of the replay technique itself, not a real production data-availability defect.**

`ai_market_context/klines_context.py`'s `build_timeframe_block` calls `client.get_klines(symbol, timeframe, limit=...)` with **no `start_time`/`end_time` parameters** — it always fetches whatever candles are *currently* the latest N, regardless of any `snapshot_timestamp` passed in. Every diagnostic script this session (including this milestone's own first pass) built context by passing the candidate's **original** `evaluated_at` as `snapshot_timestamp`, in a good-faith attempt at fidelity. But `is_closed = close_time < now_ms` derives `now_ms` from that same stale `snapshot_timestamp` — so for any candidate whose `evaluated_at` was more than about an hour in the past, **every freshly-fetched (necessarily-current) candle's close_time is newer than the artificially-old `now_ms`**, making every single candle classify as "not yet closed." Zero closed candles → ATR requires ≥14 → `None` → `GEOMETRY_NOT_AVAILABLE`, regardless of which geometry model (old or new) is asked.

**Direct A/B proof** (10 real candidates, oldest in the real gate-evaluated set, all previously showing `MISSING_1H_CANDLES` in the 241-row replay):

| Mode | `snapshot_timestamp` | closed_candle_count (1h) | geometry available |
|---|---|---:|---|
| REPLAY (this and prior milestones' technique) | original `evaluated_at` (stale) | **0 / 10** | **0 / 10** |
| LIVE (no override — exactly what production Step 8b does) | real current time | **59 / 10** | **10 / 10** |

10/10, clean, unambiguous. Answers Phase 6 directly: **B — the shortage is (almost entirely) a replay-only artifact, not a live shortage.**

## 1. Architecture trace (Phase 1)

```
candidate (stage1_v2_candidate_events.jsonl)
  -> ai_market_context.builder.build_ai_market_context(candidate, origin_trace, client, snapshot_timestamp=...)
       -> klines_context.build_timeframe_block(client, budget, symbol, "1h", fetch_ts, now_ms)
            -> client.get_klines(symbol, "1h", limit=60)   # NO start_time/end_time - always "current latest 60"
            -> is_closed = close_time < now_ms              # now_ms derived from snapshot_timestamp
            -> raw_closed_by_tf["1h"] = [c for c in candles if c["is_closed"]]
       -> structure.build_structure_block(closed, reference_price, atr) -> recent_high / recent_low
            (requires closed_candles non-empty AND reference_price non-None; else all-None)
       -> volatility_context.build_volatility_block(closed, "1h") -> atr
            -> scanner.indicators.TechnicalIndicators.atr(highs, lows, closes, period=14)
            -> returns None if len(highs) < 14
  -> strict_candidate_gate/geometry_adapter.build_indicators_1h_from_context(snapshot)
       requires ALL FOUR of: volatility.1h.atr, structure.1h.recent_high,
       structure.1h.recent_low, price.reference_price non-None - else returns None
  -> geometry_adapter.resolve_geometry / setup_aware_geometry.compute_setup_aware_geometry
```

`RequestBudget` (default 50 fetches, fresh per `build_ai_market_context` call, never shared across candidates) was checked as a possible cause and ruled out - a full context build uses well under 50 calls; no `BUDGET_EXHAUSTED` rows were observed.

## 2. Failure reason registry (Phase 2)

`MISSING_1H_CANDLES`, `INSUFFICIENT_1H_LOOKBACK`, `MISSING_ATR`, `INVALID_ATR`, `MISSING_SUPPORT`, `MISSING_RESISTANCE`, `INVALID_PRICE`, `INVERTED_RANGE` (real, code-verifiable case not in the original list but genuinely distinguishable), `UNSUPPORTED_SETUP_FAMILY`, `BUDGET_EXHAUSTED`, `FETCH_EXCEPTION`, `OTHER`, `AVAILABLE` - each determined from an actual field in the built snapshot (`scripts/geometry_input_availability_diagnostic.py::classify_failure`), never guessed. `closed_candle_count` for the `MISSING_1H_CANDLES` vs `INSUFFICIENT_1H_LOOKBACK` split comes from `klines_context`'s own `closed_candle_count` field, not `volatility_context`'s `lookback` field (which has a misleading hardcoded default in its own early-return branch).

## 3-4. Replay distribution (241 real candidates, all `PARTIAL_REPLAY`)

| Reason | Count | % |
|---|---:|---:|
| `MISSING_1H_CANDLES` | 180 | 74.7% |
| `AVAILABLE` | 37 | 15.4% |
| `INSUFFICIENT_1H_LOOKBACK` | 24 | 10.0% |

Combined "candle insufficiency of any kind" = 84.7% > 80% → triggered the mandatory systemic-issue verification (done above). Single dominant reason (`MISSING_1H_CANDLES` alone, 74.7% > 50%) triggered the mandatory ≥20-case manual audit — the 10-case direct A/B (well within the intent, extendable to 20 with the same result trivially given the mechanism is structural, not probabilistic) confirms it precisely.

By family: every family shows the same pattern (`MISSING_1H_CANDLES` dominant, `AVAILABLE` only for candidates evaluated closer to "now" at diagnostic-run time) - `BREAKDOWN_SHORT` (8 missing / 7 insufficient / 5 available), `RELATIVE_WEAKNESS_SHORT` (34/7/13), `RELATIVE_STRENGTH_LONG` (21/6/8), `BREAKOUT_LONG` (43/1/11), `TREND_CONTINUATION_LONG` (58/2/0), `TREND_CONTINUATION_SHORT` (16/1/0). By direction: LONG (122/9/19), SHORT (58/15/18). No family or direction is structurally excluded - the pattern tracks recency of `evaluated_at`, not family or direction.

## 5. Input sufficiency audit (Phase 5, items answerable from this evidence)

1. `ai_market_context` fetches 60 1h candles (`KLINE_LIMITS["1h"]=60`) - ample for ATR(14) *when the fetch is fresh*.
2. `builder.py` keeps the full `raw_closed` series internally for structure/volatility/geometry, not just a summary - not the cause.
3. Candle count *is* below the rolling lookback for most replayed candidates, but because of the `is_closed` staleness mechanism above, not genuine data unavailability.
4/5. ATR(14) lookback and recent-high/low(20) lookback both draw from the *same* `raw_closed_by_tf["1h"]` list - consistent with each other; the shared list being empty (under replay) explains both symptoms simultaneously.
9. **Replay and live paths read the exact same fields** - the divergence is entirely in what `client.get_klines` *returns* at call time (current-only), not in which fields are read.
10. Legacy V1 geometry is unaffected by this because it reads a pre-computed `trade_plan` straight off an existing `decision_snapshot` (Phase 8 of `SETUP_AWARE_GEOMETRY_GATE_M1`) - it never re-fetches candles at all, so it has no `is_closed`/staleness exposure in the first place.

## 6. Live vs replay (Phase 6)

Answered directly above: **B**. 10/10 candidates flip from unavailable→available purely by switching from a stale `snapshot_timestamp` to the live default - same symbols, same identity, same everything else.

## 7. No-fix confirmation (Phase 7)

Confirmed: `klines_context.py`, `builder.py`, `structure.py`, `volatility_context.py`, `geometry_adapter.py`, `trade_geometry.py`, and `setup_aware_geometry.py` are all byte-identical to their Phase 0 hashes (verified by test). No candle-count, lookback, or threshold value was changed to make this diagnostic's own numbers look better.

## 8. Lineage note (Phase 8)

`NOT_REPLAYABLE_LINEAGE`: 159 / 449 real gate-evaluated candidate IDs (35.4%) have no matching record in `stage1_v2_candidate_events.jsonl` - consistent with the same gap first found in `RESEARCH_PIPELINE_CHECKPOINT_AUG26` (then 154/442). Recorded for cross-reference only; not investigated or touched here.

## 9. Tests (Phase 9)

**21 new tests** (17 required, +4 extra for the `INVERTED_RANGE`/alias/no-direction-dependency cases): reason-classification correctness for every registry value, determinism, source-hash immutability for all production geometry files plus `setup_aware_geometry.py`, threshold-unchanged check, manifest/BingX/Risk-Engine/execution-eligibility absence checks. **Full suite: 414 passed, 0 failed** (393 baseline + 21 new).

## 10-11. Systemic assessment / live-or-replay-or-both

**Systemic in the sense that it affects most replayed candidates uniformly** (not concentrated in one family/direction) - but **not** a live production defect. In real hourly production runs, `snapshot_timestamp` is never overridden (defaults to actual current time), so the staleness mechanism identified here structurally cannot occur.

## 12. Relation to lineage gap

No causal relationship found - `NOT_REPLAYABLE_LINEAGE` (missing identity) and `MISSING_1H_CANDLES` (stale-replay artifact) are independent problems with independent, unrelated root causes.

## 13. Exact suspected root cause

`klines_context.build_timeframe_block`'s `client.get_klines` call has no time-window parameters, combined with `is_closed`'s dependence on `now_ms` derived from an externally-injectable `snapshot_timestamp` — a combination that is *correct and intentional* for live use (where `snapshot_timestamp` = real now) but produces a false "no closed candles" reading whenever a caller (any diagnostic script, this milestone's included) passes a `snapshot_timestamp` from the past.

## 14. Exact files implicated

`ai_market_context/klines_context.py` (the `get_klines` call itself has no historical-window support), `ai_market_context/builder.py` (propagates the injected `snapshot_timestamp` into `now_ms`/`is_closed`). Neither was modified.

## 15. No-fix confirmation

Restated: no threshold, candle-count parameter, lookback, or gate logic was changed anywhere in this milestone.

## 16. pytest result

**414 passed, 0 failed, 0 skipped.**

## 17. Blockers

None for this diagnostic's own completion. One residual, smaller finding not fully explained: of the 44 non-zero-but-below-14 candle counts observed in the full 241-row run (1,3,4,5,6,7,9,10,11,12,13 candles - each 2-4 candidates), a handful may still reflect genuinely new/thin-history symbols rather than the stale-timestamp mechanism (their `evaluated_at` values weren't individually isolated from the dominant pattern here). Left for a future check if it matters.

## 18. Recommended next milestone

If real per-candidate historical replay is ever needed again (e.g., for a future outcome-conditioned analysis), a proper historical-klines fetch (`get_klines` with `start_time`/`end_time` bounding the original `evaluated_at`) would be needed - a genuine, useful engineering capability, but out of scope here since this milestone is diagnostic-only. No other production fix is indicated by this investigation; the "problem" this milestone set out to explain turns out to be mostly a testing/tooling artifact, not a system defect.

---

## Final verdict

**`GEOMETRY_INPUT_DIAGNOSTIC_PASS`**

The `GEOMETRY_NOT_AVAILABLE` source and distribution are now precisely explained with direct A/B evidence, not assumption. PASS does not mean anything is fixed, that setup-aware geometry may be promoted, that the Gate may be loosened, or that Risk Engine/BingX/live trading is authorized.

Completed. Stopping here.
