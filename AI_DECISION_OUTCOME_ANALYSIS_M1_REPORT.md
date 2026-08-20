# AI_DECISION_OUTCOME_ANALYSIS_M1 — Completion Report

**Verdict: `INSUFFICIENT_MATURE_DATA`**

This is an analysis-only milestone. No Stage1/Gate/AI/prompt/threshold code, no manifests, and no production behavior were touched. Full machine-readable results: [`AI_DECISION_OUTCOME_ANALYSIS_M1_RESULTS.json`](AI_DECISION_OUTCOME_ANALYSIS_M1_RESULTS.json). Analysis script: [`scripts/analyze_ai_decision_outcomes.py`](scripts/analyze_ai_decision_outcomes.py) (read-only, writes only the JSON above).

---

## The headline finding

**The AI decision layer (strict_candidate_gate → Proposer → Critic → Reconciliation) has zero real, market-originated samples in the entire dataset's history.**

All 12 rows in `multi_agent_decisions.jsonl` and both rows in `ai_shadow_decision_events.jsonl` are either golden-fixture test records (`candidate_id` starting with `golden-`) or the one-time manual `live_verify_real_proposer_shadow.py` verification run (`scan_id` = `rps-live-1` / `rps-live-2`). None originated from a real hourly scan. This is not a small-N edge case — it is exactly N=0.

This is expected, not a bug: `RPS_ENABLED=false` has been the correct, deliberate standing default throughout this dataset's history (both `REAL_PROPOSER_SHADOW_ACTIVATION` and `LINUX_CLOUD_RUNNER_CUTOVER_M1` left it off), so Step 8b has executed as `DISABLED` on every real hourly run. The milestone's core question — *does the AI layer add incremental value* — genuinely cannot be answered yet, and per the milestone's own rules, `INSUFFICIENT_MATURE_DATA` is the correct, honest verdict rather than forcing a conclusion.

---

## 1–3. Freeze / inventory / pre-registration

| | |
|---|---|
| Source commit (analysis run against) | `2086305...` (production checkout on `binance-cloud-01`) |
| Experiment manifest | `rps_manifest_fe81529fdb378c4bdfc6924b42fd95bc`, `experiment_id=mad_shadow_openai_openai_v1` |
| Proposer / Critic model | `gpt-4o-mini` / `gpt-4o-mini`, both OpenAI — `model_family_diversity: SAME_PROVIDER` |
| `stage1_v2_freeze_manifest.json` SHA256 | `1f3ea04b...` (unchanged, never re-frozen) |

**Data inventory** (raw rows / unique IDs, no dedup needed — every file's raw row count already equals its unique-ID count):

| File | Rows | Notes |
|---|---:|---|
| `stage1_v2_candidate_events.jsonl` | 15,537 | `CANDIDATE`=10,048, `NO_CANDIDATE`=5,485, `VETO`=4 |
| `stage1_v2_forward_outcomes.jsonl` | 706 | `COMPLETED`=540, `MISSING`=166; horizon: **15m only** (0 rows at 1h/4h/12h/24h) |
| `stage1_v2_baseline_outcomes.jsonl` | 706 | |
| `stage1_v2_counterfactual_outcomes.jsonl` | 2 | both from the live-verify script, not real |
| `strict_candidate_gate_seen_ids.jsonl` | 5 | **0 real** — all 5 are test/golden-fixture IDs |
| `multi_agent_decisions.jsonl` | 12 | **0 real** — 10 golden-fixture, 2 live-verify-script |
| `ai_shadow_decision_events.jsonl` | 2 | **0 real** — both live-verify-script |
| `decision_snapshots/` | 32 files | manual-process artifacts, not hourly-automated |

**Unit of analysis**: `event_id` — already unique at 1 row per candidate; no repeated-sighting dedup was needed.

**Pre-registration**: `PRIMARY_HORIZON = 15m` — not a choice, the *only* horizon with any data at all (1h/4h/12h/24h are defined in code but have zero rows). Primary metric = `net_return` (cost-adjusted; the per-record `cost` field — 0.05% entry fee, 0.05% exit fee, 0.05%+0.05% slippage — is frozen in the data itself, not chosen here). Min sample requirement: N≥30 for a non-`LOW_N` point estimate. Statistical test: symbol-cluster bootstrap 95% CI (2,000 resamples, whole symbols resampled together — a naive row-level bootstrap would overstate precision).

---

## 4. Cohorts

| Cohort | N | Status |
|---|---:|---|
| A. ALL_ELIGIBLE_CANDIDATES (`candidate_status=CANDIDATE`) | 10,048 | real |
| B. STRICT_GATE_PASS | 0 | zero real samples |
| C–I. PROPOSER_*/CRITIC_*/FINAL_DECISION_* | 0 each | zero real samples |
| J. COUNTERFACTUAL_REJECTED | 2 | both from live-verify script, not real |

Cohorts C–J (everything downstream of the strict gate) cannot be populated with real data at all.

## 5–6. Stage1 V2 outcome metrics (reference only — see limitation below)

Population: all Stage1 V2 candidates with a **COMPLETED 15m** forward outcome. This is the *Stage1* level, before any gate or AI filtering (since nothing downstream has real throughput) — it answers a narrower, different question than this milestone was chartered to assess, but is reported for reference.

| | N | Mean | Median | Win rate | Std | 95% symbol-cluster bootstrap CI | Profit factor |
|---|---:|---:|---:|---:|---:|---|---:|
| Gross (before cost) | 540 | +0.0905% | +0.0489% | 56.1% | 0.705% | [+0.027%, +0.162%] | 1.68 |
| **Net (cost-adjusted)** | 540 | **−0.109%** | −0.153% | 29.3% | 0.705% | **[−0.171%, −0.040%]** | 0.56 |

**The gross edge (56% win rate, +0.09% mean) is real but small, and the 0.2% round-trip cost model (fees + slippage) turns it negative.** The net-return 95% CI does not cross zero — this specific 15m Stage1-only edge is *not* noise, but it is a small, cost-negative one, at least in this sample.

**⚠️ Critical limitation on the above table — read before using these numbers for anything**: all 540 `COMPLETED` outcomes come from candidate_timestamps between **2026-08-18T08:55:14 and 08:58:07** — a single ~3-minute window, the very first scan run recorded in this dataset's history. `outcome_filler` has not advanced past that first batch despite ~44 hours and ~15,500 more candidates since (Phase 19 detail below). **This table describes one market snapshot across 314 symbols, not a time-varying sample.** It is a legitimate cross-sectional slice, not noise, but must not be read as "the strategy's expectancy over time" — that question is currently unanswerable with this dataset. Flagged separately for investigation (`task_deec6c73`), not touched here.

## 7, 8, 15, 18. AI-layer value tests (Proposer, Critic, Reconciliation, counterfactual, same-provider agreement)

**All `BLOCKED_ZERO_REAL_SAMPLES`.** With 0 real Proposer/Critic/Reconciliation records, none of these can be computed without fabricating statistics on golden-fixture test data — which would misrepresent test artifacts as trading evidence. This is the direct consequence of the headline finding above.

One fact *is* available regardless of sample size, and stands as a standing limitation once real data does accumulate: Proposer and Critic are the **same provider and same model** (`gpt-4o-mini`/`gpt-4o-mini`, `model_family_diversity: SAME_PROVIDER`). Any future "Critic agrees/disagrees with Proposer" statistic must be read knowing the Critic is not an independent model family.

## 9. Long / Short (Stage1 level, exploratory)

| | N | Net mean | Win rate | 95% CI |
|---|---:|---:|---:|---|
| LONG | 191 | −0.081% | 29.8% | [−0.212%, +0.068%] (crosses zero) |
| SHORT | 349 | −0.125% | 28.9% | [−0.189%, −0.064%] |

Both directions net-negative; LONG's CI crosses zero (not distinguishable from noise at N=191), SHORT's does not. Exploratory only — not used to redefine the primary pooled metric above.

## 10. Setup family (Stage1 level, exploratory)

| Family | N | Net mean | Win rate | Flag |
|---|---:|---:|---:|---|
| BREAKDOWN_SHORT | 205 | −0.107% | 30.2% | |
| BREAKOUT_LONG | 45 | −0.192% | 22.2% | |
| RELATIVE_STRENGTH_LONG | 126 | −0.191% | 27.0% | |
| RELATIVE_WEAKNESS_SHORT | 113 | −0.159% | 24.8% | |
| TREND_CONTINUATION_LONG | 20 | **+0.862%** | 65.0% | **LOW_N** |
| TREND_CONTINUATION_SHORT | 31 | −0.126% | 35.5% | |

`TREND_CONTINUATION_LONG` looks the best by a wide margin, but N=20 is below the pre-registered N≥30 threshold — explicitly flagged `LOW_N`, not treated as a finding. Every other family is net-negative, consistent with the pooled result.

## 11. Market regime — `NOT_ATTEMPTED`

`candidate_events` carries `btc_regime` as a raw numeric momentum value, not a pre-defined categorical label. Binning it now would mean defining a new taxonomy after seeing outcomes — explicitly forbidden by the milestone spec.

## 12. Time dependence / clustering

314 unique symbols across the 540 completed rows; no single symbol exceeds 0.4% of the sample — cross-sectional clustering is low, which is why the symbol-cluster bootstrap CIs above are close to a naive estimate. (Temporal clustering is the dominant issue here — see the ⚠️ limitation under §5–6.)

## 13. Statistical uncertainty

All point estimates above are reported with symbol-cluster bootstrap 95% CIs (2,000 resamples). No CI was discarded or replaced because it looked unfavorable.

## 14. Multiple comparisons

With cohorts C–J all zero-sample, the only real multiple-comparison surface is direction (2) × setup_family (6) × horizon (1, forced) on Stage1 data. All of those cuts are explicitly exploratory; only the single pooled "all COMPLETED 15m outcomes" figure is treated as primary.

## 16. Temporal split — `TEMPORAL_VALIDATION_INSUFFICIENT`

Span of the completed sample is ~3 minutes (see §5–6 limitation) — far short of the 24h/N≥60-per-half threshold needed for an early/late comparison to mean anything. Not attempted rather than forced.

## 17. Baseline comparison (Stage1 → Gate → AI)

- Stage1 → Gate increment: **BLOCKED** (0 real gate throughput)
- Gate → AI increment: **BLOCKED** (0 real AI throughput)
- Stage1-level-only figure: the §5–6 table above (net mean −0.109%, N=540, single-snapshot limitation applies)

## 19. Failure / survivorship audit

- Only **7.0%** of `CANDIDATE`-status rows (706 / 10,048) have *any* forward-outcome row at all (filled or missing) — the other 93% have never been reached by `outcome_filler`. This is a backlog/coverage gap (unfilled ≠ failed), but combined with the §5–6 finding, it means the entire analyzable outcome sample is the single earliest batch, not a random-in-time slice.
- Within that batch: 166/706 (23.5%) are `MISSING` (data unavailable, e.g. delisted/API gap) rather than `COMPLETED` — a real, non-trivial failure rate worth tracking, though not large enough to suspect systematic survivorship bias in this batch on its own.
- AI-layer survivorship: not assessable with N=0; must be re-audited once `RPS_ENABLED` is ever turned on for real traffic, since failed/timed-out AI calls could plausibly correlate with candidate characteristics.

---

## Final verdict

**`INSUFFICIENT_MATURE_DATA`**

Per the milestone's own hard verdict rules, `AI_EDGE_CONFIRMED` requires (among other things) a positive incremental expectancy for `FINAL_PASS` vs. upstream baseline with adequate mature N — none of which exists, since the AI layer has never processed a real candidate. `AI_EDGE_NOT_CONFIRMED` and `AI_EDGE_REJECTED` are equally unsupported: there is no evidence to reject or fail to confirm, only an absence of evidence. `INSUFFICIENT_MATURE_DATA` is the only verdict the evidence supports.

**What would unblock this**: set `RPS_ENABLED=true` on the standing hourly cron — a separate, deliberate decision this analysis does not make — and let real candidates accumulate through the AI layer to at least N≥30 (ideally ≥100) per cohort before re-running this analysis. Separately, the `outcome_filler` stall (§5–6, §19) should be resolved so the *Stage1-level* reference numbers also become a genuine time-varying sample rather than one snapshot (flagged as `task_deec6c73`, not addressed here).

**This verdict — and even a future `AI_EDGE_CONFIRMED` — does not authorize**: a Risk Engine, BingX integration, order placement, or clearing `is_execution_eligible=false`. It only means the research question can proceed to the next research/engineering gate.

Completed. Not starting any further milestone.
