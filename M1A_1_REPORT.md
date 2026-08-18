# M1A_1_UPSTREAM_CORRECTNESS_FIX — Report

Status: **implemented, tested, committed locally (`daece1c`), NOT pushed.** Stopping here per instructions, waiting for human review before anything else.

---

## 1. ROOT CAUSE — volume

`scanner/stage1.py` read `ticker.get("quoteAsset", 0)`. Verified live against the real Binance USDⓈ-M `/fapi/v1/ticker/24hr` response for BTCUSDT (not assumed from the prompt):

```json
{"symbol":"BTCUSDT","volume":"136311.600","quoteVolume":"8702743504.51", ...}
```

`quoteAsset` **does not exist anywhere in the real response.** There are two volume-shaped fields: `volume` (base-asset units, e.g. BTC) and `quoteVolume` (quote-asset/USDT units — the dollar-notional figure the `>500,000,000` / `>1,000,000,000` thresholds elsewhere in the code are clearly written for). The bug meant `.get("quoteAsset", 0)` always fell through to the literal default `0`, for every symbol, on every run, unconditionally.

**Fix:** read `ticker.get("quoteVolume")` (no default). If the key is genuinely absent, `volume_24h = None` — never a fabricated `0`.

---

## 2. ROOT CAUSE — EMA26

`scanner/indicators.py::TechnicalIndicators.ema()` (untouched by this fix) requires `len(values) >= period`. `scanner/deep_scan.py` fetched 1h klines with `limit=24` — one candle short of EMA-26's bare minimum of 26. So `indicators_1h["ema_26"]` was `None` on every single Deep Scan, unconditionally, which made `DecisionGate._check_ema_cross()` return `"UNKNOWN"` for 1h on every candidate, every run.

"Minimum reasonable length" reasoning: at the bare minimum (26 candles), EMA is literally just the seed SMA with zero smoothing iterations — technically valid but not meaningfully "exponential" yet. Using the standard convergence estimate for Wilder/EMA-style smoothing, the seed's residual influence decays as `(1 - 2/(period+1))^n`; for period=26 (α≈0.0741), influence drops below 5% at `n ≈ ln(0.05)/ln(1-0.0741) ≈ 39` bars past the minimum, i.e. around 65 candles total. **Fix: raised the limit to 100** — comfortably past that convergence point, matching the round numbers already used for 5m (288) and 15m (96).

EMA formula: unchanged. Score thresholds: unchanged. Only the amount of 1h history fetched changed.

---

## 3. FILES CHANGED

- `scanner/stage1.py` — `quoteAsset` → `quoteVolume`; `None` on missing (no fake `0`); trigger check guarded against `None` (`volume_24h is not None and volume_24h > 1e9`).
- `scanner/decision_gate.py` — `stage1_data.get("volume_24h") or 0` for the internal scoring bonus only (the raw field persisted elsewhere stays `None` when genuinely missing — this guard exists purely to stop a `None > 500000000` crash, documented inline).
- `scanner/deep_scan.py` — 1h kline fetch `limit=24` → `limit=100`, with the convergence/weight reasoning as a code comment.
- `tests/test_upstream_fixes.py` — new, 12 tests (below).

---

## 4. TESTS

```
86 passed, 0 failed, 0 skipped
```
- 74 pre-existing (43 scanner + 31 M1A) — **all still pass, unmodified**
- 12 new in `tests/test_upstream_fixes.py`, covering all 4 required categories:
  - real ticker-shaped fixture reads `quoteVolume` correctly (`test_real_ticker_shaped_fixture_reads_quote_volume_correctly`)
  - missing quote volume stays `None`, never `0` (`test_missing_quote_volume_stays_none_not_zero`, plus `test_old_wrong_field_name_would_have_produced_zero` which proves the fix switched fields rather than just adding a fallback)
  - 1h EMA26 computes with sufficient candles (`test_deep_scan_1h_ema26_computable_with_new_limit`, `test_ema_cross_produces_real_verdict_with_sufficient_data`)
  - insufficient candles keep `None`/`"UNKNOWN"`, not a crash or fabricated value (`test_insufficient_1h_candles_keeps_ema26_null_and_trend_unknown`)
  - plus crash-safety tests for both fixes' downstream consumers (Stage1 trigger, DecisionGate scoring)

---

## 5. LIVE SCAN RESULT

Ran `scripts/run_scan.py` live against Binance after both fixes:

`scan_id 2026-08-18T01:19:56.641321Z` — **scan_status: COMPLETE**
- 738 valid perpetuals, universe invariant PASS
- Stage1: 738/738 success, 0 fail, 108 triggers
- Deep Scan: 108 required / 108 complete / 0 fail
- `validate_snapshot.py`: PASS
- `scripts/build_decision_snapshots.py` rebuilt against this artifact: 1 FrozenDecisionSnapshotV1 produced, 0 rejections, all M1A hash/replay/immutability guarantees intact (same test suite, still 86/86)

---

## 6. BEFORE / AFTER COUNTS

| | BEFORE (pre-fix, `scan_id …23:57:17`) | AFTER (post-fix, `scan_id …01:19:56`) |
|---|---|---|
| valid_perpetual | 738 | 738 |
| Stage1 triggers | 109 | 108 |
| Deep Scan required/complete | 109/109 | 108/108 |
| LONG | 21 | 0 |
| SHORT | 10 | 1 |
| WATCH | 71 | 97 |
| VETO | 7 | 10 |
| N8 | 0 | 0 |
| eligible candidates (M1A) | 31 | 1 |
| total runtime | ~137s (23:57:17→23:59:33) | ~123s (09:19:56→09:21:59) |
| Deep Scan phase only | ~28.6s | ~28.5s |

(These two runs are ~1h22m apart in real market time, so part of the difference is genuinely different market conditions, not purely the fix — see §11 for how the *mechanism*, not just the count delta, was isolated.)

---

## 7. VOLUME VALIDATION

Across all 108 post-fix candidates: **0 zero, 0 none, 108 nonzero.** Sample real values: BTCUSDT-class symbols show $8.7B, $5.5B, $4.7B 24h quote volume — matching the live API check in §1. Before the fix, this field was 0.0 for literally every symbol, every run, with no exceptions (confirmed by re-reading the pre-fix artifact used as the M1A report's sample).

---

## 8. EMA26 VALIDATION

Across all 108 post-fix candidates: **0 null, 108 present.** 1H trend distribution flipped from **100% `"UNKNOWN"`** (every prior run, unconditionally) to a real split: 60 BEARISH, 38 BULLISH, 10 N/A (VETO candidates, different reason-code shape). Fixed-limit unit test (`test_insufficient_1h_candles_keeps_ema26_null_and_trend_unknown`) confirms symbols with genuinely thin history (e.g. newly-listed, <26 1h candles available) still correctly fail closed to `null`/`"UNKNOWN"` rather than crashing or fabricating a value.

---

## 9. API WEIGHT / RUNTIME IMPACT

**Measured, not assumed.** Direct comparison of Binance's `x-mbx-used-weight-1m` response header across `/fapi/v1/klines?symbol=BTCUSDT&interval=1h&limit=N`:

| limit | weight consumed by that call |
|---|---|
| 24 (old) | 1 |
| 26 | 1 |
| **100 (new)** | **1** |
| 200 | 2 |

**The fix costs zero additional API weight per call** — `limit=100` sits inside the same weight=1 bracket as the old `limit=24`; the bracket only steps up to weight=2 beyond `limit=100`. Total scan runtime was not worse after the fix (123s vs 137s — the difference is well within normal run-to-run network variance, not a regression). Deep Scan phase duration was effectively identical (28.5s vs 28.6s), consistent with unchanged per-call weight and near-identical trigger counts (108 vs 109). Zero API errors in either run (`stage1_fail: 0`, `deep_scan_fail: 0` both runs).

---

## 10. M1A REGRESSION

All M1A guarantees re-verified against the *new* post-fix artifact and against the full test suite:
- `decision_snapshot` package: 0 changes, still zero imports from `scanner`/network libraries (same AST-walk tests, still passing)
- Hash determinism, replay bit-equivalence, `FrozenDict` immutability, missing≠0 semantics: all still pass (same 29 M1A tests, unmodified, still green)
- Rebuilding snapshots against the new artifact worked without any pipeline changes — confirms `decision_snapshot` correctly treats the scanner as a frozen upstream producer regardless of what correctness fixes happen inside it, as designed.

---

## 11. DECISION IMPACT

**This is a real, large, and correct shift — not a regression.** Mechanism, isolated directly from the live data rather than inferred:

The scoring formula (unchanged) is `score = 50 ± (EMA trend: 10) ± (RSI extreme: 15) ± (price move: 5) ± (funding: 3) + (volume>500M: 2)`, with LONG at `score>60` / SHORT at `score<40`. Before the fix, the EMA trend term was **always exactly 0** (since `ema_cross` was always `"UNKNOWN"`) — so LONG/SHORT signals were being decided *without* any 1h trend filter at all, relying only on RSI/momentum/funding.

Direct evidence from the post-fix artifact:
- **15 WATCH candidates sit at exactly `score=60`** with a real `BEARISH` 1h trend contributing `-10` (e.g. `MEUSDT`, `PROMUSDT`, `BROCCOLIF3BUSDT`). Under the old bug, that same `-10` would have been `0`, putting their score at `70` → these would have been emitted as **LONG** signals *against* a genuine 1h downtrend.
- **10 WATCH candidates sit at exactly `score=40`** with a real `BULLISH` 1h trend contributing `+10`; under the old bug they'd have scored `30` → emitted as **SHORT** *against* a genuine 1h uptrend.

That's 25 of the ~31-candidate swing directly and concretely attributable to the EMA fix correctly re-enabling a trend filter that was silently dead. This is exactly a **"correctness fix causing a previously-wrong result to be corrected"** — the scanner's own scoring model was designed to weigh 1h trend at ±10, and for its entire operational history that term silently contributed 0 for every candidate, every run. The volume fix's `+2` bonus is real but secondary in magnitude next to this ±10 term.

**No threshold was touched to make before/after counts match or look consistent** — the counts are honestly different, and that difference is now explained down to specific symbols and specific scoring terms, not asserted.

---

## 12. REMAINING GAPS

- `stage1.py` still has the same `float(x.get(y, 0))`-with-silent-0-default pattern for `last_price`, `mark_price`, `index_price`, `price_change_24h`, `bid`, `ask`, `funding_rate` — out of this round's explicit scope (only `volume_24h` was named), but the same class of bug could theoretically exist there too. Flagging, not fixing.
- Raising 1h lookback to 100 also gives RSI(14) and ATR(14) on the 1h timeframe more Wilder-smoothing warm-up than before (they were already computable at 24 candles, so this isn't a bug fix for them, but their *numeric values* will shift slightly toward better-converged figures as a side effect of more input data — same formula, longer input window). Worth knowing since ATR feeds directly into `trade_geometry`'s entry/stop/target/RR.
- `config.py` defines `KLINE_LOOKBACK_HOURS=24` but `deep_scan.py` never reads it — the 5m/15m/1h limits are all hardcoded literals. Not touched (out of scope), but means this config value is presently dead/misleading.

---

## 13. COMMIT HASH

`daece1c` (local only — `git log -1`: "M1A_1: fix stage1 quoteVolume field and 1h EMA26 minimum-lookback bug"). **Not pushed to `origin/main`.**

---

## 14. FINAL VERDICT

**PASS.** Both bugs root-caused against real live API evidence (not guessed), fixed with missing≠0 semantics preserved and crash-safety guards added, zero EMA-formula or score-threshold changes, zero measured API-weight or runtime cost, 86/86 tests green (12 new + 74 unmodified), M1A hash/replay/immutability fully intact, and the resulting decision-distribution shift traced to specific symbols and specific scoring terms rather than asserted.

**Stopping here — not pushed, not proceeding further — per instructions.**
