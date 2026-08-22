# MULTI_HORIZON_OUTCOME_SCHEDULER_RECOVERY_M1 — Completion Report

**Verdict: `MULTI_HORIZON_OUTCOME_SCHEDULER_RECOVERY_PASS`**

Forward outcomes across all 5 frozen horizons (15m/1h/4h/12h/24h) are now being collected continuously and fairly, proven with real production data across 3 independent scheduled runs. No Stage1/candidate-generation/Gate/AI/threshold/cost-model/horizon-definition/return-formula code was touched. `is_execution_eligible` remains permanently false.

---

## 1. Root cause (proven mathematically, not just observed)

`fill_outcomes_for_events`'s `fetches_used` was a single counter shared across the entire run, spanning all 5 horizons in its horizon-outer loop. The mature, unfilled 15m backlog (23,884 rows at Phase 0) structurally exceeds `MAX_FETCHES_PER_RUN=300` on every run — checkpoint deltas showed the 15m arrival rate (~11,100/day estimated) exceeding the fill rate (~6,900/day at the old, single-horizon-only rate). Given that, the shared counter is guaranteed to hit its cap while still processing 15m, and for the rest of that same run every subsequent `(event, 1h/4h/12h/24h)` pair immediately fails the same already-exhausted budget check — deterministic, permanent starvation of every horizon longer than 15m, independent of luck or timing.

## 2–4. New scheduler design

Each horizon now gets its own independent sub-budget, `MAX_FETCHES_PER_HORIZON_PER_RUN` (default `MAX_FETCHES_PER_RUN // 5` = 60), while the pre-existing `MAX_FETCHES_PER_RUN=300` remains a hard global ceiling — **not raised**, only redistributed. Ordering stays fixed and deterministic (shortest horizon first, oldest candidate first within a horizon); the scheduler never inspects a computed return, candidate score, or gate/AI decision when selecting what to process (verified structurally in tests, not just by convention). `NOT_YET_MATURE` pairs never consume budget at any horizon. `MISSING` pairs are recorded once and never re-selected.

## 5. Fairness invariant tests (15/15, all passing)

New file `tests/test_multi_horizon_outcome_scheduler.py`: huge-15m-backlog-cannot-starve-1h, huge-15m/1h-backlog-cannot-starve-4h, 12h/24h eventually receive capacity, total fetches never exceed global budget, immature outcomes consume zero fetches, MISSING doesn't permanently block the queue, no duplicate outcome ever written, existing completed outcomes remain immutable, scheduling is deterministic, scheduler never inspects a computed outcome before selecting, LONG/SHORT treated symmetrically, candidate score never affects priority, Gate/AI decision code is structurally absent from this module, rejected/vetoed candidates retain outcome eligibility.

## 6. Real backlog accounting (Phase 0, read-only, no fetches)

New `outcome_filler.compute_backlog_by_horizon` — real counts, not inferred from output-file row counts:

| Horizon | mature_unprocessed | not_yet_mature | already_filled |
|---|---:|---:|---:|
| 15m | 23,884 | 0 | 13,306 |
| 1h | 36,772 | 418 | 0 |
| 4h | 35,146 | 2,044 | 0 |
| 12h | 31,264 | 5,926 | 0 |
| 24h | 24,737 | 12,453 | 0 |

The mature backlog for every horizon was already large before this milestone touched anything — 1h alone had 36,772 real, mature, never-processed candidates waiting.

## 7. Shadow/dry-run (10 simulated runs, zero fetches, zero writes)

New `scripts/dry_run_outcome_scheduler.py`, run against the real production candidate snapshot: **all 10 simulated runs selected exactly 60/horizon (300 total)**, and the script's own pass/fail check confirmed every horizon received bounded progress whenever it had mature backlog, on every single simulated run.

## 8–9. Production activation and live proof

Deployed at commit `c1e18f2`. Manifest verified unchanged both before and after activation. **Live proof, all from real production runs, no synthetic/manufactured events**:

| | Before (Phase 0) | After 3 checkpoints |
|---|---:|---:|
| 15m COMPLETED | 13,140 | 13,380 |
| 1h COMPLETED | 0 | **240** |
| 4h COMPLETED | 0 | **240** |
| 12h COMPLETED | 0 | **240** |
| 24h COMPLETED | 0 | **240** |

15m>0, 1h>0, 4h>0, 12h>0, and 24h>0 all satisfied by real data.

## 10. Continuous progress (3 observed runs)

| Run | Trigger | 15m Δ | 1h Δ | 4h Δ | 12h Δ | 24h Δ | fetches used |
|---|---|---:|---:|---:|---:|---:|---:|
| 1 | manual diagnostic invocation (real Binance calls) | +60 | +60 | +60 | +60 | +60 | 300 |
| 2 | 2 real scheduled runs (bundled, not individually observed) | +120 | +120 | +120 | +120 | +120 | 600 |
| 3 | 1 real scheduled run (clean, individually confirmed) | +60 | +60 | +60 | +60 | +60 | 300 |

No horizon showed zero progress in any observed run. **No structural starvation in any run.**

One operational note, disclosed for transparency: run 1 above was a manual diagnostic invocation I ran via SSH to debug why data appeared frozen, executed close in time to a real scheduled job. Both write to the same append-only file; I verified afterward that the file had zero malformed/corrupted lines and the counts reconcile exactly, so no data was lost or duplicated, but concurrent writers to the same unlocked JSONL file remain a known, pre-existing risk (see §11/limitations) that this milestone did not introduce and was not chartered to fix.

## 11. Regression / safety

- Full suite: **331 passed, 0 failed, 0 skipped** (316 baseline + 15 new)
- `verify_manifest_unchanged()`: `True`; `stage1_v2_freeze_manifest.json` SHA256 `1f3ea04b...` unchanged
- `RPS_ENABLED`/`SHADOW_PIPELINE_ENABLED`: unchanged (`True`, as left by `RESEARCH_PIPELINE_DATA_COLLECTION_RECOVERY_M1`)
- `is_execution_eligible`: 0 violations across all shadow events
- No Binance rate-limit (418) incident in any recent worker log (an initial broad grep flagged UUID substrings coincidentally containing "418" - re-checked with a tighter pattern requiring real HTTP-418 context; genuinely clean)
- No API key leak in any tracked file or diagnostic log
- All 10 persistent symlinks intact and correctly targeted throughout

## Files modified

- `scanner_v2/calibration/outcome_filler.py` — per-horizon quota scheduling, `compute_backlog_by_horizon`
- `scripts/dry_run_outcome_scheduler.py` — new, read-only shadow simulator
- `tests/test_multi_horizon_outcome_scheduler.py` — new, 15 fairness tests

No changes to `scanner/runner.py` (Step 8c's call site was already correct from the prior milestone), Stage1, Strict Gate, AI/prompt/model code, cost model, horizon definitions, or the return formula.

## Remaining limitations

- At current arrival rates, the *total* backlog across all horizons is far larger than what 300 fetches/run can clear quickly - fairness is proven, not speed. Full backlog convergence will take an extended period; this was explicitly out of scope ("choose based on correctness and simplicity, not outcome performance").
- Concurrent-writer risk on the shared append-only JSONL files remains unaddressed structurally (pre-existing, noted in earlier milestones' reports too) - this milestone's own diagnostic session came close to demonstrating it live; no corruption occurred, but it was not proactively re-architected here as that was out of scope.

---

## Final verdict

**`MULTI_HORIZON_OUTCOME_SCHEDULER_RECOVERY_PASS`**

PASS means only: forward outcomes across all 5 frozen horizons are now being collected continuously and fairly, on real production data, with no structural starvation. It does not mean the strategy has edge, the AI has edge, a Risk Engine is approved, or live trading is approved.

Complete. Stopping here.
