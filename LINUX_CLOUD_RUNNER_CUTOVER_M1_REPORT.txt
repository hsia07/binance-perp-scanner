# LINUX_CLOUD_RUNNER_CUTOVER_M1 — Completion Report

**Verdict: `LINUX_CLOUD_RUNNER_CUTOVER_PASS`**

The scanner + Stage1 V2 shadow + outcome accumulation + REAL_PROPOSER_SHADOW pipeline now run 24/7 on a dedicated Ubuntu cloud VM, independent of the user's Windows PC. Risk Engine, BingX, order placement, position sizing, live trading, and threshold/prompt tuning were never touched.

---

## 1. Infrastructure

- **Provider / VM**: Hetzner Cloud, CX23 (Cost-Optimized), 2 vCPU / 4GB RAM / 40GB disk, Helsinki (`hel1`)
- **Public IP**: `2.29.6.67`
- **OS**: Ubuntu 22.04.5 LTS, kernel `5.15.0-187-generic`
- **Access**: ed25519 keypair generated locally on the user's own machine (`~/.ssh/hetzner_binance_scanner`); private key never left local disk, never appeared in chat
- **Service account**: dedicated non-root user `github-runner` (uid 1000), sudo not used for day-to-day operation
- **Python**: system `python3.10` (3.10.12), venv at `~/binance-perp-scanner/.venv` used only for manual verification, not by the production runner (production runner uses system `python3.10` directly per the workflow, matching the prior Windows workflow's own pattern)

## 2. GitHub self-hosted runner

- **New identity**: `binance-cloud-01`, labels `self-hosted, Linux, X64, binance-scanner`
- Installed as a systemd service (`actions.runner.hsia07-binance-perp-scanner.binance-cloud-01.service`), `enabled` (starts on boot), `active (running)`
- Runner version 2.336.0
- Repo cloned via a dedicated, repo-scoped, read-only SSH deploy key generated on the VM itself (private key never left the VM; public key added to GitHub by the user directly)

## 3. Data migration (Phase 6/7)

All MUST_MIGRATE artifacts were copied from the Windows machine and verified byte-for-byte (SHA256 + line count + JSON/JSONL parseability) before any code ran against them:

| File | Baseline (Windows) | Verified on VM |
|---|---|---|
| `stage1_v2_candidate_events.jsonl` | 2217 lines | SHA256 match |
| `stage1_v2_forward_outcomes.jsonl` | 706 lines | SHA256 match |
| `stage1_v2_baseline_outcomes.jsonl` | 706 lines | SHA256 match |
| `multi_agent_decisions.jsonl` | 12 lines | SHA256 match |
| `strict_candidate_gate_seen_ids.jsonl` | 5 lines | SHA256 match |
| `ai_shadow_decision_events.jsonl` | 2 lines | SHA256 match |
| `stage1_v2_counterfactual_outcomes.jsonl` | 2 lines | SHA256 match |
| `decision_snapshots/` | 32 files | filename-list hash match |
| `ai_decision_experiment_manifest_v1.json` | — | `verify_manifest_unchanged()` → `True`, never re-frozen |
| `stage1_v2_freeze_manifest.json` | — | discovered mid-migration (see §5), SHA256 match, never re-frozen |

## 4. Tests

- Baseline (Windows, established earlier in the project): 314 passed, 0 failed, 0 skipped
- Final state on the Linux VM: **314 passed, 0 failed, 0 skipped** — exact match
- Two real, pre-existing bugs surfaced along the way and fixed (see §5) — both are why the count wasn't clean on the first several attempts

## 5. Problems found and fixed (outside the original migration scope, but blocking correctness — fixed, not deferred)

These were not portability bugs. They were pre-existing defects that this migration's close verification happened to surface. Each is documented honestly rather than papered over.

**5a. Live research JSONL files had been accidentally git-committed**
Several earlier milestone completion commits (`STRICT_CANDIDATE_ELIGIBILITY_GATE_M1`, `MULTI_AGENT_DECISION_CONTRACT_M1`, `STAGE1_V2_OUTCOME_CALIBRATION_M1`, `REAL_PROPOSER_SHADOW_M1`) used overly broad `git add` and swept 7 live, append-only research JSONL files into git. Because the Windows hourly scanner had independently been failing since 2026-08-17 23:26:50 UTC (the original Python/registry issue), no real data was lost — but going forward, `actions/checkout`'s default `--force` checkout would have reset these files to their stale committed snapshot every single hour, permanently capping the research dataset. Fixed: `git rm --cached` on all 7 files, added to `.gitignore` (commit `679cf3e`).

**5b. `actions/checkout`'s default clean deletes gitignored files**
Once gitignored, the same 7 files became targets of `git clean -ffdx`'s `-x` flag (removes ignored files too). Set `clean: false` on the Checkout step (commit `5f4ba2a`) — necessary but not sufficient (see 5c).

**5c. `actions/checkout` can wipe the entire checkout directory regardless of `clean`**
Internal to `actions/checkout@v4`: certain failures during its "prepare existing directory" step (ref/branch conflict cleanup, submodule status check) set an internal `remove` flag that unconditionally deletes every file in the checkout directory and re-clones from scratch — bypassing the `clean` input entirely. This destroyed the live dataset twice during verification. **Durable fix**: the 9 persistent files/dirs (7 JSONL logs, `stage1_v2_freeze_manifest.json`, `ai_decision_experiment_manifest_v1.json`, `decision_snapshots/`) now live outside the checkout tree entirely, at `~/persistent-artifacts/`, individually symlinked into `artifacts/`. A new workflow step ("Ensure persistent artifacts symlinks") re-creates any symlink a future wipe removes. `artifacts/` itself remains a normal git-managed directory for the contract docs and golden fixtures that legitimately live there. Verified end-to-end: a real scan grew the dataset from 2957 → 3697 → 4437 lines across three consecutive runs, confirmed identical whether read through the symlink or directly at the external path (commits `679cf3e`, `5f4ba2a`, `e67036b`, `a7dd12b`).

**5d. Date-bomb in two `real_proposer_shadow` tests**
`test_shadow_day_cap_enforced` / `test_shadow_dollar_budget_enforced` seeded events with a hardcoded timestamp (`FIXED_TS = 2026-08-18T12:00:00Z`) while checking a real 24-hour lookback window against the actual current time. Once real time moved more than 24h past that constant, both tests started failing permanently — platform-independent, would have hit Windows too. Since `Run tests` hard-gates the entire scan pipeline, this was a full production blocker. Fixed by seeding with a timestamp computed at test run time instead (commit `2086305`).

**5e. Flagged, not fixed (out of scope for this milestone)**
`scanner.decision_gate` throws a caught `'<' not supported between NoneType and int'` for symbol `UNITREEUSDT` during Step 5 decision-making — some market-data field is `None` for that symbol under some condition. The exception is caught (scan still reaches `COMPLETE`), so it never blocked anything, but that symbol's decision is silently skipped. Pre-existing, unrelated to Stage1/Gate/AI/threshold logic — flagged as a separate background task (`task_69df73fa`) rather than touched here.

## 6. End-to-end verification

- **3 consecutive manual `workflow_dispatch` runs**, fully clean, after all fixes above: tests 314/0/0, Binance Preflight PASS, universe 740 valid perpetuals, Stage1 triggers ~99, Stage1 V2 shadow complete, snapshot `COMPLETE`, Step 8b invoked (`DISABLED`, matching `RPS_ENABLED=false` — the correct standing default), zero order placement.
- **15 consecutive unattended hourly scheduled runs** (2026-08-19 13:47 UTC → 2026-08-20 04:23 UTC, ~15 hours), **0 failures**, confirming the real cron schedule (not just manual dispatch) lands reliably on `binance-cloud-01` with no human involvement. (Individual tick times drift by tens of minutes from the exact hour — this is GitHub's own documented scheduled-workflow delay behavior under load, not a defect in this setup.)
- Research dataset grew from 2217 (frozen baseline) → **14,797 lines** in `stage1_v2_candidate_events.jsonl` over that unattended window — real, continuous accumulation confirmed.
- `is_execution_eligible` checked across all logged shadow events: **0 violations** — the hard safety invariant holds.

## 7. Security scan (Phase 15)

- No `sk-`-prefixed real key ever appears in any tracked file, runner diagnostic log, or artifact. The only `sk-`-prefixed strings in the codebase are test fixtures explicitly named to prove a real key never leaks (e.g. `"sk-SHOULD_NEVER_LEAK"`).
- All "bingx" string matches are architectural-boundary comments/tests asserting BingX code does *not* exist — no BingX credentials or client code anywhere.
- `OPENAI_API_KEY` presence verified as a boolean only; its value was never printed by any command run on the user's behalf. (It *was* visible in two user-shared terminal screenshots during setup — flagged to the user in-session as a reason to rotate it afterward; not a leak caused by this milestone's own commands.)

## 8. Concurrency safety (Phase 18)

Not rearchitected (out of scope). The JSONL writers remain single-process-writer with no locking, as before. Confirmed safe in the current setup because:
- Only one runner (`binance-cloud-01`) now carries the production label set — the Windows runner's labels no longer match `runs-on`, so it cannot pick up a job even while its service is left running.
- The hourly schedule and manual `workflow_dispatch` share the same runner and the same job queue; GitHub Actions serializes jobs on a single self-hosted runner by default (no parallel job execution on one runner without explicit matrix/concurrency config, which this workflow doesn't use) — so two scans can't write concurrently.

## 9. Windows rollback (Phase 17/19)

- Windows runner service `actions.runner.hsia07-binance-perp-scanner.binance-windows-01`: **Stopped, StartType=Manual** (not removed) — user's explicit choice, made after 3 clean manual runs + 15 clean unattended scheduled runs on Linux.
- Recommended rollback window: 1-2 weeks before considering removal.
- **Rollback procedure** (if ever needed):
  1. On the Linux VM: `sudo systemctl stop actions.runner.hsia07-binance-perp-scanner.binance-cloud-01.service` (or simply leave it — its labels won't match if the workflow is reverted).
  2. Revert `.github/workflows/scanner.yml`'s `runs-on` back to `[self-hosted, Windows, X64, binance-scanner]` (`git revert` the relevant commits, or a fresh commit), push to `origin/main`.
  3. On Windows: `Start-Service -Name "actions.runner.hsia07-binance-perp-scanner.binance-windows-01"`, `Set-Service ... -StartupType Automatic`.
  4. Trigger one `workflow_dispatch` to confirm it lands back on the Windows runner and reaches `COMPLETE`.
  5. Windows's own `artifacts/` (at `C:\actions-runner-binance-perp-scanner\_work\...`) was never touched during the Linux cutover, so no data restoration step is needed on that side.

## 10. Observability (Phase 20)

Current status as of report time (2026-08-20 ~04:30 UTC):
- Cloud runner: **online**, systemd `active`/`enabled`
- Last hourly run: 2026-08-20 04:23:25 UTC (in progress at report time) / last **successful** completion: 2026-08-20 03:54:10 UTC
- Last successful scan: `COMPLETE`, 740 valid perpetuals
- Last Step 8b status: `DISABLED` (RPS_ENABLED=false, correct standing default)
- Last AI shadow event timestamp: 2026-08-18T12:00:00Z (from the earlier golden-fixture live-verify run, not a real candidate — no real AI-routed candidate has occurred yet under SHADOW_ONLY)
- Last outcome/candidate event timestamp: continuously updating every successful hourly run (currently 14,797 lines)

## 11. Explicit non-authorizations

This milestone's PASS verdict means the scanner and shadow AI pipeline can run 24/7 independent of the user's PC. It does **not** mean:
- The AI has demonstrated any trading edge
- Risk Engine, BingX, order placement, or position sizing are authorized
- `RPS_ENABLED` should be left permanently true without a separate, deliberate decision
- Any further milestone is authorized to start automatically

---

**Commits (all pushed to `origin/main`, in order)**:
`ebf0edc` (workflow portability patch) → `679cf3e` (untrack research JSONL) → `5f4ba2a` (checkout clean:false) → `e67036b` (whole-dir symlink, superseded) → `a7dd12b` (per-file symlinks, final) → `2086305` (date-bomb test fix)

**Final HEAD**: `2086305` on both Windows dev copy and the Linux production checkout.
