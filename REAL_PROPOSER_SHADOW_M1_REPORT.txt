# REAL_PROPOSER_SHADOW_M1 — Completion Report

Status: implemented, tested, live-verified against the real OpenAI API (real Proposer + real Blind Critic, both phases), wired into the hourly production scanner as an isolated, disabled-by-default step, committed locally, **NOT pushed**. Stopping here per instructions — no Risk Engine milestone, no BingX, no order placement, no position sizing.

**PASS here certifies the real Proposer + real Blind Critic can run automatically, safely, and auditably inside the hourly shadow pipeline and begin accumulating research data. It does not certify AI edge, does not mean the OpenAI Proposer or Critic have edge, and does not authorize a Risk Engine, BingX, live trading, or the "100x live challenge."**

---

## 1. Architecture

```
Hourly runner.py Step 3b (V2 shadow, unchanged)
        │  this hour's real V2 candidate events
        ▼
Step 8b (NEW, after production snapshot already saved, try/except-isolated, disabled by default)
        │
   real_proposer_shadow.pipeline.run_shadow_step()
        │  SHADOW_PIPELINE_ENABLED gate → manifest-unchanged check →
        │  per-run/day/$ budget checks → up to 2 admitted candidates
        ▼
   gate_context_binding.evaluate_candidate_with_shared_context()
        │  builds ai_market_context ONCE, shares it with both
        │  strict_candidate_gate's POST_CONTEXT_GATE and the AI pipeline
        ▼
   TelemetryProposer(OpenAIProposerProvider) + TelemetryCritic(OpenAICriticProvider)
        → run_multi_agent_decision() [unmodified, called exactly once]
        → safety.enforce_shadow_only() [is_execution_eligible=False, always]
        → ai_shadow_decision_events.jsonl [new, separate, append-only]
```

New independent package `real_proposer_shadow/`. Two additive-only touches inside `multi_agent_decision/` (new provider file, new prompt constants — neither on the forbidden list). One isolated insertion in `scanner/runner.py`.

## 2. Files added

`multi_agent_decision/providers/openai_proposer.py`.
`real_proposer_shadow/`: `__init__.py, config.py, contracts.py, safety.py, telemetry_providers.py, event_log.py, budget.py, model_manifest.py, gate_context_binding.py, pipeline.py, counterfactual_outcomes.py`.
`tests/test_real_proposer_shadow.py` (53 tests), `tests/real_proposer_shadow_golden_fixtures.py`.
`scripts/live_verify_real_proposer_shadow.py`.
`artifacts/ai_decision_experiment_manifest_v1.json`, `ai_shadow_decision_events.jsonl`, `real_proposer_shadow_live_run.json`, `real_proposer_shadow_cost_report.json`, `real_proposer_shadow_pipeline_report.json`, `stage1_v2_counterfactual_outcomes.jsonl`.

## 3. Files modified

`multi_agent_decision/prompts.py` (additive: `PROPOSER_PROMPT_VERSION`/`CRITIC_BLIND_PROMPT_VERSION`/`CRITIC_REVIEW_PROMPT_VERSION` + 3 content-hash constants + a rewritten, more complete `build_proposer_prompt` role paragraph explicitly covering all 10 of Part D's requirements — done *before* any real proposer call was ever made, never tuned from outcomes). `multi_agent_decision/reason_codes.py` (additive: `PROPOSER_RATE_LIMIT`, `PROPOSER_HTTP_ERROR`). `scanner/runner.py` (Step 8b insertion + a one-line `v2_result = {}` defensive default before Step 3b's own `try:`). `requirements.txt`/`.env.example` were already extended in the prior milestone; no further change needed here. `decision_snapshot/`, `scanner_v2/*`, `ai_market_context/`, `strict_candidate_gate/*`, and `multi_agent_decision/orchestrator.py`/`contracts.py`/`reconciliation.py`/`audit.py` (the explicitly forbidden files/schemas) are all byte-for-byte untouched.

## 4. OpenAI Proposer implementation

`OpenAIProposerProvider` is a structural mirror of `OpenAICriticProvider`: injectable `transport` (defaults to the real SDK call), bounded retry only for transient transport errors (`TransportTimeout`/`RateLimit`/`HTTPError`, imported from `openai_critic.py`, never redefined, so the two providers' retry semantics can't drift apart), `response_format={"type":"json_schema",...,"strict":True}` plus mandatory post-parse validation. **Key design decision**: the model is never asked to transcribe `snapshot_id`/`snapshot_hash` (a 64-char hash) in its JSON output — LLMs garble long random-looking strings unreliably. The provider injects the real values from `context_snapshot` itself, in code, after validating the model's content — the snapshot binding is asserted by trusted code, never trusted from generated text.

## 5. Proposer prompt version/hash

`PROPOSER_PROMPT_VERSION = "v1"`, `PROPOSER_PROMPT_HASH` computed by hashing the rendered `(system, user)` output against a fixed literal fixture stored in `prompts.py` itself. The prompt explicitly enumerates all 10 of Part D's requirements (supplied-context-only, no outside info, no future-price pretending, supporting+opposing evidence required, explicit invalidation required, missing-data flags required, insufficient-evidence→ABSTAIN, candidate-selection-is-not-evidence, never-opposite-direction, no position-size/leverage) — written and hashed *before* the first real proposer call this milestone made, never adjusted afterward.

## 6. Critic prompt version/hash

`CRITIC_BLIND_PROMPT_VERSION`/`CRITIC_REVIEW_PROMPT_VERSION = "v1"` — the existing M1 critic prompts, **not rewritten**, only version-tagged and content-hashed for the first time (`CRITIC_BLIND_PROMPT_HASH`, `CRITIC_REVIEW_PROMPT_HASH`), per the spec's explicit "不重寫critic邏輯，只freeze現有版本."

## 7. Model manifest

`real_proposer_shadow/model_manifest.py::MODEL_MANIFEST` — `experiment_id, started_at, proposer_provider/model/temperature/prompt_version/prompt_hash, critic_provider/model/temperature/blind_prompt_version/hash/review_prompt_version/hash, model_family_diversity="SAME_PROVIDER", multi_agent_decision/strict_candidate_gate/ai_market_context/real_proposer_shadow schema versions, pricing_config_version, manifest_id` (a deterministic hash of the whole object). Freeze-on-first-write to `artifacts/ai_decision_experiment_manifest_v1.json`; `verify_manifest_unchanged()` is called as the second line of `run_shadow_step` — **any** field mismatch is a hard stop (`MANIFEST_MISMATCH`, zero provider calls this run), verified by a dedicated test that mutates one on-disk field and confirms detection.

## 8. Experiment ID

`mad_shadow_openai_openai_v1` — embedded in every logged event's `model_manifest_id` (a hash tying back to this exact manifest). `model_family_diversity="SAME_PROVIDER"` is explicit and machine-readable precisely so this cohort's data is never later conflated with a genuine Claude-proposer/GPT-critic cohort — a future real Anthropic proposer would require a new experiment_id and a new manifest, never an in-place edit of this one.

## 9. Source-mode safety

Every shadow event carries `source_mode` (`PRODUCTION`/`SHADOW`, derived the same way `multi_agent_decision.orchestrator`'s own `_infer_source_mode` does). Today's actual hourly wiring (Step 8b) only ever supplies V2/SHADOW-origin candidates — `decision_snapshot` (V1/PRODUCTION) is not auto-generated hourly, confirmed by direct audit of `runner.py` and `scripts/run_scan.py` (neither imports/calls `decision_snapshot`'s builder). So a `PRODUCTION`-source event never actually occurs via today's wiring — stated honestly, not silently assumed.

## 10. Execution-impossibility guarantee

`real_proposer_shadow/safety.py::enforce_shadow_only()` is the **only** place in the entire codebase allowed to compute `shadow_capped_status`, and it hardcodes `is_execution_eligible=False` **unconditionally on every single status** (PASS, WATCH, VETO, ABSTAIN, ERROR, DEFERRED alike) — never a conditional. `assert_never_execution_eligible()` is a second, independent defense-in-depth check called immediately before every log write, raising `RuntimeError` if that invariant is ever violated or a raw `"DECISION_PASS"` string leaks through as `shadow_capped_status`. The real live-verification run's `real_proposer_shadow_pipeline_report.json` confirms `"all_is_execution_eligible_false": true` across every real event logged. No BingX import, no order-placement code, no Risk Engine import anywhere in this package (`test_no_bingx_imports_anywhere_in_real_proposer_shadow`, `test_production_pass_allowed_no_risk_engine_import` from the prior milestone still pass).

## 11. Provider-swap readiness

Zero changes to `multi_agent_decision/orchestrator.py`, `contracts.py`, `reconciliation.py`, or `audit.py`'s schema — confirmed by git diff (only `prompts.py` and `reason_codes.py` gained new, additive content). `OpenAIProposerProvider` was added as a pure new file satisfying the existing `ProposerProvider` ABC; `PROPOSER_PROVIDER=OPENAI` is now selectable via `multi_agent_decision.config` exactly like `MOCK`/`ANTHROPIC`/`REPLAY` already were. A future real Anthropic proposer would need only one more adapter file, per the same pattern.

## 12. Hourly integration

`scanner/runner.py` Step 8b, inserted between the end of Step 8's `_save_snapshot(...)` call and the function's final `return True` — verified by direct read that nothing after that insertion point can affect `scan_status`, the saved snapshot, or the return value. Disabled by default (`SHADOW_PIPELINE_ENABLED=os.getenv("RPS_ENABLED","false")` — confirmed `False` by a dedicated test asserting the real default). `.github/workflows/scanner.yml` was **not modified** — the self-hosted runner already sees any machine-level env var via plain `os.getenv`, so enabling this for real requires only setting `RPS_ENABLED=true`/`OPENAI_API_KEY=...` on the runner machine, with zero YAML changes.

## 13. Failure isolation

Step 8b is wrapped in its own `try/except Exception`, mirroring Step 3b's established pattern exactly — verified by a source-level test (`test_runner_step8b_raising_pipeline_cannot_crash_scanner`) confirming the `try:`/`except Exception` structure actually exists around the Step 8b call site. `run_shadow_step` itself is *also* wrapped in an outer `try/except` (defense in depth beyond the runner's own isolation) and every internal failure path (disabled, manifest mismatch, budget exhausted, per-candidate gate reject, provider exception) returns a status dict rather than raising. A defensive `v2_result = {}` default was added immediately before Step 3b's own `try:` so Step 8b degrades to "0 candidates available" rather than a `NameError` if V2 shadow itself fails upstream (not strictly required for safety — Step 8b's own try/except already prevents a crash either way — just better diagnostics).

## 14. API call budgets

Three independent, layered budgets, real Proposer+Critic cost accounted together: (1) `strict_candidate_gate`'s own `RoutingBudget` bounds context builds per run (`MAX_SHADOW_CANDIDATES_PER_RUN=2`, reused not reimplemented); (2) this package's own `check_shadow_budget` bounds `MAX_SHADOW_CANDIDATES_PER_DAY=12` and `SHADOW_DAILY_OPENAI_BUDGET_USD=1.00`, scanning `ai_shadow_decision_events.jsonl`'s own rolling 24h window — one source of truth; (3) `multi_agent_decision`'s existing critic-only `$5.00`/day + hourly/daily call caps remain active as an independent, redundant second layer for the critic specifically. All three are conservative, env-overridable, non-outcome-tuned defaults, deliberately far stricter than `strict_candidate_gate`'s own general-purpose `25`/run default, since this is the first milestone capable of automatic, unsupervised, real-cost API calls on a cron.

## 15. Token accounting

`real_proposer_shadow/event_log.py::_telemetry_from_result` extracts `input_tokens`/`output_tokens`/`latency_ms`/`error_code` **separately** for the proposer call, the critic-blind call, and the critic-review call — the real gap in `multi_agent_decision`'s own audit log (which only ever recorded the critic's aggregate) is closed here without touching that log's schema at all.

## 16. Cost accounting

`multi_agent_decision.pricing.estimate_cost_usd` (the existing versioned `v1` table) is applied separately to all 3 stages then summed into `total_estimated_cost_usd` per event — verified reconciling exactly (`test_total_cost_reconciles`). Live-verification actual total: **$0.004412 USD** (26,152 input / 814 output tokens) across 4 cases (2 that reached the real AI stage, 2 that correctly never did).

## 17. Counterfactual / outcome linkage preservation

**Corrected understanding, worth stating plainly**: `strict_candidate_gate`'s own `PRE_CONTEXT_GATE` already rejects any V2 event whose `candidate_status` is `VETO`/`NO_CANDIDATE` *before* any AI involvement (`REJECT_UPSTREAM_INVALID`) — confirmed live in this milestone's own verification run (the `non_candidate_never_reaches_ai` case). That means **every** candidate that ever reaches this AI pipeline already had `candidate_status=="CANDIDATE"` (`v2_direction`+`entry_price` present) at the V2 level, and is therefore **already** inside `outcome_filler`'s natural fill queue in `stage1_v2_forward_outcomes.jsonl` — completely independent of whatever the AI pipeline itself later decides (a Critic VETO or Proposer ABSTAIN never removes or filters the underlying V2 event; Step 3b already wrote it, and Step 8b never touches `stage1_v2_candidate_events.jsonl` at all). So Part N's "a VETO'd/ABSTAIN'd candidate's forward outcome must still be tracked" requirement is satisfied **by construction**, not by synthesizing anything new. `real_proposer_shadow/counterfactual_outcomes.py` accordingly does one thing: a read-only join (same `(event_id, horizon)` key `outcome_filler`/`bucket_analysis` already use) attaching a `forward_validation` view to each shadow event — `PENDING` until `outcome_filler`'s own separate, unmodified process fills it. Nothing is ever written to the real `stage1_v2_forward_outcomes.jsonl` from this package.

## 18. Replay semantics

`ReplayProposer`/`ReplayCritic` (already built in the prior milestone) work unmodified with the real telemetry wrappers. Replaying the same saved responses twice is deterministic (`test_saved_responses_replay_deterministic` confirms `decision_hash` self-consistency of a logged `raw_decision`); full byte-identity-with-a-live-run replay determinism is already covered end-to-end in `test_multi_agent_decision.py` from the prior milestone (unchanged, still passing).

## 19. pytest exact result

```
314 passed, 0 failed, 0 skipped   (full project suite)
```
Breakdown: prior 261 (all five earlier milestones) + **`test_real_proposer_shadow.py` 53 (new, this milestone)**.

## 20. Live AI run counts

From `scripts/live_verify_real_proposer_shadow.py`'s real run (golden fixtures — no real live `AI_READY` candidate was force-manufactured; matches the same explicitly-permitted fallback precedent as the prior two milestones' own live-verify scripts):

| metric | count |
|---|---|
| scanner_candidates_seen | 4 |
| pre_gate_pass / post_gate_pass | 2 / 2 |
| ai_routed | 2 |
| proposer_propose | 2 |
| proposer_abstain | 0 |
| critic_veto | 2 |
| critic_pass / critic_watch | 0 / 0 |
| decision_veto | 2 |
| decision_pass_capped / watch / abstain / error / deferred | 0 / 0 / 0 / 0 / 0 |
| all_is_execution_eligible_false | **true** |

**Honest, non-manufactured result**: both real cases (a clean LONG and a clean SHORT, both structurally `AI_READY`-capable) received a genuine `DECISION_VETO` from the real critic — consistent with the same pattern already observed in the prior milestone's own live dry run. No prompt/threshold was adjusted to chase a different outcome.

## 21. Workflow/hourly dry-shadow result

**Not completed from this environment — reported honestly rather than assumed.** `gh` CLI is not installed here, and triggering a real `workflow_dispatch` run against the user's live self-hosted GitHub Actions runner is a "visible to others / affects shared infrastructure" action that needs the user's own explicit action, not something to do unilaterally even if the tooling were available. What **was** verified instead: (a) the full real pipeline runs correctly end-to-end via the standalone script with real OpenAI calls (§20), (b) `scanner/runner.py`'s Step 8b insertion is source-verified to be try/except-isolated exactly like the existing Step 3b pattern, (c) the real default (`RPS_ENABLED=false`) is confirmed OFF. **Recommended next step for the user**: run `gh workflow run scanner.yml` (or trigger it from the GitHub Actions UI) with `RPS_ENABLED=true` and `OPENAI_API_KEY` set as machine-level env vars on the self-hosted runner, to get the one official `workflow_dispatch` confirmation Part W asks for — no code changes needed on their end.

## 22. Production scanner regression

Confirmed by direct source read: nothing after Step 8b's insertion point can alter `scan_status`/the saved snapshot/the function's `return True`. `test_runner_step8b_disabled_does_not_affect_scan` and `test_runner_step8b_raising_pipeline_cannot_crash_scanner` cover this at the test level; `scanner/runner.py` imports cleanly and `ScannerRunner` still constructs normally after the edit.

## 23. V2 freeze regression

`test_stage1_v2_freeze_unchanged` — PASS, re-running the same freeze-manifest hash check established in prior milestones confirms `scanner_v2/{config,gates,features,scoring,setup_family,schema,shadow}.py` unchanged.

## 24. Outcome-engine regression

`test_outcome_engine_unchanged` — PASS. `real_proposer_shadow/` never imports `scanner_v2.calibration.outcome_filler`/`dedupe` — only reads `stage1_v2_forward_outcomes.jsonl` via its own local, read-only join helper.

## 25. Strict-gate regression

`test_strict_gate_unchanged` — PASS, `strict_candidate_gate.hashing.SCHEMA_VERSION` unchanged, no file under `strict_candidate_gate/` modified. `gate_context_binding.py` was specifically built to compose `strict_candidate_gate`'s own **public** functions (`pre_context_gate.run_pre_context_gate`, `post_context_gate.run_post_context_gate`, `hashing`, `dedupe_store`) rather than edit `gate.py` — a documented, deliberate replication of its small orchestration shape (see §26 known limitations for the associated maintenance-risk tradeoff), never a fork of its actual PRE/POST_CONTEXT_GATE rule logic.

## 26. Multi-agent regression

`test_multi_agent_contract_regression` — PASS, `multi_agent_decision.hashing.SCHEMA_VERSION` unchanged. The full prior test suite (`test_multi_agent_decision.py`, 52 tests) still passes unmodified, confirming `orchestrator.py`/`contracts.py`/`reconciliation.py`/`audit.py` genuinely untouched.

## 27. Known limitations

- **§21**: no real `workflow_dispatch` GitHub Actions run was triggered from this environment (no `gh` CLI access; also correctly treated as an action needing the user's own explicit trigger). Standalone-script live verification is the substitute evidence.
- **Same-snapshot fix introduces a documented duplication risk**: `gate_context_binding.py::_build_gate_record` intentionally replicates `strict_candidate_gate/gate.py::_build_record`'s exact field-building shape (using only that package's *public* modules) so the gate's `POST_CONTEXT_GATE` and the AI pipeline can share one already-built `ai_market_context` snapshot instead of fetching live market data twice (the spec's own explicit "不得refetch market data" requirement — a real correctness issue caught and fixed during this milestone's own construction, not merely an efficiency concern: two independent live fetches could genuinely return different bid/ask/OI values a few hundred milliseconds apart). If `strict_candidate_gate/gate.py`'s own record-building shape ever changes in a future milestone, this local replica would not automatically stay in sync — flagged here explicitly rather than silently risked.
- **`decision_snapshot` (V1/PRODUCTION) is still not auto-generated hourly** — this milestone's automatic routing is V2/SHADOW-origin only in practice; the `AI_DECISION_MODE=SHADOW_ONLY` invariant is real, tested defense-in-depth for a future caller, not something today's wiring can itself exercise with a `PRODUCTION` source_mode.
- **Both real live-verification candidates received VETO** — no claim is made about typical Proposer/Critic behavior; that would need accumulated data this milestone deliberately does not analyze.
- `AnthropicProposer` remains an interface-only stub; no real Anthropic call has ever been made.

## 28. Blockers

**None** for this milestone's own PASS criteria. All required schemas/safety invariants implemented and tested, real OpenAI Proposer+Critic integration verified end-to-end with real cost/token accounting, the same-snapshot invariant is genuinely enforced (not just declared), hourly integration is isolated and disabled-by-default, full 314-test project suite green, all five upstream packages (V1, V2 freeze, outcome engine, ai_market_context, strict_candidate_gate, multi_agent_decision) untouched and re-confirmed, no API key ever leaked to any log/artifact. The one unmet item (§21, real `workflow_dispatch` confirmation) is an infrastructure-access limitation, not a code defect, and does not block a PASS verdict per the milestone's own framing (pipeline correctness, not a specific CI tool's availability).

---

## FINAL VERDICT

# REAL_PROPOSER_SHADOW_M1_PASS

The real OpenAI Proposer + real OpenAI Blind Critic pipeline runs
deterministically, safely, and auditably — verified against the real
OpenAI API ($0.004412 total real cost across this milestone's
verification), wired into the hourly production scanner as an isolated,
disabled-by-default, budget-bounded shadow step that cannot affect the
production scan under any circumstance, with a genuinely enforced (not
merely declared) same-snapshot invariant, a hard
`is_execution_eligible=False` guarantee on every single logged decision,
and zero modification to any upstream frozen contract
(`decision_snapshot/`, `scanner_v2/*`, `ai_market_context/`,
`strict_candidate_gate/*`, or `multi_agent_decision`'s own core schema).
Nothing here connects to BingX, places an order, sizes a position, or
touches a Risk Engine. Real hourly cron activation remains an explicit,
separate, user-controlled opt-in (`RPS_ENABLED`, default OFF). Stopping
here — no self-initiated Risk Engine milestone.
