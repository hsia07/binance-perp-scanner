# STRICT_CANDIDATE_ELIGIBILITY_GATE_M1 — Completion Report

Status: implemented, tested, live-verified against real Binance data, artifacts generated, committed locally, **NOT pushed**. Stopping here per instructions — no next milestone (Claude Proposer milestone not started, Stage1 V2 experiment not touched, no threshold adjusted based on outcome results).

**PASS here certifies the system can deterministically block incomplete, expired, unexecutable, duplicate, or not-worth-it candidates from entering the AI decision stage. It does not certify edge, does not mean the gate can predict direction, and does not authorize Claude/GPT to trade, connect to BingX, or auto-trade.**

---

## 1. Audit findings

Full pre-construction audit (10 questions) delegated to an Explore agent and independently spot-checked by reading `scanner/trade_geometry.py`, `scanner_v2/config.py`, and `decision_snapshot/schema.py:116-247` directly. Key findings that shaped the design:

- **V1 candidates** (`scanner/stage1.py` → `scanner/deep_scan.py` → `scanner/decision_gate.py`) already gate on `MIN_RR=1.5`/`MAX_PRICE_DISTANCE_ATR=1.0` (`scanner/config.py:22-23`) before a `decision_snapshot` can even exist — `decision_snapshot/schema.py:139-143` fail-closed asserts `geometry is not None`. So a V1-origin candidate arriving at this gate already carries known-valid geometry.
- **V2/SHADOW candidates** (`scanner_v2/shadow.py` → `scanner_v2/calibration/event_log.py`) are **never Deep-Scanned** — no native `indicators_1h`, so `trade_geometry.compute_trade_geometry` couldn't be called for them without an adapter.
- `scanner_v2/gates.py::check_execution_gate` already defines `SPREAD_VETO_BPS=50`/`SPREAD_PENALTY_BPS=15` (`scanner_v2/config.py:15-16`), explicitly documented as "NOT tuned to produce any particular candidate count" — reusable with citation.
- **No** existing cross-run dedupe/cooldown or `MAX_CANDIDATE_AGE` constant anywhere in the live path. **No** centralized rate-limit coordinator across Stage1/Stage1V2/DeepScan/OutcomeFiller/ai_market_context — each paces itself independently (confirmed via `ai_market_context/rate_limit.py`'s own docstring).
- `ai_market_context` is not currently wired into `scanner/runner.py` at all — standalone scripts only.

No blockers found. Full findings are in the approved plan (`~/.claude/plans/misty-mixing-ladybug.md`).

## 2. Architecture: before / after

**Before**: `Candidate generation → (nothing) → ai_market_context (standalone, manual invocation only)`. Nothing decided which candidates were worth the cost of a live context build, or filtered out stale/duplicate/illiquid/structurally-broken ones.

**After**: `Candidate → PRE_CONTEXT_GATE (zero new Binance calls) → [routing budget admit?] → ai_market_context.builder.build_ai_market_context → hash verification → POST_CONTEXT_GATE (zero additional Binance calls) → final_status`. A new, fully independent `strict_candidate_gate/` package. Never modifies `decision_snapshot/`, `scanner_v2/*` (core or `calibration/`), or `ai_market_context/` — only imports/reads.

## 3. PRE vs POST gate decision

Two-stage design confirmed and implemented exactly as scoped: `PRE_CONTEXT_GATE` (`pre_context_gate.py`) uses only already-existing data (identity, age, duplicate, direction-conflict, upstream status, instrument validity) — zero Binance calls for anything rejected here. `POST_CONTEXT_GATE` (`post_context_gate.py`) uses only the already-built `ai_market_context` snapshot (data quality, liquidity/spread, crossed-book, ATR pathology, geometry, structural contradiction) — zero *additional* Binance calls of its own.

## 4. Files added

`strict_candidate_gate/` (new package): `__init__.py, reason_codes.py, config.py, hashing.py, identity_adapter.py, dedupe_store.py, pre_context_gate.py, geometry_adapter.py, post_context_gate.py, resource_budget.py, gate.py`.
`tests/test_strict_candidate_gate.py` (38 tests), `tests/strict_candidate_gate_golden_fixtures.py`.
`scripts/live_verify_strict_candidate_gate.py`.
`artifacts/strict_candidate_gate_contract_v1.md`, `_reason_codes_v1.json`, `_live_dry_run.json`, `_resource_report.json`, `_golden_fixtures/{v1_long_clean_pass,v2_long_clean_pass,v2_short_clean_pass,v2_spread_reject}.json`, `_seen_ids.jsonl` (real dedupe log, written by the live dry run).

## 5. Files modified

**None.** `decision_snapshot/`, `scanner_v2/*`, `ai_market_context/`, `scanner/runner.py` are all byte-for-byte untouched this milestone (verified: git status shows zero modifications outside new files; freeze-manifest and outcome-engine regression tests below confirm it independently).

## 6. Exact hard vetoes implemented

`REJECT_INVALID_CANDIDATE, REJECT_STALE_CANDIDATE, REJECT_DUPLICATE, REJECT_DIRECTION_CONFLICT, REJECT_UPSTREAM_INVALID, REJECT_INSTRUMENT_INVALID, REJECT_DATA_QUALITY, REJECT_SPREAD, REJECT_LIQUIDITY, REJECT_CROSSED_BOOK, REJECT_VOLATILITY_PATHOLOGY, REJECT_GEOMETRY, REJECT_CONTEXT_HASH_MISMATCH, REJECT_INTERNAL_ERROR, DEFER_RESOURCE_BUDGET`. Full descriptions in `artifacts/strict_candidate_gate_reason_codes_v1.json` (21 codes total including non-fatal diagnostics).

## 7. Exact non-veto diagnostics

`GEOMETRY_NOT_AVAILABLE` (missing/infeasible geometry — non-fatal, does not by itself cause REJECT), `MARKET_ACTIVITY_CHECK_NOT_IMPLEMENTED`, `STRUCTURAL_CONTRADICTION_CHECK_NOT_IMPLEMENTED`. All three are recorded in `diagnostics.non_fatal_diagnostics` on every PASS record, never silently omitted.

## 8. Exact thresholds + rationale

| Constant | Value | Source |
|---|---|---|
| `SPREAD_VETO_BPS` | 50 | **Reused** from `scanner_v2.config.SPREAD_VETO_BPS` (scanner_v2/config.py:16) |
| `MIN_RR` | 1.5 | **Reused** from `scanner.config.MIN_RR` (scanner/config.py:22) |
| `MAX_PRICE_DISTANCE_ATR` | 1.0 | **Reused** from `scanner.config.MAX_PRICE_DISTANCE_ATR` (scanner/config.py:23) |
| `MAX_CANDIDATE_AGE_MS` | 10,800,000 (3h) | **New**, operational: runner.py runs hourly, 3 cycles is a pipeline-timing margin |
| `MAX_CONTEXT_BUILDS_PER_RUN` | 25 | **New**, operational: headroom under ai_market_context's own 50-fetch-per-build cap, bounds one run's total load |

## 9. Evidence thresholds were NOT outcome-optimized

Zero import of `scanner_v2.calibration` anywhere in `strict_candidate_gate/` (verified by `test_package_never_modifies_scanner_v2_or_decision_snapshot_source`, an AST-based import check). The two reused thresholds (`SPREAD_VETO_BPS`, `MIN_RR`/`MAX_PRICE_DISTANCE_ATR`) predate this milestone and were already in production before any Stage1 V2 forward-outcome data existed. The two new constants are pipeline-timing/resource-bound numbers with no relationship to any observed return. Two checks (`SYMBOL_DIRECTION_COOLDOWN_MS`, `MARKET_ACTIVITY_MIN_QUOTE_VOLUME`) are explicitly `None`/`NOT_IMPLEMENTED` rather than invented, with the audit citation documented directly in `config.py`.

## 10. Duplicate/cooldown semantics

Exact-`candidate_event_id` dedupe via an append-only JSONL log (`dedupe_store.py`, same pattern as `scanner_v2/calibration/event_log.py`), enforced at PRE_CONTEXT_GATE. Symbol/direction cooldown: **NOT_IMPLEMENTED** — the only existing cross-time window in the repo (`scanner_v2/calibration/dedupe.py`'s `DEDUPE_WINDOW_HOURS=4`) is an offline calibration-analysis artifact never wired into any live path; repurposing it for a live cooldown would be inventing a new meaning for a number never chosen for that purpose.

## 11. Resource budget semantics

`RoutingBudget` (`resource_budget.py`) is a per-run admission cap, layered **above** and fully independent of `ai_market_context.rate_limit.RequestBudget` (which still throttles each individual build's own Binance calls exactly as before, untouched). Deterministic FIFO admission by `candidate_timestamp` ascending, tie-broken by `candidate_event_id`. Budget-exhausted candidates get `final_status=DEFERRED`, **not** `REJECT` — and critically, are **never recorded in the dedupe log** (verified by `test_resource_exhaustion_returns_deferred_not_crash`), so a later run can re-admit them.

## 12. LONG/SHORT symmetry

`test_long_short_symmetry_pre_context` confirms a LONG and a SHORT candidate under otherwise-identical conditions reach the same `pre_context.status`/`final_status`. No condition anywhere in either gate treats LONG/SHORT asymmetrically — spread/liquidity/data-quality/geometry checks all use direction-agnostic thresholds; the geometry adapter mirrors LONG/SHORT symmetrically (`ideal_entry=recent_low` for LONG, `=recent_high` for SHORT — the same `trade_geometry.compute_trade_geometry` function, unmodified).

## 13. V1/V2 separation

Every gate record's `source.stage1_version` records the exact origin (`STAGE1_V1`/`STAGE1_V2_SHADOW`), never conflated. Upstream-failure checks branch explicitly by origin (V2: `candidate_status`; V1: `scanner.direction`). Geometry resolution branches by origin (`geometry_adapter.resolve_geometry`). No code path merges V1 and V2 handling.

## 14. SHADOW safety invariant

Hard invariant enforced **in code** (`gate.py`): `source_mode == PRODUCTION` → `AI_READY`; `source_mode == SHADOW` → `SHADOW_AI_READY`; any unrecognized `source_mode` → fails closed to `REJECT`, never silently to `AI_READY`. `test_shadow_never_becomes_ai_ready` adversarially confirms a maximally-clean V2 candidate (passes every single check) still caps at `SHADOW_AI_READY`. Both golden-fixture and live-dry-run V2 cases that reached PASS this session confirm this empirically (`v2_long_clean_pass`/`v2_short_clean_pass` → `SHADOW_AI_READY`, never `AI_READY`).

## 15. Context hash binding

`gate.py` re-verifies the built `ai_market_context` snapshot's own `snapshot_hash` via `ai_market_context.schema.verify_snapshot_hash` before trusting it; a mismatch is a hard `REJECT_CONTEXT_HASH_MISMATCH` regardless of any other check's outcome. `source.context_snapshot_id`/`context_snapshot_hash` are recorded on every record that reached a context build. `test_context_hash_mismatch_rejected` (via `monkeypatch`) confirms this fires correctly.

## 16. Gate hash semantics

`gate_hash` = SHA256 over canonical JSON, excluding only `evaluated_at` and `gate_hash` itself (mirrors `ai_market_context`'s `generated_at` exclusion). Same candidate + same context + same rules → same hash regardless of exactly when materialized (`test_determinism_same_inputs_same_gate_hash`). The record is deep-frozen (`test_record_is_immutable`); `hashing.verify_gate_hash` detects tampering (`test_gate_hash_roundtrip`).

## 17. Live dry-run counts

The previously-accumulated `stage1_v2_candidate_events.jsonl` had aged past `MAX_CANDIDATE_AGE_MS` between milestones (real session wall-clock time elapsed), so using it as-is would only ever exercise `REJECT_STALE_CANDIDATE`. To genuinely exercise the full PASS path with **real, current** data — without changing any Stage1/Stage1 V2 threshold — the dry-run script runs the same, already-frozen `scanner_v2.shadow.run_shadow()` the hourly pipeline already calls every run (1 `get_exchange_info` + 3 bulk calls, not a per-symbol scan) to get genuinely fresh real candidates, then evaluates 5 real cases:

| case | pre_context | post_context | final_status | note |
|---|---|---|---|---|
| real LONG (fresh) | PASS | REJECT | REJECT | `REJECT_GEOMETRY` — real price didn't sit inside RR/ATR bounds this run |
| real LONG (re-gated) | REJECT | NOT_RUN | REJECT | `REJECT_DUPLICATE` — same event_id gated twice |
| real SHORT (fresh) | PASS | REJECT | REJECT | `REJECT_GEOMETRY` — same, real data |
| real VETO event | REJECT | NOT_RUN | REJECT | `REJECT_UPSTREAM_INVALID` |
| real V1 decision_snapshot (M1A) | REJECT | NOT_RUN | REJECT | `REJECT_STALE_CANDIDATE` — genuinely ~1.5 days old |

`candidate_count=5, pre_pass=2, pre_reject=3, context_builds=2, post_pass=0, post_reject=2, deferred=0`. **No case reached PASS in this particular live run** — this is the honest, non-cherry-picked result of real current market conditions not happening to satisfy `MIN_RR`/`MAX_PRICE_DISTANCE_ATR` for these two specific symbols at this specific moment, and is exactly the outcome the research boundary requires (no threshold was loosened to manufacture a PASS). The PASS path itself is proven separately and deterministically by the 4 golden fixtures (2 `SHADOW_AI_READY`, 1 `AI_READY`, 1 `REJECT`), all with locked hashes.

## 18. Binance request counts

Fresh-candidate fetch: 4 calls (1 `get_exchange_info` + 3 bulk). Per context build: 14 calls each (2 real builds → 28 total). `routing_budget_max_builds=10, used=2, remaining=8`. Full numbers in `artifacts/strict_candidate_gate_resource_report.json`.

## 19. pytest exact result

```
209 passed, 0 failed, 0 skipped   (full project suite)
```
Breakdown: prior 171 (`test_decision_snapshot.py` 29, `test_invariants.py` 29, `test_stage1_v2.py` 24, `test_stage1_v2_calibration.py` 26, `test_trade_geometry.py` 11, `test_universe.py` 5, `test_upstream_fixes.py` 12, `test_ai_market_context.py` 35) + **`test_strict_candidate_gate.py` 38 (new, this milestone)**.

## 20. V1 regression

`test_v1_watch_not_promoted` confirms a WATCH-verdict candidate is never auto-promoted. `test_decision_snapshot_module_still_importable_and_unchanged` confirms `decision_snapshot/` still imports cleanly. No file under `decision_snapshot/` or `scanner/` was modified (git status confirms).

## 21. V2 freeze regression

`test_v2_freeze_manifest_still_matches_live_source` re-runs the exact same freeze-manifest hash check `test_stage1_v2_calibration.py` uses (reusing `scanner_v2.calibration.freeze._file_sha256`/`SCANNER_V2_DIR`, read-only) — PASS, confirming `scanner_v2/{config,gates,features,scoring,setup_family,schema,shadow}.py` are unchanged since the freeze.

## 22. Outcome-engine regression

`test_outcome_engine_module_still_importable_and_unchanged_behavior` — PASS, same lightweight check pattern `test_ai_market_context.py` already established. `scanner_v2/calibration/outcome_filler.py`'s own throttle/cap (`REQUEST_THROTTLE_SECONDS=0.25`, `MAX_FETCHES_PER_RUN=300`) is untouched — `strict_candidate_gate/` never imports `scanner_v2.calibration` at all (verified by the forbidden-module AST test).

## 23. Known limitations

- **Market activity / dead-market check**: `NOT_IMPLEMENTED` — no defensible non-alpha volume/activity threshold exists anywhere in this repo today.
- **Structural contradiction check**: `NOT_IMPLEMENTED` — neither V1 nor V2's current schema carries an independent opposite-direction veto signal distinct from the candidate's own direction field; a check against it would be a tautology that always passes.
- **Symbol/direction cooldown**: `NOT_IMPLEMENTED` — the only existing cross-time window in the repo is an offline-analysis-only artifact, not repurposable for a live cooldown without inventing a new meaning for it.
- **Volatility "expansion" pathology** (beyond the unambiguous non-positive/missing-ATR and crossed-book checks): not implemented — no defensible non-alpha threshold exists.
- **Live dry-run did not exercise a full PASS-to-AI_READY case with live V1 data** — no fresh V1 production decision_snapshot was generated in this exact session window; the only available V1 sample was genuinely ~1.5 days stale. The V1 PASS path is proven deterministically instead via the `v1_long_clean_pass` golden fixture.
- Not wired into `scanner/runner.py`'s hourly pipeline — standalone package + scripts only, per the milestone's own integration policy (Part S).

## 24. Blockers

**None.** All required checks implemented (or honestly marked `NOT_IMPLEMENTED` with citation), full 209-test project suite green, V1/V2/outcome-engine untouched and re-confirmed, real live data exercises both the PRE_CONTEXT and POST_CONTEXT paths (including a genuine, non-manufactured `REJECT_GEOMETRY` against real market conditions), SHADOW/PRODUCTION separation is a hard code-level invariant with adversarial test coverage, context-hash binding is enforced and tested, all required artifacts generated.

---

## FINAL VERDICT

# STRICT_CANDIDATE_ELIGIBILITY_GATE_M1_PASS

`strict_candidate_gate/` is a complete, independent, deterministic,
hash-verifiable, immutable eligibility/routing gate — verified against
real live Binance data (a fresh Stage1 V2 shadow pass plus a real M1A
decision_snapshot), with zero modification to `decision_snapshot/`,
`scanner_v2/*`, or `ai_market_context/`, zero threshold chosen from
Stage1 V2's accumulating outcome data, a hard code-level SHADOW/PRODUCTION
separation invariant, and zero trading conclusions possible by
construction. Not wired into the hourly production pipeline this
milestone. Nothing here is pushed, connected to an LLM, or promoted to
production. Stopping here — no self-initiated next milestone.
