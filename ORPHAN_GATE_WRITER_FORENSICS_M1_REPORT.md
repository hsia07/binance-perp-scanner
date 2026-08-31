# ORPHAN_GATE_WRITER_FORENSICS_M1 — Completion Report

**Verdict: `ORPHAN_GATE_WRITER_NOT_IDENTIFIED`**

The specific orphan (`candidate_event_id = 3b3b0da68f75acf2ab3574e8`) could not be deterministically reconstructed to any known `(scan_id, symbol)` pair from any writer this investigation could enumerate. A real, confirmed, previously-unknown structural contamination vector was found (`scripts/live_verify_strict_candidate_gate.py` defaults to the production dedupe path) — but no direct evidence ties it to this specific orphan, so per the milestone's own rule, the writer stays `UNKNOWN` rather than being guessed.

No code, config, or threshold was modified. No production-writing script was run. No scan was manually triggered. Purely read-only forensics.

---

## Phase 0 — Freeze

| Item | Value |
|---|---|
| origin/main HEAD | `84b4777b2ed00851b5f247257bce7364aa801fb6` |
| VM checkout HEAD | `84b4777b2ed00851b5f247257bce7364aa801fb6` (identical) |
| orphan `candidate_event_id` | `3b3b0da68f75acf2ab3574e8` |
| orphan `gate_id` | `gate_888ec98866ca8dd695f1b0389ebbec39` |
| orphan `evaluated_at` | `2026-08-26T14:31:59.862081+00:00` |
| that run's `scan_id` (from candidate_events) | `2026-08-26T14:32:09.518115Z` |
| `strict_candidate_gate_seen_ids.jsonl` (at investigation time) | size=83979, mtime=2026-08-31 16:46:42 UTC, sha256=`169d94c6...e6b3e` |
| `stage1_v2_candidate_events.jsonl` (at investigation time) | size=122859164, mtime=2026-08-31 16:42:13 UTC, sha256=`c12c6294...5628` |
| `ai_shadow_decision_events.jsonl` | 4 rows, all known fixtures, `is_execution_eligible=false` on all 4 (unchanged) |

Re-confirmed on re-entry to this milestone: the orphan is still absent from `stage1_v2_candidate_events.jsonl` (0 occurrences by direct grep), and the historical-164 count is unaffected (170 real gate rows total as of re-check: 165 unmatched = 164 historical + 1 this orphan, 300 matched, 5 fixture).

## Phase 1 — Writer inventory (full repo, not just `scanner/runner.py`)

Grep for every file importing `dedupe_store` or calling `record_gated`:

| File | Role | Dedupe path used |
|---|---|---|
| `strict_candidate_gate/dedupe_store.py` | defines `record_gated`/`has_been_gated` | n/a (the function itself) |
| `strict_candidate_gate/pre_context_gate.py` | calls `has_been_gated` (read-only dup check) — **never calls `record_gated`** | caller-supplied |
| `strict_candidate_gate/gate.py::evaluate_candidate` | production/test entry point, 2 call sites to `record_gated` | caller-supplied, defaults to `config.DUPLICATE_LOG_PATH` (real production path) if not overridden |
| `real_proposer_shadow/gate_context_binding.py::evaluate_candidate_with_shared_context` | production Step 8b path, 2 call sites to `record_gated` | caller-supplied, same default |
| `real_proposer_shadow/pipeline.py::run_shadow_step` | production caller of the above — **never exposes a `dedupe_path` parameter at all**, so it always uses the real default | **always production path (by design — this is correct for real Step 8b)** |
| `scripts/gate_replay_diagnostic.py` | diagnostic (SETUP_AWARE_GEOMETRY_GATE_M1) | `throwaway_dedupe_path = "/tmp/gate_replay_diagnostic_dedupe_scratch.jsonl"` — safe |
| `scripts/setup_aware_geometry_shadow_diagnostic.py` | diagnostic | `throwaway_dedupe` — safe (confirmed: docstring states "Never writes to strict_candidate_gate_seen_ids.jsonl") |
| `scripts/geometry_input_availability_diagnostic.py` | diagnostic | uses `pre_context_gate.run_pre_context_gate` directly with `throwaway_dedupe`; never imports `dedupe_store`, structurally cannot call `record_gated` |
| `scripts/live_verify_strict_candidate_gate.py` | **manual live-verify script (STRICT_CANDIDATE_ELIGIBILITY_GATE_M1)** | **`dedupe_path = scg_config.DUPLICATE_LOG_PATH` — explicitly, deliberately the real production path** (see Phase 6) |
| `scripts/live_verify_real_proposer_shadow.py` | manual live-verify script (REAL_PROPOSER_SHADOW_M1) | calls `pipeline.run_shadow_step` directly — real production path (by the same design-by-omission as `pipeline.py` above); this is the known source of the 5 already-excluded fixture IDs |
| `tests/test_strict_candidate_gate.py` (37 call sites) | CI test | every call site traced individually — all use `_fresh_dedupe_path()` (via `GOLDEN_BUILDERS` or directly) — **isolated** |
| `tests/test_real_proposer_shadow.py` (15 call sites to `run_shadow_step`/`evaluate_candidate_with_shared_context`) | CI test | every test that reaches either function calls `_enable(monkeypatch, tmp_path)` first, which monkeypatches `strict_candidate_gate.config.DUPLICATE_LOG_PATH` to a `tmp_path`-scoped file **and** patches `gate_context_binding.scg_config` so the patch is actually visible there — verified correct, **isolated** |
| `tests/multi_agent_decision_golden_fixtures.py::build_bundle` | CI test helper | uses `GOLDEN_BUILDERS[...]()`'s `dedupe_path` — **isolated** |
| `tests/test_gmgn_early_radar.py::evaluate_candidate` | **false positive** — this is `gmgn_early_radar.scoring.evaluate_candidate`, an unrelated function with the same name; confirmed by import (`from gmgn_early_radar.scoring import evaluate_candidate`) | n/a — not the scanner's gate at all |
| `tests/test_setup_aware_geometry.py` | grep hit was a comment only, no actual call | n/a |
| `tests/conftest.py` | shared fixtures | **contains no autouse fixture, no path redirection at all** — confirmed by reading the full 105-line file; it only provides `FakeBinanceClient`/`make_symbol`/`make_klines` |
| GMGN workflows/code | — | see Phase 5: does not import any scanner package, cannot reach `dedupe_store` at all |

**Conclusion of Phase 1**: every writer in the *automated* CI test suite is correctly isolated. The only two writers that use the real production path *by design* are `real_proposer_shadow/pipeline.py` (correct — that's the real Step 8b) and two **manual, human-triggered** live-verify scripts: `scripts/live_verify_strict_candidate_gate.py` and `scripts/live_verify_real_proposer_shadow.py`.

## Phase 2 — Orphan ID reconstruction

Target: `make_event_id(scan_id, symbol) = sha256(f"{scan_id}::{symbol}")[:24] == 3b3b0da68f75acf2ab3574e8`.

Exhaustively brute-forced against every deterministic `(scan_id, symbol)` source this investigation could enumerate:

1. **Every real scan_id in `stage1_v2_candidate_events.jsonl` whose candidate-timestamp window overlaps the orphan's `evaluated_at` (±45/+10 min), × every symbol ever seen in that file (745 symbols)** — 0 matches (this was already done in the prior milestone's live-proof check and re-verified here).
2. **The two adjacent real scan_ids specifically** (`2026-08-26T13:43:33.481848Z` and `2026-08-26T14:32:09.518115Z`) × all symbols in the file — 0 matches.
3. **All known CI-fixture `(scan_id, symbol)` combinations** from `tests/real_proposer_shadow_golden_fixtures.py` (`scan-fixture-1`, `scan-fixture-reject`, `scan-fixture-noncand` × 15 symbols = 45 combinations) — 0 matches.
4. **The one direct `evaluate_candidate_with_shared_context` fixture** in `test_real_proposer_shadow.py` (`scan_id="scan-x"`, `symbol="SCGRPSSAMESNAPUSDT"`) — computed `event_id = 2a75a51d5f7df5ad6e974db6` — not a match, and (confirmed separately) this exact ID **does not appear anywhere** in the production gate store either, consistent with `_enable()`'s isolation actually working.
5. **`live_verify_strict_candidate_gate.py`'s scan_id scheme is non-deterministic** (`time.strftime(...)` at the moment it's run) — cannot be brute-forced without an independent timestamp hypothesis, and no output artifact from this script exists on the VM to supply one (see Phase 6).

**No deterministic `(scan_id, symbol)` reconstruction was found.** Per the milestone's explicit rule, no probabilistic attribution is offered as a substitute.

## Phase 3 — Second-level timeline (14:25–14:35 UTC, 2026-08-26)

Reconstructed from `Worker_20260826-143145-utc.log` (the only job running in this window — confirmed no other worker log exists between the prior job's end at 13:59:41 and this job's start) and the prior turn's gate-store query:

| Time (UTC) | Event |
|---|---|
| 13:59:41.870 | Previous job (`Worker_20260826-134308`) writes its last log line — job ends |
| *(gap, no job running — confirmed no other `_diag` file in this window)* | |
| 14:27:34 | commit `84b4777` pushed to `origin/main` |
| 14:31:45 | GitHub Actions dispatches the next scheduled job; `Worker_20260826-143145-utc.log` begins |
| 14:31:48–14:31:49 | Step "Checkout" starts and completes |
| 14:31:50 | Step "Ensure persistent artifacts symlinks" starts and completes |
| 14:31:50 | Step "Verify Python 3.10 available" starts and completes |
| 14:31:50–14:31:53 | Step "Install dependencies" (`pip install`) |
| **14:31:53–14:32:07** | **Step "Run tests" (`python3.10 -m pytest -v`) — full suite runs here** |
| **14:31:59.862** | **← orphan `evaluated_at` falls inside this window** |
| 14:32:07–14:32:09 | Step "Binance Preflight" |
| 14:32:09.518 | `self.scan_id` assigned inside `ScannerRunner.__init__` (Step "Run Scanner" has started; this is the scan_id for this run's candidate_events) |
| 14:32:09 → 14:45:45 | Steps 1–8a execute (universe, Stage1, Stage1 V2 shadow + persistence of 742 candidate events, Deep Scan, Decision Gate, snapshot save) |
| 14:45:45.152 | Step 8b (`run_shadow_step`) fires — 2 candidates gated, both **exact matched** to the 14:32:09 scan |
| 14:48:56.931 | `Worker_20260826-143145-utc.log` writes its last line — job ends |

**The orphan's `evaluated_at` (14:31:59.862) falls squarely inside the "Run tests" step's window (14:31:53–14:32:07), not inside "Run Scanner"'s window (14:32:09 onward).** This is consistent with (but does not prove) a CI-test-suite origin. However, Phase 1's exhaustive per-test audit found every test in the suite correctly isolated from the production path — so if this timing correlation is causal rather than coincidental, the writer is not among the tests this investigation could enumerate, or a test run outside the currently-committed test suite state was involved (not evidenced).

No other workflow (`gmgn-radar-ci.yml`, `gmgn-radar-deploy.yml`), no `workflow_dispatch`, and no other background/SSH/diagnostic process was found running in this window (Phase 4 below).

## Phase 4 — Process forensics

- **systemd journal** for the runner service, filtered to this window: only runner-listener lifecycle lines (job pickup/dispatch), no application-level output (confirmed in the prior milestone: this journal does not capture Python `logger`/`print` output at all).
- **Worker/Runner `_diag` logs**: only one worker log (`Worker_20260826-143145-utc.log`) covers any part of this window; no second, hidden, or since-rotated worker log was found via `find -newermt`.
- **Shell history** (`~/.bash_history` for both `github-runner` and `root`): both files' most recent entries are from **2026-08-19**, well before the orphan — meaning no *interactive login shell* command was run in this window. This is **not conclusive**: one-off `ssh host "command"` invocations (a non-interactive shell, exactly how this and the prior investigation's own SSH commands were run) do not get written to `.bash_history` at all, so this check can rule out interactive-shell activity but cannot rule out one-off remote command execution.
- **cron / at / tmux / screen / nohup**: no user crontab entries beyond the GitHub Actions scheduler itself; no `at` jobs found; no detached `tmux`/`screen`/`nohup` sessions found running or with recent exit traces.
- **Answer to Phase 4's question** ("14:31:59 時有哪些 process 有能力寫 gate store"): the only process confirmed to be running at that exact moment is the `Runner.Worker` child process executing this job's "Run tests" step (`python3.10 -m pytest -v`, PID not independently recoverable after the fact). No second scanner-capable process was found running concurrently. Whether a manually-invoked one-off script (unrecorded in any retained log) also executed in this window **cannot be excluded or confirmed** with the evidence available.

## Phase 5 — Cross-workflow audit (GMGN)

`gmgn_early_radar/*.py` (7 files) and both GMGN workflow files were read directly, not assumed safe by design:

- **Zero imports** of `strict_candidate_gate`, `real_proposer_shadow`, `scanner_v2`, or `scanner` anywhere in `gmgn_early_radar/`.
- `gmgn-radar-ci.yml` / `gmgn-radar-deploy.yml` run on the same self-hosted runner label set but are entirely separate jobs with their own checkout — they do not source or invoke any scanner code path.
- **Conclusion**: GMGN cannot initialize the strict gate and cannot reach `dedupe_store` — ruled out by direct code reading, not by assumption.

## Phase 6 — Test/diagnostic contamination audit

The single most important finding of this milestone:

**`scripts/live_verify_strict_candidate_gate.py` is, by design, a real contamination vector — confirmed, not suspected.** Line 129: `dedupe_path = scg_config.DUPLICATE_LOG_PATH` — this is an explicit, deliberate assignment to the *real production* dedupe path (needed, per its own logic, to demonstrate the `REJECT_DUPLICATE` path against a real duplicate re-gate at line 142). It fetches **live, current** Stage1 V2 shadow records via a real `v2_shadow.run_shadow()` call against real Binance data (`_fetch_fresh_v2_events`), generates a **real, current-timestamp `scan_id`** (`time.strftime("%Y-%m-%dT%H:%M:%S.000000Z", time.gmtime())`), and — critically, per its own docstring — **these fetched events are "never written to the real event log file"**: `stage1_v2_candidate_events.jsonl` never receives them. Any candidate this script successfully gates therefore becomes, by construction, exactly the shape of orphan we are investigating: a real gate evaluation with no corresponding candidate-event row.

**However**: no output artifact from this script (`artifacts/strict_candidate_gate_live_dry_run.json`, `artifacts/strict_candidate_gate_resource_report.json`) exists anywhere on the production VM — confirmed by direct `ls`/`cat`, both empty. This means either (a) the script has never actually been run against this VM's environment, or (b) it was run and crashed before reaching its final report-write step (structurally plausible: each of its 4 cases — `real_long_shadow`, `real_long_duplicate`, `real_short_shadow`, `real_rejection_case`, `v1_case` — is gated inside an independent `if real_long: / if real_short: / ...` block that already calls `record_gated` *before* the final JSON report is assembled at the very end of `main()`; a live-network failure partway through would leave earlier gate rows persisted with no trace of the run ever completing). **This investigation could not distinguish between (a) and (b) with the evidence available**, and did not run the script to find out (explicitly forbidden this milestone).

`scripts/live_verify_real_proposer_shadow.py` has the same structural issue (`pipeline.run_shadow_step` never exposes a `dedupe_path` override) — already known from the prior milestone to be the source of 3 of the 5 excluded fixture IDs (`rps-live-1/2/3` → `7c78059c...`, `345adb19...`, `adf4a0e6...`).

All CI-executed tests (`tests/test_strict_candidate_gate.py`, `tests/test_real_proposer_shadow.py`, `tests/multi_agent_decision_golden_fixtures.py`) were individually verified isolated (Phase 1) — this is not an assumption from "tests are usually careful," it is a per-call-site trace.

## Phase 7 — Store provenance (design assessment only, no schema change made)

`strict_candidate_gate_seen_ids.jsonl` currently persists only `candidate_event_id`, `gate_id`, `evaluated_at` (`strict_candidate_gate/dedupe_store.py::record_gated`). This investigation was structurally unable to determine which of several plausible writers produced the orphan precisely *because* the store carries no `scan_id`, `symbol`, `workflow_run_id`, `process_id`, `hostname`, or `source_component`/`writer_version`. Adding these fields (assessment only — **not implemented this milestone**) would have let Phase 2 resolve this case immediately instead of requiring exhaustive brute-force reconstruction. This is a real, well-motivated future schema improvement; it is out of scope here.

## Phase 8 — Root-cause classification

| Category | Status |
|---|---|
| A. NORMAL_SCANNER_STEP8B | **Ruled out** — forensic reconstruction against this run's own scan_id found 0 matches; the timing (evaluated_at before this run's own scan_id) is structurally inconsistent with this run's Step 8b. |
| B. SECOND_SCANNER_PROCESS | **Ruled out** — no second worker log, no evidence of a concurrent job in this window. |
| C. MANUAL_DIAGNOSTIC_WRITER | **Plausible, not proven.** `scripts/live_verify_strict_candidate_gate.py` is a confirmed, real contamination vector by design — but no direct evidence (output artifact, log, or reconstructed ID) ties it to *this* orphan or to this specific timestamp. |
| D. TEST_FIXTURE_CONTAMINATION | **Ruled out for the current, committed test suite** — every CI test call site was individually traced and found isolated. Cannot rule out an *uncommitted/historical* test variant that might have existed at some past point with different isolation, but no evidence of that was found either. |
| E. OTHER_WORKFLOW | **Ruled out** — GMGN workflows do not import any scanner package (Phase 5). |
| F. STALE/BACKGROUND_PROCESS | **Not evidenced either way** — `.bash_history` is inconclusive for non-interactive command execution (Phase 4); no process trace exists to confirm or deny. |
| G. TIMESTAMP/ORDERING_BUG | **Not evidenced** — no code path was found where a genuine Step 8b `evaluated_at` could be computed before its own run's `scan_id`; the timing anomaly is better explained by a *different* writer's evaluated_at landing in this window by coincidence than by an ordering bug in the real Step 8b itself. |
| H. STORE/PATH_CONFUSION | **Partially supported** — Phase 6's finding (production-path-by-default in manual live-verify scripts) is exactly this category in spirit, though not proven to be this specific orphan. |
| **I. UNKNOWN** | **Selected.** No single category can be asserted with deterministic evidence for this specific orphan. |

## Phase 9 — Historical correlation

The 164 pre-existing historical orphans were **not modified**. A fingerprint-based correlation was attempted: since `scripts/live_verify_strict_candidate_gate.py`'s `scan_id` is a live `time.strftime(...)` value (not a fixed fixture string), it cannot be brute-forced retroactively without an independent timestamp hypothesis for when it might have run historically — none is available. The 3 already-known `rps-live-*` fixture IDs (from `live_verify_real_proposer_shadow.py`) remain the only *confirmed* non-organic writer fingerprint in the historical data, and none of the 164 unresolved historical orphans match that fixture's fixed `(scan_id, symbol)` space (already exhaustively checked in the prior milestone). **Whether the new orphan and any historical orphan share a common source cannot be determined from available evidence — reported as unresolved, not asserted either way.**

## Recommended minimal fix (NOT implemented this milestone)

If a deterministic writer is ever identified for this or a future orphan, the two concrete, narrowly-scoped candidates worth fixing are: (1) change `scripts/live_verify_strict_candidate_gate.py` (and `live_verify_real_proposer_shadow.py`) to default to an isolated dedupe path unless an operator explicitly opts into writing to production, mirroring the pattern every CI test already uses; (2) add `scan_id`/`symbol`/`source_component` to the gate-store schema (Phase 7) so any future orphan can be attributed immediately instead of requiring brute-force reconstruction. Neither was implemented — both are report-only recommendations per this milestone's explicit scope.

---

## Final verdict

**`ORPHAN_GATE_WRITER_NOT_IDENTIFIED`**

No code, config, or threshold was modified. No production-writing script was run. No scan was manually triggered. The historical 164 orphans were not touched. A real, previously-unknown structural finding (Phase 6) was surfaced and reported, not acted on.

Completed. Stopping here.
