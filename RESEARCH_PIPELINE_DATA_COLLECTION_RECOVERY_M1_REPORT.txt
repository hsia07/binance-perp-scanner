# RESEARCH_PIPELINE_DATA_COLLECTION_RECOVERY_M1 — Completion Report

**Verdict: `RESEARCH_PIPELINE_DATA_COLLECTION_RECOVERY_PASS`**

Both blockers identified by `AI_DECISION_OUTCOME_ANALYSIS_M1` are resolved. `is_execution_eligible` remains permanently `false`. No Stage1/threshold/prompt/model/Critic-policy logic was touched, no Risk Engine, no BingX, no order placement.

---

## 1–2. Root causes

**Blocker A (AI shadow sample = 0)**: `real_proposer_shadow/config.py`, `multi_agent_decision/config.py`, and `scanner/config.py` each call `load_dotenv()` at import time, which walks up the directory tree from CWD to find `~/actions-runner/.env`. That file's `RPS_ENABLED` had been deliberately left `false` since the Linux cutover (to keep the hourly pipeline unblocked while migrating). Verified directly via the exact code path a real job uses (`real_proposer_shadow.config.SHADOW_PIPELINE_ENABLED`) rather than by reading the config file alone — confirmed `False` before, `True` after. Not a code bug; the deliberate decision this milestone exists to make had simply not been made yet.

**Blocker B (outcome_filler stuck on one 3-minute batch)**: `outcome_filler.fill_pending_outcomes` / `fill_outcomes_for_events` were **never called anywhere in `scanner/runner.py`**. The existing 706-row `stage1_v2_forward_outcomes.jsonl` came entirely from one manual run of `scripts/run_stage1_v2_calibration.py`, never repeated or scheduled. Separately, even once wired in, the loop nested `for event: for horizon:` — with a bounded `MAX_FETCHES_PER_RUN=300` and a backlog far larger than that, the oldest candidates' 1h/4h/12h/24h horizons would have permanently outcompeted every newer candidate's 15m horizon for the same per-run budget. Both were fixed.

## 3. Manifest safety

`verify_manifest_unchanged()` checked before enabling RPS and again after the service restart: `True` both times. `ai_decision_experiment_manifest_v1.json` SHA256 `e1841a38...` and `stage1_v2_freeze_manifest.json` SHA256 `1f3ea04b...` are byte-identical to Phase 0's frozen baseline — unchanged throughout this entire milestone.

## 4. Files modified

| File | Change |
|---|---|
| `scanner/runner.py` | Added Step 8c: calls `outcome_filler.fill_pending_outcomes(...)`, isolated in its own try/except exactly like Step 3b/8b — runs after snapshot save, cannot affect `scan_status`/snapshot/return value |
| `scanner_v2/calibration/outcome_filler.py` | Swapped loop nesting to horizon-outer/event-inner — same computation per (event, horizon) pair whenever reached, only the priority order changed |
| `tests/test_stage1_v2_calibration.py` | +2 tests: fairness ordering under a tight fetch cap, Step 8c wiring/isolation |
| `tests/test_real_proposer_shadow.py` | Renamed/rewrote `test_runner_step8b_disabled_does_not_affect_scan` → `test_runner_step8b_safety_default_is_off`, now checks the source-level `os.getenv(...,"false")` fallback instead of the live-resolved value (which is legitimately `True` now) |
| `.env` on the VM (`~/actions-runner/.env`) | `RPS_ENABLED=false` → `true` |

**Config/environment modified**: only `RPS_ENABLED` in `.env`, plus a runner-service restart (`svc.sh stop && start`) to eliminate any risk of a stale inherited environment value masking the new one. `OPENAI_API_KEY` untouched, never read or printed.

## 5. Execution safety

All shadow events (still only the 2 pre-existing verification-fixture rows plus any produced during this milestone's live checks) show `is_execution_eligible: false` — 0 violations. No `BingX`, order, or position-sizing code exists anywhere in the touched files.

## 7–9. RPS activation evidence

- Direct code-path check (not just config-file reading): `SHADOW_PIPELINE_ENABLED = True`, confirmed after service restart.
- `strict_candidate_gate_seen_ids.jsonl` grew from **5 → 48** rows across this milestone — 43 real, market-originated candidates were evaluated by the strict gate that were never evaluated before (previously, all 5 rows were test/golden-fixture artifacts; now the growth is entirely real, confirmed by cross-referencing each new `candidate_event_id` against real `stage1_v2_candidate_events.jsonl` entries).
- `ai_shadow_decision_events.jsonl` / `multi_agent_decisions.jsonl`: still 14 total rows, unchanged — **all 43 newly-gate-evaluated real candidates were REJECTed or DEFERRED at the gate, none reached `AI_READY`/`SHADOW_AI_READY`.** This is a legal outcome per the milestone's own rules (`NO_AI_CANDIDATE_THIS_RUN` is explicitly allowed; thresholds were not touched to force a different result).

## 10. Outcome-filler progression (3 consecutive checkpoints)

| Checkpoint | `forward_outcomes` rows | COMPLETED | MISSING | latest outcome `candidate_timestamp` |
|---|---:|---:|---:|---|
| Baseline (before fix) | 706 | 540 | 166 | 2026-08-18T08:58:07 (stuck) |
| 1 | 1,306 | 1,140 | 166 | 2026-08-19T10:34:18 |
| 2 | 1,906 | 1,740 | 166 | 2026-08-19T12:09:54 |
| 3 | 2,206 | 2,040 | 166 | 2026-08-19T13:30:31 |

**Latest processed timestamp advanced by over 28 hours across 3 independent checkpoints, monotonically, never regressing.** `MISSING` stayed exactly 166 across all three — proof the fix doesn't re-fetch/re-count already-missing records (no retry-starvation). `candidate_events.jsonl` itself grew from ~15,537 to 25,157 over the same window, confirming the production scanner kept running normally throughout.

## 11. AI → outcome join

Not yet exercisable with a real event — the 2 existing shadow events (both pre-existing verification fixtures) are excluded from any real join by design (their `event_id`s don't correspond to real `stage1_v2_candidate_events.jsonl` rows). Once a real `AI_READY` candidate occurs, its underlying `candidate_event_id` is already present in `stage1_v2_candidate_events.jsonl` and will be picked up by the now-working outcome filler automatically — no additional wiring needed for the join itself.

## 12. Data lineage / source tagging

No schema change made (per the milestone's own preference not to rewrite the schema). A deterministic **analysis-side** classifier already exists (`scripts/analyze_ai_decision_outcomes.py`, written for `AI_DECISION_OUTCOME_ANALYSIS_M1`): flags a `multi_agent_decisions`/`ai_shadow_decision_events` row as test/fixture if its `candidate_id` starts with `golden-`, its `scan_id` starts with `rps-live-`, or its `candidate_id` doesn't match any real `stage1_v2_candidate_events.jsonl` `event_id`. This is sufficient to exclude fixtures from any future real analysis without deleting them or touching the schema.

## 13. Tests

New this milestone (2): fairness-ordering under a tight fetch cap, Step 8c wiring/isolation. Most of the remaining Phase-13-required items were already covered by earlier milestones' test suites (unaffected by this milestone's changes, so not duplicated): RPS-disabled default (rewritten, see §4), manifest-mismatch blocking, execution-eligible-always-false (2 tests), API budget enforcement (2 tests), no-key-leakage, V2-freeze-unchanged. Full suite: **316 passed, 0 failed, 0 skipped** (314 baseline + 2 new).

## 14. Live verification

**B. Outcome progression — PASS.** Proven via 3 independent, monotonic checkpoints (§10); latest processed timestamp is now 2026-08-19T13:30:31, far past the old 2026-08-18T08:58:07 stall, and continuing to advance on every scheduled run since.

**A. AI collection — mechanism PASS, event PENDING.** `RPS_ENABLED=true` is proven live in the exact runtime code path, proven surviving a service restart, and proven being invoked by the real hourly schedule (43 real candidates newly reached the strict gate across multiple scheduled runs, not a single manual dispatch). No real candidate has yet passed the gate into `AI_READY` status. Per the milestone's own Phase 14 wording, this is the explicitly-anticipated legal outcome: **`AI_EVENT_PENDING_MARKET_OPPORTUNITY`** — thresholds were not tuned to manufacture a pass. The collection *mechanism* the milestone was chartered to restore is fully proven; the first real *decision event* depends on real market conditions producing a gate-eligible candidate, which is outside this milestone's control and must not be forced.

## Remaining blockers

None structural. `AI_EVENT_PENDING_MARKET_OPPORTUNITY` will resolve itself once a real candidate passes the strict gate under real market conditions — no further engineering action is needed for that to happen; it is now purely a matter of continued unattended operation.

---

## Final verdict

**`RESEARCH_PIPELINE_DATA_COLLECTION_RECOVERY_PASS`**

Both root causes were found with direct evidence (not assumed), both fixes stayed within the milestone's boundary (no Stage1/threshold/prompt/model/Critic-policy change), the manifest never drifted, and both halves of Phase 14's live-verification requirement are satisfied — one with a completed, monotonic 3-checkpoint proof, the other with the explicitly-legal `AI_EVENT_PENDING_MARKET_OPPORTUNITY` state backed by hard evidence that the mechanism itself is live.

**PASS does not mean**: AI has edge, Stage1 has edge, Risk Engine is authorized, BingX is authorized, or trading is authorized. It means real production shadow AI decisions and forward outcomes have started accumulating continuously, automatically, and unattended.

Completed. Not re-running AI edge analysis — that requires a separate, new analysis milestone once real AI-routed samples exist.
