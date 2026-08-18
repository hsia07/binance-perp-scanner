# AI_MARKET_CONTEXT_CONTRACT_M1 — Completion Report

Status: implemented, tested, live-verified against real Binance data, artifacts generated, committed locally, **NOT pushed**. Stopping here per instructions — no next milestone.

**PASS here certifies the fact-package builder is correct, deterministic, isolated, and produces real live data. It certifies no trading conclusion, edge, or model behavior — none exists in this package by design.**

---

## 1. Architecture decision (recap, as confirmed with the user)

New, fully independent `ai_market_context/` package. Does **not** modify
`decision_snapshot/` (M1A, frozen upstream contract) or
`scanner_v2/calibration/` (frozen, real-data-accumulating outcome
experiment) in any way — not even to extract shared utilities. Duplicates
the small, proven `FrozenDict`/canonical-hash pattern independently (same
pattern `decision_snapshot/schema.py` and `scanner_v2/schema.py` already use
independently of each other). References `source_candidate_id` and, when a
V1 `decision_snapshot` exists, `source_decision_snapshot_id` /
`source_decision_snapshot_hash`, without importing or touching that
package's code. `refresh()` always creates a new snapshot with
`parent_snapshot_id` set — never overwrites.

## 2. New/modified files

**New package**: `ai_market_context/` — `__init__.py, schema.py, identity.py,
provenance.py, quality.py, rate_limit.py, config.py, klines_context.py,
structure.py, volume_context.py, volatility_context.py,
positioning_context.py, flow_context.py, liquidity_context.py,
regime_context.py, payload.py, builder.py`.

**New tests/scripts**: `tests/test_ai_market_context.py` (35 tests),
`tests/ai_market_context_golden_fixtures.py`,
`scripts/generate_ai_market_context_golden_fixtures.py`,
`scripts/live_verify_ai_market_context.py`.

**Modified (additive only)**:
- `scanner/binance_client.py` — added `get_open_interest_hist(symbol,
  period="15m", limit=30)` (`/futures/data/openInterestHist`); verified live
  against BTCUSDT during audit. No existing method touched.
- `tests/conftest.py` — `FakeBinanceClient` gained
  `get_open_interest_hist()` + an `oi_hist_by_symbol` constructor param,
  additive only.

**Not touched** (per constraint): `decision_snapshot/*`, `scanner_v2/*`
(core + `calibration/`), `scanner/runner.py` — `ai_market_context` is not
wired into the hourly production pipeline this milestone; it is invoked
standalone (script) only, to avoid any uncoordinated full-universe
rate-limit interaction with the three existing independent callers.

---

## 3. Schema / hash / immutability guarantees

`schema_version = "ai_market_context_v1"`. `snapshot_hash` = SHA256 over
canonical JSON (`sort_keys=True, separators=(",",":"), ensure_ascii=True`)
excluding only `generated_at` and `snapshot_hash` itself. The returned
snapshot is deep-frozen (`FrozenDict`); `test_snapshot_immutable` confirms
top-level key assignment raises `TypeError`. Two builds against identical
inputs (same candidate, same canned client data, same injected
`snapshot_timestamp`) produce byte-identical output and identical hashes —
verified both in unit tests and by re-running the golden-fixture generator
twice this session (hashes unchanged across a throttle-timing code change,
confirming hash independence from wall-clock/rate-limit behavior).
`refresh()` never overwrites: always builds a new snapshot with
`parent_snapshot_id` set to the previous `snapshot_id`.

## 4. Candidate identity / provenance / timestamps

Two explicitly-tagged, never-ambiguous origins: `STAGE1_V2_SHADOW` (from a
`scanner_v2/calibration` event-log record) and `STAGE1_V1` (from an
existing `decision_snapshot`, read-only). Three distinct timestamp concepts
kept separate: `candidate.candidate_timestamp` (upstream flag time),
`snapshot_timestamp` (hashed — the market moment this context reflects),
`generated_at` (excluded from hash — finalization bookkeeping). Every major
data block (klines, positioning, funding, liquidity) carries its own
`provenance`: `source_exchange, endpoint, symbol, fetch_timestamp,
exchange_timestamp, data_age_ms, raw_or_derived, formula (if derived),
version`.

## 5. Data quality / staleness / eligibility

Per-family thresholds for `price/book/oi/funding` (their own natural
cadence, not one shared number). Per-timeframe-scaled kline freshness
(`classify_kline_freshness`) — thresholds scale to each timeframe's own
duration (`*1.5` FRESH cutoff, `*3` STALE cutoff), fixing a real design bug
found during construction (see §8). `data_quality.ai_eligible` is `False`
iff any mandatory family (`price, book, kline_1h, kline_4h, kline_1d`) is
`STALE/MISSING/INVALID`. Optional-missing fields stay `None`, never
fabricated; `structure.swing_high/low` explicitly `"NOT_IMPLEMENTED"`.

## 6. Rate-limit independence

`ai_market_context/rate_limit.py`'s `RequestBudget` (default
`throttle_seconds=0.2`, `max_fetches=50`, both env-overridable) is a fully
separate implementation from the outcome filler's own protection
(`scanner_v2/calibration/outcome_filler.py`, untouched this milestone). One
`RequestBudget` instance per snapshot build. Exhausting the budget raises
`BudgetExhausted`, treated as MISSING data — never retried past the cap.

## 7. No-trading-conclusion guarantee

No field is ever a BUY/SELL action, confidence score, position size, or
stop price. `test_package_never_imports_forbidden_modules` (AST-based)
confirms `ai_market_context/` never imports `scanner.runner`, any LLM SDK,
or anything BingX-related. `test_builder_output_has_no_action_fields`
scans the full snapshot for forbidden keys/values.

---

## 8. Bugs found and fixed during construction (self-caught, no user report needed)

1. **Wasteful double kline fetch** — `build_timeframe_block()` now returns
   `raw_closed` so structure/volume/volatility reuse the same fetch instead
   of a second one, halving fetch count per timeframe (5→ still 5, not 10).
2. **Hash non-determinism** — `snapshot_timestamp`/`generated_at` made
   injectable parameters (mirrors `decision_snapshot`'s existing
   `generated_at` pattern); `now_ms` derived from the injected timestamp,
   not a separate `time.time()` call.
3. **Flat kline-freshness threshold (real design bug)** — one flat
   2min/15min threshold was being applied to all 5 kline timeframes,
   meaning a completely normal 20-hour-old 1d candle would misclassify as
   STALE. Fixed with per-timeframe-scaled thresholds; dedicated regression
   test proves the same 20h age is FRESH for `1d` and STALE for `5m`.
4. **Unrealistic fixture timestamps** — shared `conftest.py` klines use
   near-epoch-0 timestamps; wrote a dedicated realistic-timestamp generator
   for the golden fixtures so `ai_eligible` correctly reads `True`/`False`.
5. **Backwards import direction** — a fixture-builder file was initially
   inside the production package but imported test code; moved to `tests/`.
6. **`dict(snap)` silently stripping immutability** — fixed to return the
   frozen snapshot itself, not a shallow re-wrap.
7. **Slow test suite (59.6s → 0.63s)** — default real-throttle
   `RequestBudget` instances were sleeping for real in tests against a fake
   client; every direct call site now passes a zero-throttle budget.
   Confirmed this fix does not change any snapshot hash (content/hash is
   independent of call timing, as designed).

---

## 9. Test results

```
171 passed, 0 failed, 0 skipped   (full project suite)
```
Breakdown: `test_decision_snapshot.py` 29, `test_invariants.py` 29,
`test_stage1_v2.py` 24, `test_stage1_v2_calibration.py` 26,
`test_trade_geometry.py` 11, `test_universe.py` 5, `test_upstream_fixes.py`
12, **`test_ai_market_context.py` 35 (new, this milestone)**.

`test_ai_market_context.py` covers all 33 required items: schema
validation, determinism ×2, canonical-hash determinism, immutability,
refresh/`parent_snapshot_id` ×2, timestamp-semantics distinctness ×3,
closed-vs-forming candle correctness ×3 (1h/4h/1d, parametrized), taker-sell
formula, OI quadrant ×2 (all 4 labels + raw values present), funding-unit
semantics, spread_bps, staleness scaling ×2 (including the timeframe-scaling
regression test), mandatory-missing→ineligible ×2, optional-missing-not-
fabricated, provenance presence, raw-vs-derived tagging,
proposer/critic hash identity, payload-size bound, no-secrets scan,
package-isolation AST test, builder-failure-safety, V1/V2/outcome-engine
untouched-regression ×3, rate-limit budget enforcement ×2, golden fixtures
×2 (parametrized ×3 individual + 1 combined).

Freeze-manifest and outcome-engine regression re-confirmed independently:
`test_v1_and_v2_scoring_source_hashes_match_freeze_manifest` and
`test_outcome_engine_module_still_importable_and_unchanged_behavior` both
PASS — `scanner_v2/calibration` untouched.

## 10. Golden fixtures (locked SHA256)

| fixture | snapshot_id | snapshot_hash | ai_eligible |
|---|---|---|---|
| LONG | `ctx_18bbdad270929c5646dfbc3e18fbfb13` | `a0e511528611e4d47c9e6ba5010b4bb25d4f1345f1bafe166ba56554b112e94b` | True |
| SHORT | `ctx_3b1a71b4fc540315c1754410953d50c8` | `f977d79b7d98c180a3f98dffed6b171eeefe2009ab38ce76d07a9247709bfe65` | True |
| DATA_QUALITY_REJECT | `ctx_657a97b07a3da415def9fdda033fdaef` | `c1b85e38864e68815e7ec510ca31a12b1022c03806ca12398744783a604e8a65` | False |

Reject fixture deliberately omits the book ticker (a mandatory family) —
correctly flips `ai_eligible` to `False` without affecting any other
family's status. Re-generating with no code change reproduces byte-identical
JSON and identical hashes (verified twice this session, including after the
rate-limit throttle fix, confirming hash independence from timing).

---

## 11. Live verification (Part X) — real Binance data, candidate-level only

Source: `artifacts/stage1_v2_candidate_events.jsonl` (2217 real accumulated
records from this session's earlier milestone). No threshold was changed to
manufacture a direction — the first matching real LONG/SHORT records were
used as-is. All three candidates were genuinely available live; **no
fixture fallback was needed.**

| candidate | symbol | direction | fetches | elapsed | payload bytes | ai_eligible | all families |
|---|---|---|---|---|---|---|---|
| BTCUSDT reference | BTCUSDT | LONG | 11 | 2.69s | 14,515 | True | all FRESH |
| real LONG | LTCUSDT | LONG | 14 | 3.31s | 14,264 | True | all FRESH |
| real SHORT | XLMUSDT | SHORT | 14 | 3.46s | 14,426 | True | all FRESH |

`snapshot_hash`: BTCUSDT `5d9bd0de2baaee7cf7b5cb9127d9721f6564cf4b0ae77d1ba5a35b02220f12c3`,
LTCUSDT `cade467ba2a0ca54b10d82707c25b2b82f6bf5147ed6c61c355ef274b03358c0`,
XLMUSDT `804cf9e6c6744b8a85694b02d9666d6bf98066189f1ce169c796cc68adf325f2`.

Fetch counts (11/14/14) stayed well under the 50-per-run budget cap; the
BTCUSDT snapshot used fewer fetches because it reuses its own klines for
`market_regime` instead of a separate BTC fetch (the `symbol == BTC_SYMBOL`
branch in `builder.py`). Both regime code paths (self-reference and
separate-fetch) were exercised live. All 3 payloads well under the 65,536
byte bound. No fixture fallback triggered; no IP-ban/418 encountered
(throttled, candidate-level-only fetching — 3 candidates, not a
full-universe scan).

## 12. Artifacts generated (Part Y)

- `artifacts/ai_market_context_schema_v1.json` — structural type-shape
  derived from a real built snapshot (20 top-level keys).
- `artifacts/ai_market_context_contract_v1.md` — human-readable contract:
  guarantees, top-level shape, identity origins, timestamp semantics,
  explicit non-goals.
- `artifacts/ai_market_context_live_samples.jsonl` — the 3 real live
  snapshots above (committed).
- `artifacts/ai_market_context_payload_report.json` — byte size / field
  count / bound-check for all 3 golden + 3 live snapshots (all within
  bound).
- `artifacts/ai_market_context_rate_limit_report.json` — fetch
  count/elapsed/throttle/cap per live candidate.
- `artifacts/ai_market_context_golden_fixtures/{long,short,reject}.json`
  (committed).

**Note on `.gitignore`:** `artifacts/*.json` (top-level files only) is
already excluded by this repo's existing `.gitignore` policy (`# Artifacts
(local cache, but not snapshot)`) — consistent with how every prior
milestone's own JSON reports (freeze manifest, bucket/baseline/setup-family
analysis, etc.) were also left as regenerable local output, never
committed. `ai_market_context_schema_v1.json`, `_payload_report.json`, and
`_rate_limit_report.json` follow that same existing policy (regenerable via
their scripts); `_contract_v1.md`, `_live_samples.jsonl`, and the
`golden_fixtures/` subdirectory (not matched by the top-level-only glob) are
committed.

---

## 13. Security boundary

No trading credentials anywhere in this package — `BinanceClient()`
requires no API key/secret for any endpoint this package calls (all public
market-data endpoints). Confirmed by grep across all newly generated
artifacts (`schema_v1.json, contract_v1.md, live_samples.jsonl,
rate_limit_report.json, payload_report.json`) for
`api[_-]?key|secret|password|token` — zero matches.

## 14. Blockers

**None.** All 33 required test items implemented and passing, full 171-test
project suite green, V1/V2/outcome-engine untouched and re-confirmed,
3 real live candidates built successfully with zero fixture fallback, all
5 Part Y artifacts generated, no secrets, no trading conclusions possible
by construction.

---

## FINAL VERDICT

# AI_MARKET_CONTEXT_M1_PASS

`ai_market_context/` is a complete, independent, deterministic,
hash-verifiable, immutable fact-package builder — verified against real
live Binance data for a BTCUSDT reference, a real LONG, and a real SHORT
candidate, with zero modification to `decision_snapshot/` or
`scanner_v2/calibration/`, zero trading conclusions possible, and its own
independent rate-limit protection. Not wired into the hourly production
pipeline this milestone (standalone package + scripts only). Nothing here
is pushed, connected to an LLM, or promoted to production.
