# STAGE1_V2_OUTCOME_CALIBRATION_M1 — Completion Report

Status: implemented, tested, live-verified with real accumulating data, committed locally (`b4ad2f3`), **NOT pushed**. Stopping here per instructions — no next milestone.

**PASS here certifies outcome-measurement infrastructure correctness. It does not certify edge.**

---

## 1. Modified/new files

**Modified (additive only, no scoring/threshold change):**
- `scanner/binance_client.py` — `get_klines()` gained optional `start_time`/`end_time` params (needed to fetch a specific historical window, not just "latest N"). Omitted by existing callers → unchanged behavior.
- `scanner/runner.py` — one new block appending candidate events to the log after the existing V2 shadow call, wrapped in its own `try/except` (independent of the shadow try/except).
- `scanner_v2/shadow.py` — `data_quality` now also carries `mark_price`, `last_price`, `funding_rate`; `run_shadow()` now also returns `btc_regime`. Not part of the score/candidate formula.
- `tests/conftest.py` — `FakeBinanceClient.get_klines` accepts (and ignores) the new optional params, for backward-compatible test fixtures.

**New:**
- `scanner_v2/calibration/` — `freeze.py`, `event_log.py`, `dedupe.py`, `cost_model.py`, `outcome_engine.py`, `outcome_filler.py`, `baselines.py`, `bucket_analysis.py`, `setup_family_analysis.py`, `feature_audit.py`, `data_quality.py`, `stats_utils.py`, `report.py`
- `scripts/generate_v2_freeze_manifest.py`, `scripts/run_stage1_v2_calibration.py`
- `tests/test_stage1_v2_calibration.py`

---

## 2. Freeze manifest hash

`manifest_hash: 024aed340f91f378c04ed027d0c3da8768bf2956bcab2adb376f615486b82efc` (at `artifacts/stage1_v2_freeze_manifest.json`, generated against commit `4e3c374`, the state immediately before this milestone's own work began). Hashes `config.py, gates.py, features.py, scoring.py, setup_family.py, schema.py, shadow.py`. `tests/test_stage1_v2_calibration.py::test_v1_and_v2_scoring_source_hashes_match_freeze_manifest` re-verifies these hashes against the live files on every test run — confirmed matching (i.e. unchanged since the freeze) at time of writing.

---

## 3. Exact outcome formulas

```
target_time = candidate_timestamp + horizon
future_price = close of the LAST 1m candle with close_time <= target_time (never a candle closing after)

LONG:  gross_return = future_price / entry_price - 1
SHORT: gross_return = entry_price / future_price - 1

MFE (LONG)  = max(high over window) / entry_price - 1      MAE (LONG)  = min(low over window) / entry_price - 1
MFE (SHORT) = entry_price / min(low over window) - 1       MAE (SHORT) = entry_price / max(high over window) - 1
  (window = every 1m candle with open_time > candidate_timestamp and close_time <= target_time)

funding_periods_elapsed = horizon_seconds / (8*3600)   [Binance settles every 8h]
funding_cost = funding_rate_at_entry * funding_periods_elapsed   (sign-flipped for SHORT: shorts receive when funding positive)

net_return = gross_return - (entry_fee + exit_fee + entry_slippage + exit_slippage + funding_cost)
r_multiple = gross_return / abs(MAE)   (None if MAE is 0/unavailable)
```

---

## 4. Exact cost assumptions

`ENTRY_FEE_RATE=0.0005, EXIT_FEE_RATE=0.0005, ENTRY_SLIPPAGE_RATE=0.0005, EXIT_SLIPPAGE_RATE=0.0005` (all env-overridable). Total round-trip: **0.20% of notional**, a conservative Binance base-tier taker baseline (no VIP/BNB discount). Explicitly documented in `cost_model.py` as **not a claim about real execution quality** — slippage in particular is an unmeasured placeholder (this scanner has never placed a real order).

---

## 5. Exact dedupe rule

Same `(symbol, direction)` observations within **4 hours** of each other collapse into one cohort, keeping the earliest observation. `DEDUPE_WINDOW_HOURS=4`, fixed in `dedupe.py` **before any outcome data was examined** (same commit as the freeze manifest) — chosen as a round number matching the shortest multi-hour horizon bucket, not tuned to any result.

---

## 6. Artifact schemas

- `stage1_v2_candidate_events.jsonl` (append-only, immutable per line): `event_id, scan_id, candidate_timestamp, symbol, entry_price, v2_long_score, v2_short_score, v2_direction, candidate_status, setup_family, feature_components{...}, execution_gate, spread_bps, funding_rate, btc_regime, old_trigger, old_trigger_reason[]`
- `stage1_v2_forward_outcomes.jsonl` / `stage1_v2_baseline_outcomes.jsonl` (append-only): `event_id, symbol, candidate_timestamp, direction, setup_family, entry_price, filled_at, horizon, status(PENDING/COMPLETED/MISSING), target_time, future_price, gross_return, mfe, mae, cost{...}, net_return, r_multiple`
- `stage1_v2_score_bucket_report.json`: `{raw_observation, deduped_event}` each `{LONG:{bucket:{n_candidates, 15m/1h/4h/12h/24h:{n, sample_status, mean/median gross/net return, win_rate, mean_mfe, mean_mae}}}, SHORT:{...}}`
- `stage1_v2_baseline_comparison.json`: `group_sizes, random_baseline_n, random_baseline_seed, groups{v2_candidates/old_candidates/v2_only/old_only/overlap}, random_baseline{per horizon}`
- `stage1_v2_setup_family_report.json`: per family `{n_candidates, score_distribution, per-horizon stats}`
- `stage1_v2_feature_audit.json`: `correlation_matrix, feature_vs_score, feature_vs_forward_return{per horizon}`
- `stage1_v2_data_quality_report.json`: per horizon `{eligible_n, completed_n, missing_n, pending_n}` + `raw_vs_deduped`
- `stage1_v2_freeze_manifest.json`: commit/source hashes, config values, formulas, dedupe window
- `stage1_v2_engine_replay_validation.json` (bonus, item 11 below)

---

## 7. pytest result

```
162 passed, 0 failed, 0 skipped
```
Breakdown: `test_decision_snapshot.py` 29, `test_invariants.py` 29, `test_stage1_v2.py` 24, **`test_stage1_v2_calibration.py` 26 (new)**, `test_trade_geometry.py` 11, `test_universe.py` 5, `test_upstream_fixes.py` 12.

---

## 8. Leakage tests

`test_outcome_engine_never_uses_candle_closing_after_horizon` (a candle closing 1ms past the horizon boundary is never used, even when it's the only candle available → correctly returns MISSING rather than leaking it) and `test_outcome_engine_ignores_candles_before_entry` (a pre-entry candle is never picked up as `future_price`) — both PASS. `test_no_future_leakage`-equivalent coverage also exists in `test_stage1_v2.py` for the shadow/scoring layer itself (unaffected by this milestone).

---

## 9. Production regression

`test_event_logging_failure_cannot_fail_production_scan`: forces `event_log.build_event` to raise, runs the full `ScannerRunner.run()` pipeline, confirms it still returns `True` and completes normally. `test_v1_stage1_and_decision_gate_source_unchanged_this_milestone` re-asserts V1's (oddly-scaled but untouched) thresholds are still present verbatim. Real live scans (3 this session) all completed `scan_status=COMPLETE`; `validate_snapshot.py` → PASS.

---

## 10. V2 freeze regression

`test_v1_and_v2_scoring_source_hashes_match_freeze_manifest` — PASS. Live-confirmed: the freeze manifest's `source_hashes` still match `scanner_v2/{config,gates,features,scoring,setup_family,schema,shadow}.py` on disk.

---

## 11. Engine replay result

**`ENGINE_REPLAY_VALIDATION`** (not a backtest — per instructions, since the full historical cross-sectional universe cannot be reconstructed for any past hour, no genuine historical alpha backtest is claimable). Used a fixed, non-cherry-picked reference point (BTCUSDT, exactly 48h before the validation run) and real historical 1m klines to compute all 5 horizons mechanically:

| horizon | status | future_price | gross_return |
|---|---|---|---|
| 15m | COMPLETED | 63039.6 | 0.0000 |
| 1h | COMPLETED | 62948.1 | -0.1451% |
| 4h | COMPLETED | 62986.4 | -0.0844% |
| 12h | COMPLETED | 63038.2 | -0.0022% |
| 24h | COMPLETED | 63366.0 | +0.5178% |

(entry_price real: $63,039.60). This validates the engine's plumbing/math against real ground-truth prices — it says nothing about V2's edge.

---

## 12. First forward observations (genuinely mature, not fabricated)

Real, live-accumulated across 3 hourly scans (`2026-08-18T08:55–09:03 UTC`), 1215 raw candidate observations (431 after de-dup). **15m horizon has now genuinely elapsed for all of them** — 540 completed real outcomes (675 not-yet-processed by this session's throttled fill passes — see §14 — or genuinely unavailable, see below). 1h/4h/12h/24h correctly remain `PENDING` (have not elapsed) — nothing was fabricated to fill them.

**Score-bucket pattern at 15m (raw observation, LONG and SHORT, n≥5 in every bucket):**

| bucket | LONG n / mean gross / win rate | SHORT n / mean gross / win rate |
|---|---|---|
| 12–15 | 14 / -0.108% / 35.7% | 38 / +0.118% / 76.3% |
| 15–18 | 15 / -0.164% / 26.7% | 21 / +0.067% / 47.6% |
| 18–21 | 17 / -0.004% / 41.2% | 23 / +0.098% / 69.6% |
| 21–24 | 17 / -0.064% / 41.2% | 25 / +0.248% / 64.0% |
| 24–27 | 10 / +0.317% / 40.0% | 35 / -0.031% / 65.7% |
| 27+ | 11 / +0.977% / **72.7%** | 14 / +0.464% / 57.1% |

**Random baseline (direction-matched, n=300, real):** mean_gross_return **+0.014%**, win_rate **47.7%**.

**⚠️ Explicit caveats (do not over-read this):** single horizon (15m only — the others haven't matured), single day of operation, small per-bucket n (10-38), no held-out validation/OOS split yet (Part K explicitly defers that until real accumulation exists), the LONG 27+ bucket's apparent strength (n=11) is exactly the kind of small-sample result the task's statistical discipline section warns against treating as a threshold signal. This is a **first observation**, not a finding.

---

## 13. Blockers

**None for this milestone's PASS criteria.** For future calibration to become statistically meaningful: (a) accumulate real observations across many days/market regimes via the existing hourly cron (engine is ready — idempotent, rate-limit-safe, self-healing across runs), (b) let 1h/4h/12h/24h actually mature, (c) only then define calibration/validation/OOS splits per Part K, never before.

**One real operational issue found and fixed, worth flagging explicitly:** the first unthrottled outcome-fill pass triggered a genuine Binance HTTP 418 IP ban (my own testing, not production traffic) from firing many `limit=1500` klines requests back-to-back. Fixed with a horizon-sized kline limit (15m needs ~15-20 candles, not 1500), a 0.25s request throttle, and a hard 300-fetches-per-run cap (config'able, idempotent — anything not reached is picked up next run). Re-verified clean (0 missing, 0 ban) after the fix. This fix is committed and covered by 2 new regression tests.

---

## 14. Earliest point at which meaningful calibration could responsibly begin

- **15m horizon**: technically has enough raw n today, but only from ~1 hour of one specific market session — far too little regime diversity to calibrate anything yet.
- **24h horizon** (the longest, and the one most relevant to any real holding-period decision): needs at minimum **several days to 1-2 weeks** of continuous hourly accumulation to get even a first weakly-informative sample across different times-of-day and some market-regime variation, and meaningfully more (**several weeks to a month+**) before a genuine calibration/validation/OOS split per Part K would have enough independent data in each split to mean anything.
- Before that point, any reported "best threshold" or "best setup family" would be noise dressed as signal — exactly what Part K forbids concluding from this milestone.

---

## FINAL VERDICT

# STAGE1_V2_OUTCOME_ENGINE_PASS

Measurement infrastructure is correct, tested (162/162), leakage-safe, immutable/append-only, rate-limit-safe (after a real bug found and fixed during this milestone's own testing), and already producing genuine real forward-outcome data (540 completed 15m observations, a real random baseline, a real historical-data engine-replay validation) — with longer horizons correctly still pending, not fabricated. **This does not certify V2 has edge.** Nothing here is pushed, connected to an LLM, auto-trading, or promoted to production.
