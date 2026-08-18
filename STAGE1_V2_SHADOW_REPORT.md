# STAGE1_DIRECTIONAL_CANDIDATE_V2_SHADOW — Completion Report

Status: implemented, tested, live-verified, committed locally (`0340c91`), **NOT pushed**. Stopping here per instructions — no M-next, no LLM, no BingX, no auto-trading.

---

## 1. Modified files

- `scanner/runner.py` — one new isolated block (Step 3b) calling `scanner_v2.shadow.run_shadow(...)` inside `try/except Exception`, wrapped around a new `_save_v2_artifacts()` method. Added `import os` and `from scanner_v2 import shadow as v2_shadow`. **No existing step, method, or field was changed or removed.**

## 2. New files

- `scanner_v2/__init__.py`, `config.py`, `gates.py`, `features.py`, `scoring.py`, `setup_family.py`, `schema.py`, `shadow.py`, `REDUNDANCY_AUDIT.md`
- `tests/test_stage1_v2.py`

## 3. Exact formulas

```
price_component  = clip(momentum, ±10) + clip(rs_rank_signed, ±10) + clip(breakout_signed, ±10)
price_component  = clip(price_component, ±FAMILY_CAP_PRICE=20)
confirmation_mult = 1 + volume_bonus[0..0.30] + volatility_bonus[0..0.20]
                    (bonus *= 0.7 if execution_gate == EXECUTION_PENALTY)
core              = price_component * confirmation_mult
LONG_SCORE  = max(0, core)  + funding_tilt_long[0..3]  + regime_tilt_long[0..3]
SHORT_SCORE = max(0, -core) + funding_tilt_short[0..3] + regime_tilt_short[0..3]

momentum          = clip(priceChangePercent, ±10)
rs_rank_signed    = (percentile_rank(priceChangePercent) - 0.5) * 2 * 10
breakout_signed   = clip((2*(last-low)/(high-low)) - 1, -1, 1) * 10
volume_bonus      = clip(max(0, percentile_rank(quoteVolume) - 0.5) * 2, 0, 1) * 0.30
volatility_bonus  = clip(range_pct / 0.05, 0, 1) * 0.20     where range_pct=(high-low)/open
funding_tilt_raw  = -funding_rate * 500                      (funding_rate = raw decimal, e.g. 0.006=0.6%)
regime_tilt_raw   = clip(BTC_priceChangePercent / 5, -1, 1) * 3
spread_bps        = (ask-bid)/mark_price * 10000
```
Candidate: `max(LONG_SCORE, SHORT_SCORE) >= 12` **and** `execution_gate != EXECUTION_VETO`.

## 4. Exact configurable thresholds (`scanner_v2/config.py`, all env-overridable)

`SPREAD_PENALTY_BPS=15, SPREAD_VETO_BPS=50, EXECUTION_PENALTY_DAMPENING=0.7, CAP_MOMENTUM=10, CAP_RS_RANK=10, CAP_BREAKOUT=10, FAMILY_CAP_PRICE=20, CAP_VOLUME_MULT=0.30, CAP_VOLATILITY_MULT=0.20, VOLATILITY_SATURATION_RANGE_PCT=0.05, CAP_FUNDING_TILT=3, CAP_REGIME_TILT=3, FUNDING_TILT_SCALE=500, REGIME_SATURATION_PCT=5, V2_CANDIDATE_THRESHOLD=12`

## 5. Feature weights

Every family's contribution is already listed in §3/§4 as caps (not separate "weights" — the design uses per-feature clipping + one shared family cap rather than a linear weighted sum, precisely so no single feature's weight can be tuned to dominate).

## 6. Contribution caps

`FAMILY_CAP_PRICE=20` bounds the 3 correlated PRICE sub-features' combined contribution (their uncapped sum can reach 30). `CAP_VOLUME_MULT + CAP_VOLATILITY_MULT = 0.50` bounds the confirmation multiplier to at most 1.5×. `CAP_FUNDING_TILT + CAP_REGIME_TILT = 6 < V2_CANDIDATE_THRESHOLD = 12` is asserted as a hard invariant at import time in `config.py` — funding+regime can never alone reach candidate status. Rationale for every cap documented in `REDUNDANCY_AUDIT.md`.

## 7. Missing-data semantics

Every feature function returns `None` (never a fabricated `0`) when its inputs are missing. A symbol missing from any of the 3 bulk responses gets `candidate_status=VETO`, `execution_gate=EXECUTION_VETO`, and explicit reason codes (`MISSING_TICKER`/`MISSING_MARK`/`MISSING_BOOK`/`INVALID_NUMERIC`) — never silently scored as if present. OI is explicitly tagged `NOT_INCLUDED_AT_STAGE1` (no bulk OI endpoint exists on Binance USDⓈ-M) rather than a fabricated proxy.

## 8. Funding unit regression result

**PASS.** Confirmed live (2026-08-18) against the real `/fapi/v1/premiumIndex` response: `lastFundingRate` is a raw decimal fraction (0.0005 = 0.05%, not 5% and not 0.0005%). Current market-wide max `|funding|` across all 874 symbols: 0.636% (`CXMTUSDT`). `V2_CANDIDATE_V2` reads this correctly (`test_funding_unit_semantics_locked_as_raw_decimal`); V1's untouched thresholds (0.05 trigger, 0.01 score, 0.2 veto — all meaning 5%/1%/20% in real terms, essentially unreachable given the observed 0.636% market-wide max) are separately locked by `test_v1_thresholds_left_untouched` so this milestone cannot accidentally regress V1 either.

## 9. OLD Stage1 regression result

**PASS, byte-identical.** `test_production_snapshot_unchanged_whether_v2_succeeds_or_fails` runs the full `ScannerRunner.run()` pipeline twice against a mocked client — once with V2 succeeding, once with `scanner_v2.shadow.run_shadow` forced to raise `RuntimeError` — and asserts the resulting production snapshot (`universe/reconciliation/stage1/deep_scan/decisions/audit/roster/candidates`, everything except run-specific timestamps) is exactly identical in both cases.

## 10. pytest exact pass/fail/skip

```
110 passed, 0 failed, 0 skipped
```
Breakdown: `test_decision_snapshot.py` 29, `test_invariants.py` 29, `test_stage1_v2.py` 24 (new), `test_trade_geometry.py` 11, `test_universe.py` 5, `test_upstream_fixes.py` 12. All 86 pre-existing tests pass completely unmodified.

## 11. Production scanner exact counts (live run, `scan_id 2026-08-18T08:42:30.927763Z`)

`scan_status=COMPLETE`, `universe=739` (invariant PASS), `stage1: 739 total/739 success/0 fail/140 triggers`, `deep_scan: 140 required/140 complete/0 fail`, `decisions: LONG=1, SHORT=0, WATCH=133, VETO=6, N8=0`. `validate_snapshot.py`: PASS.

## 12. V2 shadow exact counts

`stage1_v1_v2_comparison.json`: `universe_count=739, old_candidate_count=140, v2_candidate_count=399, v2_long_count=125, v2_short_count=274, execution_veto_count=0, missing_data_count=0`. Score percentiles across the whole universe: `p50=13.40, p75=21.82, p90=26.38, p99=29.94, max=33.59`. Execution gate distribution: 714 PASS, 25 EXECUTION_PENALTY, 0 EXECUTION_VETO this run.

## 13. OLD/V2 overlap counts

`overlap=136, old_only=4, v2_only=263`. Reconciliation verified exactly: `overlap+old_only(136+4=140)=old_candidate_count`, `overlap+v2_only(136+263=399)=v2_candidate_count`, `v2_long+v2_short(125+274=399)=v2_candidate_count` — all confirmed both by a dedicated test (`test_comparison_counts_reconcile`) and directly on this real artifact.

## 14. Artifact paths

`artifacts/stage1_v2_shadow.json` (739 records, one per valid perpetual), `artifacts/stage1_v1_v2_comparison.json`. Neither is committed (regenerable, and per instructions nothing from this milestone is pushed).

## 15. Artifact schema

`stage1_v2_shadow.json`: array of `{symbol, candidate_timestamp, old_trigger, old_trigger_reason[], v2_long_score, v2_short_score, v2_direction, v2_feature_components{...}, execution_gate, candidate_status, setup_family, data_quality{...}, reason_codes[], forward_validation{...all null}}`. `stage1_v1_v2_comparison.json`: `{scan_id, generated_at, universe_count, old_candidate_count, v2_candidate_count, overlap_count, old_only_count, v2_only_count, v2_long_count, v2_short_count, score_percentiles{p50,p75,p90,p99,max}, execution_veto_count, missing_data_count}` — no comparative-quality language anywhere (tested directly).

## 16. One real LONG decision trace

**`BTCUSDT`** — `v2_direction=LONG, v2_long_score=20.29, setup_family=RELATIVE_STRENGTH_LONG, execution_gate=PASS`. Components: `momentum=1.44, rs_rank_signed=7.70 (dominant), breakout_signed=4.90, price_component=14.03, volume_bonus=0.30 (max), volatility_bonus=0.08, core=19.43`. `old_trigger=true` (`HIGH_VOLUME`) — this is one of the 136 overlap symbols.

## 17. One real SHORT decision trace

**`XLMUSDT`** — `v2_direction=SHORT, v2_short_score=15.97, setup_family=BREAKDOWN_SHORT, execution_gate=PASS`. Components: `momentum=-2.31, rs_rank_signed=-2.36, breakout_signed=-6.98 (dominant, near 24h low), price_component=-11.65, core=-15.97`. `old_trigger=false` — a `v2_only` symbol V1's simpler trigger never flagged.

## 18. One rejected-by-execution trace

Real: **`BBUSDT`** — `execution_gate=EXECUTION_PENALTY` (`spread_bps=18.93`, between the 15/50bps thresholds), `reason_codes=["SPREAD_WIDE"]`, still reached `candidate_status=CANDIDATE` (SHORT, dampened not blocked) — demonstrating penalty ≠ veto. Zero true `EXECUTION_VETO` occurred in this run (liquid market conditions), so the veto path is additionally demonstrated synthetically: `check_execution_gate(120.0bps)` → `EXECUTION_VETO / ["SPREAD_EXTREME"]`, and feeding a strong `long_score=25.0` alongside it into `classify_candidate_status` still returns `{"candidate_status": "VETO"}` — confirming execution veto overrides any score, exactly as designed.

## 19. Known limitations

- **Thresholds/caps are explicitly uncalibrated** (documented in `config.py` and `REDUNDANCY_AUDIT.md`) — not fit to any historical outcome data, since none exists yet.
- **This produces a high real candidate rate**: 399/739 (54%) of the universe clears `V2_CANDIDATE_THRESHOLD=12`, because `p50=13.40` — the *median* symbol's score already exceeds the threshold. This is reported honestly, not hidden or "fixed" by raising the threshold post-hoc (explicitly forbidden by instructions) — it is itself useful evidence that real calibration work is needed before V2 could be considered for anything beyond shadow logging.
- Cross-sectional feature layer only covers PRICE/VOLUME/VOLATILITY/POSITIONING/REGIME cheaply; OI is `NOT_INCLUDED_AT_STAGE1` (no bulk endpoint exists); true ATR/RVOL stay Deep-Scan-only.
- `PARABOLIC_EXHAUSTION_SHORT` is interface-only, never assignable this milestone (tested directly).
- Forward-validation fields are 100% `null` — no historical outcome data exists yet to populate them.
- `turnover_proxy` is documented as literally `quoteVolume` (no independent turnover metric available cheaply) — not a distinct signal.

## 20. Remaining blockers

**None for this milestone's own PASS criteria.** Before any future milestone could responsibly claim V2 has edge or feed anything live: (a) historical/forward shadow calibration of every cap and the candidate threshold, (b) a computed (not designed) feature-correlation study once enough shadow runs accumulate, (c) fee/slippage/funding-net forward-return validation via the now-wired-but-empty `forward_validation` hooks.

---

## FINAL VERDICT

# STAGE1_V2_SHADOW_PASS

Candidate-generator correctness and observability confirmed: symmetric by construction, execution/alpha cleanly separated, funding/regime structurally incapable of soloing a candidate, cross-sectional features cheap and deterministic, 110/110 tests green, production Stage1 output byte-identical with V2 on or forced-failing, real live artifacts reconcile exactly. **This does not certify positive expected value, and nothing here is pushed, connected to an LLM, or wired to any trading path.**
