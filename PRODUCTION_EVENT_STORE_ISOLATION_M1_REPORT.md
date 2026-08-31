# PRODUCTION_EVENT_STORE_ISOLATION_M1 — Completion Report

**Interim status — Phases 0–10, 12 complete and deployed; Phase 11 (3-natural-run live proof) still pending real elapsed time.**

This report documents everything through deployment and a live negative-contamination proof. It does **not** yet declare a final `PASS`/`BLOCKED` verdict, because the milestone's own acceptance criteria requires observing 3 natural scheduled runs with real gate evaluations, 0 new orphans, and 100% exact lineage — which cannot happen inside one sitting. See "Final verdict" at the end for the honest, current state.

---

## Phase 0 — Freeze

| Item | Value |
|---|---:|
| origin/main HEAD before this milestone | `84b4777b2ed00851b5f247257bce7364aa801fb6` |
| VM checkout HEAD before this milestone | `84b4777b2ed00851b5f247257bce7364aa801fb6` (identical) |
| `ai_decision_experiment_manifest_v1.json` hash | `e1841a38c8880bb96128b65536ae8a6d2d5684f41979063240469d3ab8563d67` (unchanged from all prior milestones' freeze) |
| `stage1_v2_freeze_manifest.json` hash | `1f3ea04b1c8ce37655cf938c78a31c18246c74031c06990e9c5e77713c88cb49` (unchanged) |
| Historical unresolved orphans (from ORPHAN_GATE_WRITER_FORENSICS_M1) | 165 — kept as an independent, untouched count throughout this milestone |

**Production persistent store inventory** (all under `~/persistent-artifacts/` on the VM, individually symlinked into `artifacts/`):

| Store | Owner:group | Size (real file, not symlink) | Lines | Schema/version at freeze |
|---|---|---:|---:|---|
| `strict_candidate_gate_seen_ids.jsonl` | github-runner:github-runner | — | 542 | 3-field row (pre-this-milestone) |
| `stage1_v2_candidate_events.jsonl` | github-runner:github-runner | — | 145,304 | `scanner_v2.calibration.event_log` schema |
| `ai_shadow_decision_events.jsonl` | github-runner:github-runner | — | 6 (2 known `rps-live-*` fixtures + 4 real events accumulated naturally between 2026-08-24 and 2026-08-29 — noted for completeness, out of scope for this milestone) | `real_proposer_shadow` `rps_manifest_*` |
| `stage1_v2_forward_outcomes.jsonl`, `stage1_v2_baseline_outcomes.jsonl`, `multi_agent_decisions.jsonl`, `stage1_v2_counterfactual_outcomes.jsonl`, `decision_snapshots/` | github-runner:github-runner | — | (not individually re-audited this milestone — no writer to any of these was touched) | unchanged |

(`stat` on the symlink path itself reports the symlink target string's length, not the real file's size — sha256/line-count, which follow the symlink transparently, are the meaningful figures and are what's reported above.)

## Phase 1 — Complete writer matrix

| Store | Production runner (Step 3b/8b) | Scheduled workflow | workflow_dispatch | Tests (CI) | Diagnostics | Replay | live_verify | Fixture generator | GMGN |
|---|---|---|---|---|---|---|---|---|---|
| `strict_candidate_gate_seen_ids.jsonl` | **AUTHORIZED** (new: `source_component="scanner_v2_shadow_step8b"`) | same process as runner | same process as runner | ISOLATED_STORE (own `_fresh_dedupe_path()`/`_enable()` redirect) | ISOLATED_STORE (`throwaway_dedupe*`) | ISOLATED_STORE | **FORBIDDEN** (fixed this milestone — was UNKNOWN/hazard before) | ISOLATED_STORE | FORBIDDEN (no import path exists at all - confirmed by code read) |
| `stage1_v2_candidate_events.jsonl` | AUTHORIZED (`scanner/runner.py` Step 3b, unchanged) | same | same | READ_ONLY (tests never append) | READ_ONLY | READ_ONLY | READ_ONLY (script never writes here by design) | n/a | FORBIDDEN |
| `ai_shadow_decision_events.jsonl` | AUTHORIZED (`real_proposer_shadow/event_log.py::append_shadow_event`, unchanged this milestone) | same | same | ISOLATED_STORE (`EVENT_LOG_PATH` monkeypatched in `_enable()`) | n/a | n/a | ISOLATED (own `EVENT_LOG_PATH` override, pre-existing) | n/a | FORBIDDEN |

No cell was left `UNKNOWN` — every writer was traced to source this milestone (continuing ORPHAN_GATE_WRITER_FORENSICS_M1's Phase 1 inventory, now closed out for the gate store specifically).

## Phase 2 — Single authorized writer policy

Implemented for `strict_candidate_gate_seen_ids.jsonl`: [strict_candidate_gate/store_guard.py](strict_candidate_gate/store_guard.py) defines `AUTHORIZED_PRODUCTION_WRITERS = frozenset({"scanner_v2_shadow_step8b"})`. Any write whose target resolves (via `os.path.realpath`) to the canonical path is denied unless `source_component` is in that set. `strict_candidate_gate/gate.py::evaluate_candidate` — which has no automatic production caller today — is deliberately **not** granted a whitelist entry, so it can never write to the real store regardless of who calls it, until a real future production caller explicitly earns its own identity string.

## Phase 3 — Live-verify hazard removed

[scripts/live_verify_strict_candidate_gate.py](scripts/live_verify_strict_candidate_gate.py) no longer sets `dedupe_path = scg_config.DUPLICATE_LOG_PATH`. It now uses its own explicit diagnostic artifact path (`artifacts/live_verify_strict_candidate_gate_dedupe.jsonl`, reset at the start of each run). The `REJECT_DUPLICATE` proof (re-gating the same real candidate a second time) still works, verified live (Phase 12) — it now happens entirely inside the isolated store. [scripts/live_verify_real_proposer_shadow.py](scripts/live_verify_real_proposer_shadow.py) received the same fix (its own isolated `dedupe_path`), since `real_proposer_shadow/pipeline.py::run_shadow_step` had no way to redirect its dedupe path at all before this milestone — both hazards, not just the one explicitly named, are closed.

## Phase 4 — Fail-closed path guard

[strict_candidate_gate/store_guard.py](strict_candidate_gate/store_guard.py): `guard_write(target_path, source_component)` compares `os.path.realpath(target_path)` against a canonical path **frozen at import time** (`CANONICAL_PRODUCTION_GATE_STORE_PATH`, computed once directly from `scanner_config.ARTIFACTS_DIR`). This was a real design pitfall caught during implementation: an early version compared against `strict_candidate_gate.config.DUPLICATE_LOG_PATH` read live at guard-check time — but that's exactly the attribute the existing test suite already monkeypatches to redirect isolated tests, so a test's own redirect would have made its isolated path equal to "canonical" and falsely triggered the guard. Freezing the reference independently, before any monkeypatch runs, fixed this (caught by the test suite itself during development, not shipped).

`raise ProductionStoreWriteDenied(...)` — named per repo convention (not copied verbatim from the spec's example name), consistent with this repo's existing `TransportTimeout`/`TransportRateLimit` exception-naming style.

Verified (Phase 8, items 19–21): a symlink pointing at the canonical file, a relative path, and a path with redundant `..`/`.` segments all still resolve to the same `realpath` and are all denied identically - none bypass the guard.

## Phase 5 — Writer provenance

`strict_candidate_gate/dedupe_store.py::record_gated` now writes, additively, alongside the original 3 fields: `scan_id`, `symbol`, `source_component`, `writer_pid` (`os.getpid()`), `hostname` (`socket.gethostname()`, wrapped in try/except → `None` on failure), `git_commit` (`os.environ.get("GITHUB_SHA")` — GitHub Actions sets this automatically; `None` on a manual run, never fabricated - verified live in Phase 12's actual run), `workflow_run_id` (`os.environ.get("GITHUB_RUN_ID")`, same null-safety), `writer_schema_version="gate_store_writer_v2"`. `candidate_event_id`/`gate_id`/`evaluated_at` values and semantics are byte-for-byte unchanged. Provenance is written to the persisted dedupe-store row only — it is never read by `gate.py`/`gate_context_binding.py`'s decision logic, never enters `gate_hash`'s input (verified: Phase 8 item 15, `test_provenance_does_not_affect_gate_decision`).

## Phase 6 — Candidate/gate transaction invariant

Building on CANDIDATE_LINEAGE_INTEGRITY_M1's persistence-before-routing fix (which only checked "did this run's write step succeed"), `scanner/runner.py` Step 3b now also captures `persisted_event_ids = frozenset(e["event_id"] for e in events)` — the exact set actually written — and Step 8b passes it through `real_proposer_shadow.pipeline.run_shadow_step(..., persisted_candidate_event_ids=persisted_event_ids)` down to `gate_context_binding._may_persist_to_production`. For an authorized production writer, a gate evaluation is only persisted to the canonical store when `identity.candidate_event_id` is confirmed present in that exact set - not merely "the write step didn't raise." For non-production callers (`source_component` not authorized - all tests/diagnostics), this check is bypassed entirely, since they never write to the canonical store in the first place (Phase 4 already denies that) and build candidates in-memory rather than via the real candidate store. New reason code `DEFER_CANDIDATE_NOT_PERSISTED` documents the semantics (added to `strict_candidate_gate/reason_codes.py`, never actually assigned to a gate record's own `final_status` — it only ever governs whether persistence happens, confirmed by `test_missing_candidate_fails_closed_on_persistence_only`: the candidate's own gate verdict is identical whether or not it gets persisted).

## Phase 7 — Concurrency hardening

`.github/workflows/scanner.yml` gained a top-level `concurrency: {group: binance-perp-scanner-production, cancel-in-progress: false}`. Motivation is direct evidence, not speculation: retained runner diagnostic logs (from the ORPHAN_GATE_WRITER_FORENSICS_M1 investigation) showed 29 job-starts less than 30 minutes apart over a ~12-day window, some as close as 8 seconds - consistent with `workflow_dispatch` overlapping the hourly cron. `cancel-in-progress: false` queues a second trigger to run strictly after the first finishes rather than either canceling a legitimate run or letting two processes append to the same JSONL stores concurrently. No file-locking or event-store architecture change was made (out of scope per this milestone's own instruction).

## Phase 8 — Adversarial tests

28 new tests in [tests/test_production_event_store_isolation.py](tests/test_production_event_store_isolation.py), covering all 26 required items (a couple of items were combined with directly-related structural checks). Two genuine bugs were caught and fixed *during* test-writing, not glossed over:
1. The canonical-path-freezing issue described in Phase 4 (a test monkeypatch defeating the guard).
2. A test-design flaw (not a production bug) in the "provenance doesn't affect gate decision" test: re-using the same candidate identity across two calls into the same dedupe store made the second call legitimately hit `REJECT_DUPLICATE`, producing a real (but expected, not spurious) hash difference — fixed by isolating the two calls into separate stores.

Full suite: **441 passed**, 3 pre-existing failures unrelated to this milestone (`test_ai_market_context.py::test_golden_fixture_matches_saved_hash_and_rebuilds_identically` × 3 — confirmed via `git stash` in a prior milestone to fail identically without any of this session's changes).

## Phase 9 — Historical policy

The 165 historical unresolved orphans (164 from CANDIDATE_LINEAGE_INTEGRITY_M1 + the 1 found in that milestone's own post-deploy live proof, forensically investigated but not identified in ORPHAN_GATE_WRITER_FORENSICS_M1) were **not modified, deleted, or backfilled with provenance** — none of this milestone's code touches historical rows; the new invariants (guard + candidate-before-gate check) only affect writes made *after* this deployment. `HISTORICAL_UNRESOLVED_PRE_ISOLATION = 165` is the number to carry forward.

## Phase 10 — Deployment

| Item | Value |
|---|---|
| `ISOLATION_DEPLOYMENT_COMMIT` | `899ba53` |
| Deployment timestamp | 2026-08-31 (pushed to `origin/main`; VM checkout HEAD was still `84b4777` immediately after push, pending its next scheduled `actions/checkout`) |
| Pre-deploy gate | tests PASS (441/444, 3 known-unrelated) ✓; writer matrix has no UNKNOWN ✓; production path guard PASS (28/28 adversarial tests) ✓; live_verify isolated ✓ (see Phase 12); candidate-before-gate invariant PASS (Phase 8 items 8–9) ✓ |

## Phase 11 — Post-deploy live proof (PENDING — honestly incomplete)

**Not yet satisfiable within this session.** The acceptance criterion (≥3 natural scheduled runs with real gate evaluations, each with 0 new orphans and 100% exact lineage) requires multiple hours of real hourly-cron elapsed time after the VM's checkout actually advances past `899ba53` - which had not yet happened as of this report (VM HEAD was still `84b4777` at write time; the next scheduled run picks up the new commit automatically). No manual scan was triggered to force this, per the milestone's own explicit prohibition. This section will need a follow-up check once enough natural runs have accumulated.

## Phase 12 — Negative contamination proof (PASS)

Ran the now-fixed [scripts/live_verify_strict_candidate_gate.py](scripts/live_verify_strict_candidate_gate.py) for real, against the real VM environment (real Binance market data, real gate evaluations, including the intentional `REJECT_DUPLICATE` re-gate case), with the milestone's code staged into the VM's checkout ahead of the next scheduled `actions/checkout` (which will pull identical, already-committed content on its next run — no divergent state introduced).

| Store | Before | After |
|---|---|---|
| `strict_candidate_gate_seen_ids.jsonl` sha256 | `169d94c6...e6b3e` | `169d94c6...e6b3e` — **byte-identical** |
| `strict_candidate_gate_seen_ids.jsonl` line count | 542 | 542 — **unchanged** |
| `stage1_v2_candidate_events.jsonl` sha256 | `c12c6294...5628` | `c12c6294...5628` — **byte-identical** |
| `stage1_v2_candidate_events.jsonl` line count | 145,304 | 145,304 — **unchanged** |

The script's own two real, PASS-reaching gate evaluations (`XMRUSDT`/`TRXUSDT`, both real duplicate-check-relevant candidates) landed instead in the new isolated `artifacts/live_verify_strict_candidate_gate_dedupe.jsonl` (2 rows), each row correctly showing `"source_component": null` (never fabricated - this was a manual SSH run, not a real production writer) and `"hostname": "ubuntu-4gb-hel1-5"`/`"writer_pid": <real pid>` populated. `is_execution_eligible` remained `False` on every row of `ai_shadow_decision_events.jsonl` (6/6). Manifest hashes unchanged (`e1841a38...`, `1f3ea04b...`).

`scripts/live_verify_real_proposer_shadow.py`'s equivalent fix was **not** exercised live this milestone (it requires real OpenAI API spend) - its correctness rests on (a) an identical code pattern to the just-proven `live_verify_strict_candidate_gate.py` fix, and (b) the same `store_guard` mechanism already proven live above and unit-tested 28 ways. This is disclosed as a narrower proof than the ideal, not hidden.

## Phase 13 — Historical unresolved policy (restated)

`HISTORICAL_UNRESOLVED_PRE_ISOLATION = 165`. No fuzzy reconciliation, no ID recomputation, no deletion — this milestone made no historical-data-modifying change of any kind.

---

## Final verdict

**Not yet `PRODUCTION_EVENT_STORE_ISOLATION_M1_PASS`.** Every phase through deployment (0–10) and the negative-contamination proof (12) is complete and genuinely verified — not merely "code review says it should work." The one remaining, honestly-reported gap is Phase 11: 3 natural post-deploy scheduled runs with real gate evaluations, 0 new orphans, 100% exact lineage. That requires real elapsed time this session cannot manufacture, and this milestone's own rules forbid manually triggering a scan to force it.

**What this report does NOT claim, per the milestone's own explicit constraints**: the historical 165 orphans are not explained; setup-aware geometry is not promoted; the AI layer has no demonstrated edge; the strategy has no demonstrated edge; Risk Engine is not enabled; BingX is not connected; nothing here authorizes live trading.

Stopping here pending Phase 11's natural-run observation window - available to check back and finalize the verdict once enough scheduled runs have accumulated.
