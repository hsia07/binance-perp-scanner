# SETUP_AWARE_GEOMETRY_GATE_M1 — Completion Report

**Verdict: `SETUP_AWARE_GEOMETRY_GATE_M1_PASS`**

Setup-family-aware geometry semantics are now available as a shadow diagnostic. The production gate is untouched. PASS here means only that the geometry model is now semantically aligned per family, deterministic, and strict — not that more trades should happen.

---

## 1. Root cause

`strict_candidate_gate/geometry_adapter.py`'s V2/SHADOW path calls `scanner/trade_geometry.py::compute_trade_geometry`, which unconditionally anchors `ideal_entry` at the 20-period support (LONG) / resistance (SHORT) — a pullback/mean-reversion entry model. Correct for `TREND_CONTINUATION_*` and `RELATIVE_STRENGTH/WEAKNESS_*` (genuinely "pulling back within an ongoing move"), but wrong for `BREAKOUT_LONG` (price is AT/NEAR the range high, breaking UP - the natural anchor is that broken level, not the opposite side) and symmetrically wrong for `BREAKDOWN_SHORT`. Confirmed live (`RESEARCH_PIPELINE_CHECKPOINT_AUG26`): RR was consistently healthy (3.5x–8x) while `price_distance_atr`, measured from the wrong anchor, was 1.9–6.9 ATR against `MAX_PRICE_DISTANCE_ATR=1.0`.

## 2. Old vs new geometry formulas

| Family | Old entry anchor | New entry anchor | Changed? |
|---|---|---|---|
| BREAKOUT_LONG | support (20-period low) | **resistance** (breakout level) | ✅ |
| BREAKDOWN_SHORT | resistance (20-period high) | **support** (breakdown level) | ✅ |
| TREND_CONTINUATION_LONG | support | support (unchanged) | — |
| TREND_CONTINUATION_SHORT | resistance | resistance (unchanged) | — |
| RELATIVE_STRENGTH_LONG | support | support (unchanged) | — |
| RELATIVE_WEAKNESS_SHORT | resistance | resistance (unchanged) | — |

Breakout/breakdown targets use the classic, deterministic "measured move" (prior range height projected beyond the broken level) instead of the opposite range side. Trend-continuation/RS/RW keep the exact existing formula. `MIN_RR=1.5` and `MAX_PRICE_DISTANCE_ATR=1.0` are imported unchanged from `scanner/config.py` — not one threshold value was altered. A new, non-gating diagnostic field, `extension_from_local_structure_atr` (distance from the recent range's own base/ceiling), is computed for all families but left `DIAGNOSTIC_ONLY` per Phase 6's explicit instruction: no defensible market-structure-derived value exists yet for a new gating threshold, so none was invented.

## 3. Exact files changed

- `strict_candidate_gate/setup_aware_geometry.py` — **new**, additive only
- `scripts/setup_aware_geometry_shadow_diagnostic.py` — **new**, shadow diagnostic runner
- `scripts/gate_replay_diagnostic.py` — **new** (produced during the prior checkpoint, extended here for POST_CONTEXT sampling)
- `tests/test_setup_aware_geometry.py` — **new**, 47 tests

**Zero changes** to `strict_candidate_gate/geometry_adapter.py`, `scanner/trade_geometry.py`, `strict_candidate_gate/post_context_gate.py`, `strict_candidate_gate/gate.py`, `real_proposer_shadow/gate_context_binding.py`, Stage1, any AI/prompt code, or any threshold config file — verified by SHA256 hash tests (`test_legacy_v1_geometry_adapter_source_unchanged`, `test_legacy_trade_geometry_source_unchanged`) matching Phase 0's frozen hashes.

## 4–6. Thresholds and rationale

No new gating threshold was introduced. `MIN_RR`/`MAX_PRICE_DISTANCE_ATR` are the exact same values, applied to a corrected anchor. Per this milestone's own explicit prohibition ("不得因為目前 candidates 大多在 1.9–6.9 ATR 就直接把門檻設成 7"), the chase-risk extension metric is reported but not gated — `DIAGNOSTIC_ONLY`, honestly labeled rather than backed into a number.

## 7. V1/V2 isolation

V1 geometry (`_geometry_from_v1_snapshot`) is untouched and structurally separate - the new module only has a V2/SHADOW-shaped `compute_setup_aware_geometry(family, indicators_1h)` entry point and never touches `decision_snapshot`/V1 code paths. `test_production_gate_paths_use_only_legacy_geometry_adapter` confirms `gate.py`, `post_context_gate.py`, and `gate_context_binding.py` never import the new module.

## 8. Replay counts (Phase 10)

442 real, production, gate-evaluated candidate IDs. 154 (35%) have no matching record in `stage1_v2_candidate_events.jsonl` at all — a lineage gap, classified `NOT_REPLAYABLE` (identity itself unknown, not guessed). Of the remaining 288, 248 were completed before the diagnostic run's time budget was reached (already well past the "at least 200" requirement). **`EXACT_REPLAY` = 0 for all of them** — no historical context snapshot was ever persisted anywhere in this codebase, so a byte-for-byte historical replay is structurally impossible; every completed row is honestly labeled `PARTIAL_REPLAY` (real identity/family/direction, but geometry computed against *current* live market data, not the original moment's data).

## 9. Old/new rejection matrix (248 real candidates, all real, all PARTIAL_REPLAY)

| Old → New | Count |
|---|---:|
| GEOMETRY_NOT_AVAILABLE → GEOMETRY_NOT_AVAILABLE | 204 |
| REJECT → REJECT (unchanged) | 29 |
| PASS → PASS (unchanged) | 6 |
| REJECT → PASS (anchor fix rescues) | 5 |
| PASS → REJECT (anchor fix correctly catches) | 4 |

**This is not "PASS went up."** Flips happen in both directions (5 rescued, 4 newly caught) — consistent with the model now measuring the *right* thing per candidate, not a looser gate. One flip example, `GOOGLUSDT` (BREAKOUT_LONG): old model happened to PASS it because price coincidentally sat near the (wrong) support anchor; new model correctly identifies it as 4.38 ATR beyond the actual breakout level and REJECTs.

**Unexpected, out-of-scope finding, disclosed honestly**: 204/248 (82%) show `GEOMETRY_NOT_AVAILABLE` identically under both old and new models. Since both share the same identical count per family, this is an *upstream* issue (missing/invalid `indicators_1h` fields, or `compute_trade_geometry`'s own ordering assertions failing for real candidates' actual numbers) - **not** something this milestone's anchor-semantics fix touches or introduces. Flagged separately (`task_d5ed58f0`), not investigated further here.

## 10. Family breakdown (of the 44 rows where geometry was available)

| Family | Old PASS/REJECT | New PASS/REJECT |
|---|---|---|
| BREAKOUT_LONG | 4 / 8 | 4 / 8 (individual candidates flipped both ways, net unchanged) |
| BREAKDOWN_SHORT | 0 / 5 | 1 / 4 (net +1 PASS — the anchor fix directly helped this, the largest real family historically) |
| TREND_CONTINUATION_LONG/SHORT | 0 / 2 | 0 / 2 (unchanged, as designed) |
| RELATIVE_STRENGTH_LONG | 3 / 8 | 3 / 8 (unchanged, as designed) |
| RELATIVE_WEAKNESS_SHORT | 3 / 11 | 3 / 11 (unchanged, as designed) |

## 11. Adversarial tests (Phase 12, 10/10)

All 10 required scenarios implemented and passing: healthy breakout near anchor (PASS), extremely extended breakout (REJECT), failed breakout below level (REJECT), healthy breakdown (PASS), overextended breakdown (REJECT), orderly-pullback trend continuation (PASS), parabolic trend continuation (REJECT), excessive-chase relative strength (REJECT), excessive-chase relative weakness (REJECT), legacy pullback setup via the untouched old module (still works). **Confirms the new model is not a blanket-pass for momentum** — extension is still caught.

## 12. Live shadow diagnostic (Phase 14)

Run directly on `binance-cloud-01` (the real production cloud runner) against 248 real gate-evaluated candidates - not synthetic data. Zero production routing changes, zero AI calls, zero orders. Results persisted to `artifacts/setup_aware_geometry_shadow_diagnostic.jsonl` (new, shadow-only artifact - not read by any production code path).

## 13. Full pytest result

**393 passed, 0 failed, 0 skipped** (346 baseline + 47 new). New tests cover all 20 Phase 13 items: family-correct anchors, LONG/SHORT symmetry, RR correctness, chase-metric correctness, legacy-source-hash immutability, shadow-only isolation (2 tests), no-outcome-data/no-AI/no-Stage1/no-BingX/no-execution-eligible structural checks, manifest-untouched check, production-gate-path regression, determinism (parametrized across all 6 families), and fail-closed behavior on malformed/missing/inverted structure (7 parametrized cases).

## 14. Freeze/manifest verification

`verify_manifest_unchanged()`: `True`. `stage1_v2_freeze_manifest.json` SHA256 `1f3ea04b...` — identical to Phase 0. `geometry_adapter.py`/`trade_geometry.py` SHA256 identical to Phase 0, enforced by tests (not just checked once). `is_execution_eligible`: 0 violations across all shadow events.

## 15. Limitations

- Not a true historical replay for any candidate (no historical context snapshots exist to replay against) - honestly labeled `PARTIAL_REPLAY` throughout, never presented as exact.
- 82% `GEOMETRY_NOT_AVAILABLE` rate is a larger, separate, unaddressed issue (flagged, `task_d5ed58f0`).
- `extension_from_local_structure_atr` has no gating threshold - diagnostic only, by design, pending a defensible market-structure-derived value.
- Shadow-only: this milestone does not, and per its own mandate must not, promote the new geometry to production routing.

## 16. Blockers

None. All Phase 15 acceptance criteria met with evidence, not assertion.

---

## Final verdict

**`SETUP_AWARE_GEOMETRY_GATE_M1_PASS`**

PASS means: setup family and geometry semantics are now engineering-aligned, the model remains strict and deterministic, and it stays shadow-only. PASS does **not** mean more trades are good, the AI has edge, the Gate has edge, or that Risk Engine/BingX/live trading is authorized.

Completed. Not promoting to production Gate. Stopping here.
