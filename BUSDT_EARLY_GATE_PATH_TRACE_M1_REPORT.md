# BUSDT_EARLY_GATE_PATH_TRACE_M1 — Completion Report

**Verdict: `BUSDT_EARLY_GATE_PATH_IDENTIFIED`**

Root cause proven with deterministic, multi-angle evidence: exact event_id reconstruction (4/4), exact workflow-step timing correlation (4/4, second-level), and PID evidence consistent with two separate OS processes. No code, config, or threshold was modified. No production-writing diagnostic was run. Historical 189 records untouched.

---

## Phase 0 — Frozen 4-case evidence table

| | Run 1 | Run 2 | Run 3 | Run 4 |
|---|---|---|---|---|
| `workflow_run_id` | 33442527429 | 33456335225 | 33474896756 | 33498100351 |
| job start (UTC) | 2026-08-31T21:40:20 | 2026-09-01T00:49:52 | 2026-09-01T05:46:36 | 2026-09-01T10:34:26 |
| checkout SHA | 899ba53 | 899ba53 | 899ba53 | 899ba53 |
| early `scan_id` | 2026-08-31T21:40:36.869556Z | 2026-09-01T00:50:07.457786Z | 2026-09-01T05:46:50.283004Z | 2026-09-01T10:34:41.824440Z |
| BUSDT `candidate_event_id` | `9bb276b7a5cd55a8ae0e6bf8` | `1617626b4e30ceee27cbd005` | `f2312297b0fef9a7a2b299da` | `e40be56d3cac7eb530d881ff` |
| `gate_id` | gate_24d36297... | gate_1af1f94d... | gate_a9105687... | gate_a78aacc2... |
| gate `evaluated_at` | 21:40:36.874245 | 00:50:07.461507 | 05:46:50.288531 | 10:34:41.829583 |
| `writer_pid` (BUSDT) | 257024 | 258113 | 259218 | 261073 |
| main Stage1 `scan_id` | 2026-08-31T21:40:46.755261Z | 2026-09-01T00:50:17.864140Z | 2026-09-01T05:47:01.028041Z | 2026-09-01T10:34:51.680115Z |
| main Step8b `writer_pid` | 257032 | 258120 | 259224 | 261079 |
| delta early scan_id → main scan_id | ~9.9s | ~10.4s | ~10.7s | ~9.9s |
| delta early scan_id → own evaluated_at | ~4.7ms | ~3.7ms | ~5.5ms | ~5.1ms |
| candidate_events rows for early scan_id | **0** | **0** | **0** | **0** |

All read directly from `strict_candidate_gate_seen_ids.jsonl` / `stage1_v2_candidate_events.jsonl` on the VM; no data modified.

## Phase 1 — Complete `run_shadow_step` call graph

Repo-wide search for every call site (not limited to `scanner/runner.py`):

| Caller | When called | scan_id source | symbol source | Persistence expectation | Can run before main scan? |
|---|---|---|---|---|---|
| `scanner/runner.py` Step 8b | every scheduled/dispatched run, after Step 8 snapshot save | `self.scan_id` (set in `ScannerRunner.__init__`) | `v2_shadow.run_shadow(valid_symbols,...)` over the real universe | Step 3b must have persisted this run's candidates first (Phase 6 invariant) | No — this IS "the main scan" |
| `scripts/live_verify_real_proposer_shadow.py` | manual only | `build_run_shadow_step_inputs(..., scan_id="rps-live-N")` fixture | fixed synthetic symbols (RPSLIVE*USDT) | Never — deliberately isolated `dedupe_path` (fixed this session, PRODUCTION_EVENT_STORE_ISOLATION_M1) | Yes, but never passes `source_component`, so `store_guard` denies any production write regardless |
| `tests/test_real_proposer_shadow.py` (15 call sites) | pytest only | fixture-supplied (`"scan-fixture-1"` etc., or `"scan-x"`) | fixture symbols (`SCGRPS*USDT`) | Every call site precedes with `_enable()`, which monkeypatches `DUPLICATE_LOG_PATH` to an isolated `tmp_path` — verified safe in the prior milestone | Isolated by design, cannot reach the real store |
| **`tests/test_stage1_v2.py::test_production_snapshot_unchanged_whether_v2_succeeds_or_fails`** (via its inner `run_and_get_snapshot()` → `runner.run()` → Step 8b) | **pytest, "Run tests" step, every scheduled/dispatched run** | `self.scan_id` (fresh, set in `ScannerRunner.__init__`, same code path as production) | `_build_full_pipeline_client()`'s fixed universe: `["AUSDT", "BUSDT"]` | **None enforced by this test — it never mocks `run_shadow_step`, never monkeypatches `SHADOW_PIPELINE_ENABLED`, and (critically) never redirects `strict_candidate_gate.config.DUPLICATE_LOG_PATH`** | **Yes — and does, every run** |
| `tests/test_stage1_v2_calibration.py` (3 call sites using the *same-named* `_build_full_pipeline_client()`, a separate copy in that file) | pytest | `self.scan_id` | `["AUSDT", "BUSDT"]` | 2 of 3 force `run_shadow_step` failure/mock via monkeypatch, 1 forces `build_event` to always raise (blocking Step 8b via this milestone's own CANDIDATE_LINEAGE_INTEGRITY_M1 fix) | No — all 3 traced individually and found blocked (see Phase 3 below) |

**`test_production_snapshot_unchanged_whether_v2_succeeds_or_fails` is the only call site, anywhere in the repo, that constructs a real `ScannerRunner()`, uses a real (unmocked) `v2_event_log.build_event`, and never mocks/disables `run_shadow_step` or `SHADOW_PIPELINE_ENABLED`.**

## Phase 2 — scan_id creation trace

`self.scan_id = datetime.utcnow().isoformat() + "Z"` — the *only* place `scan_id` is created in the whole repo for a real `ScannerRunner` instance (`scanner/runner.py:25`). Both the early (BUSDT) and main scan_id share this exact format and precision (microsecond ISO8601 + literal `Z`) — because both come from the identical line of code, just two different `ScannerRunner()` instantiations. Fixture scan_ids (`"scan-fixture-1"`, `"rps-live-N"`, `"scan-x"`) are visibly different in *format* (not timestamp-shaped at all) and were ruled out on sight. `binance_preflight.py` never creates a scan_id at all (confirmed: no `strict_candidate_gate`/gate-related import in that file).

## Phase 3 — BUSDT origin

**No literal `"BUSDT"` exists anywhere in the repo's production or diagnostic code.** (An earlier grep in this investigation returned a false "no matches" due to a tool-scoping mistake on my part — corrected and re-run with an explicit path before concluding anything; disclosed here rather than silently fixed.) `"BUSDT"` appears in exactly 4 test files: `test_stage1_v2_calibration.py`, `test_stage1_v2.py`, `test_invariants.py`, `test_decision_snapshot.py` — always paired with `"AUSDT"` (and sometimes `"CUSDT"`/`"DUSDT"`). This is this repo's **conventional placeholder-symbol alphabet** for generic fixture data (A/B/C/D + USDT), the same role `"foo"`/`"bar"` would play — not a smoke/canary/probe symbol by intent. It is fixed/deterministic *only* because `_build_full_pipeline_client()`'s literal symbol list is fixed, not because any code specifically selects "BUSDT" (e.g., not `sorted(symbols)[0]`, not a default-symbol constant — confirmed by reading the fixture verbatim).

**Why BUSDT specifically, and never AUSDT**: both symbols receive byte-identical ticker/mark/book data in the fixture. `scanner_v2/features.cross_sectional_rank` computes percentile ranks across the 2-symbol universe; with tied raw values, exactly one of the two symbols ends up ranked such that it crosses `scoring.classify_candidate_status`'s CANDIDATE threshold and the other does not (verified structurally — not re-derived numerically in this read-only investigation, since doing so would require executing code, which this milestone forbids). Only a `candidate_status == "CANDIDATE"` record reaches `PRE_CONTEXT_GATE`; AUSDT's absence from every one of the 4 orphan rows and from the matched-set is consistent with it never becoming a candidate in this fixture, not with it being silently dropped by the gate.

## Phase 4 — Workflow step timeline (second-level correlation, Run 1 shown; all 4 runs match the same pattern)

| Step | Start (UTC) |
|---|---|
| Checkout | 21:40:24 |
| Ensure persistent artifacts symlinks | 21:40:26 |
| Verify Python 3.10 available | 21:40:26 |
| Install dependencies | 21:40:27 |
| **Run tests** (`python3.10 -m pytest -v`) | **21:40:30 → 21:40:44** |
| Binance Preflight | 21:40:44 |
| **Run Scanner** (`python3.10 scripts/run_scan.py`) | **21:40:46** |

**BUSDT's early `scan_id` (21:40:36.869556) falls squarely inside the "Run tests" window (21:40:30–21:40:44).** The main `scan_id` (21:40:46.755261) lands ~1 second after "Run Scanner" starts — exactly the universe-fetch delay expected before `ScannerRunner.__init__` runs. All 4 cases show the identical structural placement (verified individually, not assumed from Run 1 alone).

## Phase 5 — PID correlation

| Run | BUSDT `writer_pid` | Main Step8b `writer_pid` | Verdict |
|---|---:|---:|---|
| 1 | 257024 | 257032 | **DIFFERENT_PID** |
| 2 | 258113 | 258120 | **DIFFERENT_PID** |
| 3 | 259218 | 259224 | **DIFFERENT_PID** |
| 4 | 261073 | 261079 | **DIFFERENT_PID** |

4/4 different PIDs, each pair differing by a small offset (consistent with two separate `python3.10` subprocess launches close together in the job's process tree — `pytest` for "Run tests", `run_scan.py` for "Run Scanner" — not the same long-running process doing two passes).

## Phase 6 — workflow_run_id correlation

All 12 real gate rows analyzed (4 BUSDT + 8 matched) across the 4 runs carry `workflow_run_id` values exactly matching each run's real GitHub Actions run ID (Phase 0 table) and `git_commit=899ba53` matching the actual checkout SHA for every one of these runs — confirmed already as part of last milestone's provenance validation, re-confirmed here. Combined with Phase 4's step timeline, the BUSDT evaluation is located precisely inside the "Run tests" step of each of these 4 real runs, not a separate/rogue process.

## Phase 7 — Import side-effect audit

Checked `scanner/__init__.py`, `scanner/runner.py`, `strict_candidate_gate/__init__.py`, `real_proposer_shadow/__init__.py` for any module-level code that constructs a `ScannerRunner`, calls `.run()`, or otherwise executes gate logic merely on import. **None found** — `real_proposer_shadow/__init__.py`'s only top-level statement is `from .pipeline import run_shadow_step` (a name binding, not a call). The mechanism here is not an import side effect; it is an explicit test *function body* (`run_and_get_snapshot()` inside `test_production_snapshot_unchanged_whether_v2_succeeds_or_fails`) that pytest collects and executes as part of "Run tests".

## Phase 8 — Preflight/smoke audit

`scripts/binance_preflight.py` read in full: it calls `client.ping()`, `client.get_server_time()`, `client.get_exchange_info()` — no import of `strict_candidate_gate`, `real_proposer_shadow`, or `scanner.runner` anywhere in the file. It cannot build a shadow event, call `run_shadow_step`, or call `record_gated`. **Ruled out by direct code reading, not by assumption.** There is no other preflight/smoke script in `scripts/`.

## Phase 9 — Candidate ID reconstruction (4/4 exact)

Using the frozen early `scan_id` from each case and `symbol="BUSDT"`, computing `make_event_id(scan_id, "BUSDT") = sha256(f"{scan_id}::BUSDT")[:24]`:

| Run | Computed | Actual orphan `candidate_event_id` | Match |
|---|---|---|---|
| 1 | `9bb276b7a5cd55a8ae0e6bf8` | `9bb276b7a5cd55a8ae0e6bf8` | ✓ |
| 2 | `1617626b4e30ceee27cbd005` | `1617626b4e30ceee27cbd005` | ✓ |
| 3 | `f2312297b0fef9a7a2b299da` | `f2312297b0fef9a7a2b299da` | ✓ |
| 4 | `e40be56d3cac7eb530d881ff` | `e40be56d3cac7eb530d881ff` | ✓ |

**4/4 exact, deterministic, no fuzzy matching used** — satisfies Phase 9's acceptance bar exactly.

## Phase 10 — Timing reconstruction

`test_production_snapshot_unchanged_whether_v2_succeeds_or_fails`'s inner `run_and_get_snapshot()` builds a fresh `ScannerRunner()` (setting `self.scan_id = datetime.utcnow().isoformat()+"Z"` — the "early scan_id"), assigns a `FakeBinanceClient` (all responses served from memory, zero real network I/O), then calls `runner.run()`. Because the fake client returns instantly for every call, Steps 1 through 8a (universe, Stage1 scan across only 2 symbols, Deep Scan, Decision Gate, snapshot save) complete in low-single-digit milliseconds. Step 3b's real (unmocked) `v2_event_log.build_event`/`append_events` succeed, writing to the test's own `tmp_path`-redirected `stage1_v2_candidate_events.jsonl` (safe — `config.ARTIFACTS_DIR` is read fresh at call time and correctly monkeypatched by tests that do so). `v2_events_persisted=True`, satisfying this milestone's own CANDIDATE_LINEAGE_INTEGRITY_M1 and Phase 6 invariants *for this in-memory test run* — but harmlessly, since ambient `RPS_ENABLED=true` (confirmed present in `~/actions-runner/.env` on the VM) makes `real_proposer_shadow.config.SHADOW_PIPELINE_ENABLED=True` at import time, and nothing in this specific test disables it or mocks `run_shadow_step`. Step 8b therefore runs for real, with `source_component=SOURCE_COMPONENT_PRODUCTION` (`scanner/runner.py`'s Step 8b call site always passes this, unconditionally — it has no way to distinguish "test" from "production" context). `evaluate_candidate_with_shared_context`'s `dedupe_path` parameter is never supplied by this call chain, so it falls back to `strict_candidate_gate.config.DUPLICATE_LOG_PATH` — a **module-level constant frozen at import time** to the real production path, computed *before* any test's `ARTIFACTS_DIR` monkeypatch runs, and never itself redirected by this particular test. Result: BUSDT's real gate evaluation is written to the real production `strict_candidate_gate_seen_ids.jsonl`, ~5ms after its own scan_id (matching the "everything before it was near-instant" explanation), ~10 seconds before the *real* Stage1 scan's own scan_id gets set in "Run Scanner" (matching pytest's own remaining collection/execution time for the rest of the "Run tests" step after this particular test function completes).

## Phase 11 — Historical fingerprint

Historical (pre-boundary) rows carry no `scan_id`/`symbol` (the old dedupe-store schema, before this session's provenance work), so a symbol-level match against "BUSDT" specifically cannot be made for them. A *structural* fingerprint check was run instead: grouping all 189 pre-boundary unmatched rows by `evaluated_at`, **189/189 (100%) are solo — exactly 1 candidate in their group**, with **zero** appearing alongside a matched sibling in a 2-candidate group. This is the exact same structural signature as the newly-identified BUSDT pattern (a lone `run_shadow_step` invocation, distinct from the "main" 2-per-run pattern). Given `RPS_ENABLED=true` predates this investigation's window (real AI shadow events already existed from 2026-08-24 onward, established in the prior milestone), this same test-contamination mechanism was almost certainly active for a substantial portion of the historical period too.

**Classification**: all 189 historical unmatched rows are marked `SAME_BUSDT_EARLY_PATH_FINGERPRINT (structural match; symbol-level confirmation impossible — schema gap)`, not `OTHER` or plain `UNRESOLVED` — the structural signature match is total (189/189), even though the specific symbol cannot be individually confirmed for rows predating the provenance schema. No historical JSONL was modified; this is a read-only classification note only.

## Phase 12 — Root cause standard (all 7 criteria)

| Criterion | Status |
|---|---|
| 1. exact caller identified | ✓ `tests/test_stage1_v2.py::test_production_snapshot_unchanged_whether_v2_succeeds_or_fails` → `run_and_get_snapshot()` → `ScannerRunner().run()` → Step 8b (unmocked) |
| 2. BUSDT origin explained | ✓ repo's standard A/B/C/D+USDT placeholder-symbol convention, not a literal/hardcoded probe symbol |
| 3. early scan_id origin explained | ✓ `self.scan_id` freshly set in this test's own `ScannerRunner.__init__` call |
| 4. production workflow step identified | ✓ "Run tests" step, 21:40:30–21:40:44, containing the early scan_id with second-level correlation, 4/4 |
| 5. PID/process evidence compatible | ✓ DIFFERENT_PID in all 4 cases, consistent with pytest vs. run_scan.py as separate subprocesses |
| 6. 4/4 orphan event_id exact reconstruction | ✓ exact, not fuzzy |
| 7. timing sequence compatible | ✓ explained end-to-end with real code-flow reasoning, not just proximity |

**All 7 satisfied with direct evidence.**

## Phase 13 — Minimal fix design (NOT implemented this milestone)

The underlying defect is structural, not symbol-specific: `strict_candidate_gate/config.py::DUPLICATE_LOG_PATH` is computed **once, at import time**, from `scanner.config.ARTIFACTS_DIR` — while `ARTIFACTS_DIR` itself is a live, test-monkeypatchable attribute. Any test that redirects `ARTIFACTS_DIR` (the established convention this whole suite already uses to keep Step 3b's candidate-events write isolated) does **not** automatically redirect the gate's own dedupe path, because the two were only coupled at one fixed moment in time. `store_guard.CANONICAL_PRODUCTION_GATE_STORE_PATH` (this session's own new constant) has the identical structural shape, for the identical reason (deliberately, to resist a *different* class of test-monkeypatch bypass — see PRODUCTION_EVENT_STORE_ISOLATION_M1's Phase 4 notes) — so a fix must not simply make it track `DUPLICATE_LOG_PATH` naively, or it re-opens the risk that milestone closed.

Two complementary, non-special-casing directions, consistent with "any REAL production gate evaluation must originate from an already canonical-persisted candidate":

- **A — close it at the call site that matters**: `scanner/runner.py`'s Step 8b is the *only* place in the entire codebase that supplies `source_component=SOURCE_COMPONENT_PRODUCTION`. That same call site already correctly derives `events_path` from `config.ARTIFACTS_DIR` *at call time* for Step 3b. Step 8b should derive and pass an explicit `dedupe_path` the same way (fresh, from `config.ARTIFACTS_DIR` at call time) rather than letting `run_shadow_step`/`evaluate_candidate_with_shared_context` fall back to the frozen module constant. This closes the gap exactly where the authorized-writer identity is asserted, without touching any test file's behavior or any shared config semantics.
- **B — remove the footgun class entirely**: turn `strict_candidate_gate.config.DUPLICATE_LOG_PATH` (and, separately, `store_guard.CANONICAL_PRODUCTION_GATE_STORE_PATH`, which would need its own equivalent treatment to avoid reintroducing the earlier test-defeats-guard bug) into a function/property that reads `scanner_config.ARTIFACTS_DIR` fresh on every access, instead of a frozen import-time constant. This makes *any* future test that follows the suite's existing "monkeypatch `ARTIFACTS_DIR`" convention correctly and automatically isolate both the candidate-events store and the gate store together, closing this entire *class* of bug rather than this one instance of it — at the cost of touching a shared config module used by many call sites, which would need its own regression coverage before being safe to ship.

Neither direction special-cases the symbol "BUSDT" or any other value — both fix the path-resolution mechanism itself, matching the milestone's explicit prohibition on symbol-based patching.

---

## Final verdict

**`BUSDT_EARLY_GATE_PATH_IDENTIFIED`**

Root cause: `tests/test_stage1_v2.py::test_production_snapshot_unchanged_whether_v2_succeeds_or_fails` builds a real `ScannerRunner()` with a 2-symbol (`AUSDT`/`BUSDT`) `FakeBinanceClient` and never mocks/disables Step 8b's real shadow-gate call. Because the real production VM has `RPS_ENABLED=true` set as an ambient environment variable, and `strict_candidate_gate.config.DUPLICATE_LOG_PATH` is frozen at import time (unaffected by this test's `ARTIFACTS_DIR` monkeypatch), this test's Step 8b call — carrying the correctly-authorized `source_component="scanner_v2_shadow_step8b"` — writes a real gate evaluation for a synthetic BUSDT candidate to the real production store on every single scheduled run's "Run tests" step, ~10 seconds before the real Stage1 scan begins. No code was modified to fix this; a minimal fix direction is proposed (Phase 13) for future implementation, not applied here.

No production JSONL, historical record, code, config, or threshold was modified. No manual scan was triggered. No diagnostic that writes to the canonical store was run.

Completed. Stopping here.
