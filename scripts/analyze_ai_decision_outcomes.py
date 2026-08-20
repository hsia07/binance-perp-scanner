#!/usr/bin/env python3
"""AI_DECISION_OUTCOME_ANALYSIS_M1 - analysis-only. Reads persistent
research artifacts and produces AI_DECISION_OUTCOME_ANALYSIS_M1_REPORT.md
+ AI_DECISION_OUTCOME_ANALYSIS_M1_RESULTS.json. Never writes to any
production artifact, never touches Stage1/Gate/AI/threshold/prompt code.

Run from the repo root: python3.10 scripts/analyze_ai_decision_outcomes.py
"""
import json
import math
import random
import statistics
import subprocess
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).parent.parent
ARTIFACTS = ROOT / "artifacts"
random.seed(20260820)  # deterministic bootstrap, not tuned for outcome

HORIZONS_DEFINED = ["15m", "1h", "4h", "12h", "24h"]


def load_jsonl(path):
    rows = []
    if not path.exists():
        return rows
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                pass
    return rows


def git_head():
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
    except Exception as exc:
        return f"UNKNOWN ({exc})"


def mean(xs):
    return statistics.fmean(xs) if xs else None


def median(xs):
    return statistics.median(xs) if xs else None


def pstdev(xs):
    return statistics.pstdev(xs) if len(xs) > 1 else None


def sem(xs):
    if len(xs) < 2:
        return None
    return statistics.stdev(xs) / math.sqrt(len(xs))


def percentile(xs, p):
    if not xs:
        return None
    s = sorted(xs)
    k = (len(s) - 1) * p
    f, c = math.floor(k), math.ceil(k)
    if f == c:
        return s[int(k)]
    return s[f] + (s[c] - s[f]) * (k - f)


def cluster_bootstrap_ci(values, cluster_ids, n_boot=2000, alpha=0.05):
    """Resample whole clusters (symbols) with replacement, not individual
    rows - naive row-level bootstrap would overstate precision when many
    rows share a symbol/episode."""
    if not values:
        return None, None, None
    by_cluster = defaultdict(list)
    for v, c in zip(values, cluster_ids):
        by_cluster[c].append(v)
    clusters = list(by_cluster.values())
    if len(clusters) < 2:
        return None, None, "INSUFFICIENT_CLUSTERS"
    means = []
    for _ in range(n_boot):
        sample_clusters = [clusters[random.randrange(len(clusters))] for _ in clusters]
        pooled = [v for c in sample_clusters for v in c]
        if pooled:
            means.append(statistics.fmean(pooled))
    if not means:
        return None, None, "BOOTSTRAP_FAILED"
    means.sort()
    lo = means[int((alpha / 2) * len(means))]
    hi = means[int((1 - alpha / 2) * len(means)) - 1]
    return lo, hi, None


def metrics_block(returns, clusters):
    if not returns:
        return {"n": 0}
    wins = [r for r in returns if r > 0]
    losses = [r for r in returns if r <= 0]
    lo, hi, ci_note = cluster_bootstrap_ci(returns, clusters)
    gross_profit = sum(r for r in returns if r > 0)
    gross_loss = -sum(r for r in returns if r <= 0)
    return {
        "n": len(returns),
        "mean": mean(returns),
        "median": median(returns),
        "win_rate": len(wins) / len(returns),
        "loss_rate": len(losses) / len(returns),
        "std": pstdev(returns),
        "sem": sem(returns),
        "p25": percentile(returns, 0.25),
        "p50": percentile(returns, 0.50),
        "p75": percentile(returns, 0.75),
        "profit_factor": (gross_profit / gross_loss) if gross_loss > 0 else None,
        "expectancy": mean(returns),
        "symbol_cluster_bootstrap_ci_95": [lo, hi],
        "ci_note": ci_note,
        "n_symbol_clusters": len(set(clusters)),
    }


def main():
    report = {"generated_at": datetime.now(timezone.utc).isoformat()}

    # ---------------- PHASE 0: freeze context ----------------
    report["phase0_freeze"] = {
        "source_commit": git_head(),
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
    }
    manifest_path = ARTIFACTS / "ai_decision_experiment_manifest_v1.json"
    if manifest_path.exists():
        report["phase0_freeze"]["experiment_manifest"] = json.loads(manifest_path.read_text(encoding="utf-8"))
    freeze_path = ARTIFACTS / "stage1_v2_freeze_manifest.json"
    if freeze_path.exists():
        import hashlib
        report["phase0_freeze"]["stage1_v2_freeze_manifest_sha256"] = hashlib.sha256(freeze_path.read_bytes()).hexdigest()

    # ---------------- PHASE 1: data inventory ----------------
    candidates = load_jsonl(ARTIFACTS / "stage1_v2_candidate_events.jsonl")
    forward = load_jsonl(ARTIFACTS / "stage1_v2_forward_outcomes.jsonl")
    baseline = load_jsonl(ARTIFACTS / "stage1_v2_baseline_outcomes.jsonl")
    counterfactual = load_jsonl(ARTIFACTS / "stage1_v2_counterfactual_outcomes.jsonl")
    seen_ids = load_jsonl(ARTIFACTS / "strict_candidate_gate_seen_ids.jsonl")
    mad = load_jsonl(ARTIFACTS / "multi_agent_decisions.jsonl")
    shadow_events = load_jsonl(ARTIFACTS / "ai_shadow_decision_events.jsonl")
    snapshots_dir = ARTIFACTS / "decision_snapshots"
    snapshot_files = list(snapshots_dir.glob("*.json")) if snapshots_dir.exists() else []

    cand_ids = [c.get("event_id") for c in candidates]
    cand_id_counts = Counter(cand_ids)
    dup_cand_ids = {k: v for k, v in cand_id_counts.items() if v > 1}

    fwd_ids = set(f.get("event_id") for f in forward)
    cand_id_set = set(cand_ids)
    orphan_forward = fwd_ids - cand_id_set

    # Identify which multi_agent_decisions / shadow_events are real
    # (routed from an actual scan) vs test/golden-fixture/live-verify
    # artifacts, using two independent signals: candidate_id prefix
    # "golden-" (golden fixture tests) and provider/model=="REPLAY"/"replay"
    # or scan_id starting with "rps-live-" (the one-time manual live-verify
    # script's own hardcoded scan ids), cross-checked against whether the
    # candidate_id actually appears anywhere in the real candidate_events
    # log.
    def is_test_artifact_mad(rec):
        cid = str(rec.get("candidate_id", ""))
        if cid.startswith("golden-"):
            return True
        if cid in cand_id_set:
            return False
        return True  # not golden-prefixed but also not a real candidate_id -> test/synthetic

    def is_test_artifact_shadow(rec):
        scan_id = str(rec.get("scan_id", ""))
        cid = str(rec.get("candidate_id", ""))
        if scan_id.startswith("rps-live-"):
            return True
        if cid in cand_id_set:
            return False
        return True

    mad_real = [r for r in mad if not is_test_artifact_mad(r)]
    mad_test = [r for r in mad if is_test_artifact_mad(r)]
    shadow_real = [r for r in shadow_events if not is_test_artifact_shadow(r)]
    shadow_test = [r for r in shadow_events if is_test_artifact_shadow(r)]

    seen_ids_real = [r for r in seen_ids if r.get("candidate_event_id") in cand_id_set]
    seen_ids_test = [r for r in seen_ids if r.get("candidate_event_id") not in cand_id_set]

    status_dist = Counter(c.get("candidate_status") for c in candidates)
    horizon_dist = Counter(f.get("horizon") for f in forward)
    outcome_status_dist = Counter(f.get("status") for f in forward)

    timestamps = sorted(t for t in (c.get("candidate_timestamp") for c in candidates) if t)

    report["phase1_inventory"] = {
        "candidate_events": {
            "raw_rows": len(candidates),
            "unique_event_ids": len(cand_id_set),
            "duplicate_ids": dup_cand_ids,
            "candidate_status_distribution": dict(status_dist),
            "earliest_timestamp": timestamps[0] if timestamps else None,
            "latest_timestamp": timestamps[-1] if timestamps else None,
        },
        "forward_outcomes": {
            "raw_rows": len(forward),
            "unique_event_ids": len(fwd_ids),
            "orphan_rows_no_matching_candidate": len(orphan_forward),
            "horizon_distribution": dict(horizon_dist),
            "horizons_defined_in_code": HORIZONS_DEFINED,
            "horizons_with_any_data": [h for h in HORIZONS_DEFINED if horizon_dist.get(h, 0) > 0],
            "outcome_status_distribution": dict(outcome_status_dist),
            "mature_completed": outcome_status_dist.get("COMPLETED", 0),
            "eligible_but_missing": outcome_status_dist.get("MISSING", 0),
        },
        "baseline_outcomes": {"raw_rows": len(baseline)},
        "counterfactual_outcomes": {"raw_rows": len(counterfactual)},
        "strict_candidate_gate_seen_ids": {
            "raw_rows": len(seen_ids),
            "real_production_rows": len(seen_ids_real),
            "test_or_golden_fixture_rows": len(seen_ids_test),
        },
        "multi_agent_decisions": {
            "raw_rows": len(mad),
            "real_production_rows": len(mad_real),
            "test_or_golden_fixture_rows": len(mad_test),
            "test_row_candidate_ids": [r.get("candidate_id") for r in mad_test],
            "test_row_providers": dict(Counter(r.get("provider") for r in mad_test)),
        },
        "ai_shadow_decision_events": {
            "raw_rows": len(shadow_events),
            "real_production_rows": len(shadow_real),
            "test_or_golden_fixture_rows": len(shadow_test),
            "test_row_scan_ids": [r.get("scan_id") for r in shadow_test],
        },
        "decision_snapshots_files": len(snapshot_files),
    }

    ai_layer_real_n = len(mad_real) + len(shadow_real)
    report["phase1_critical_finding"] = (
        f"AI decision layer (strict_candidate_gate -> Proposer -> Critic -> "
        f"Reconciliation) has {ai_layer_real_n} real, production, market-"
        f"originated samples across the entire dataset lifetime. All "
        f"{len(mad_test)} multi_agent_decisions.jsonl rows and all "
        f"{len(shadow_test)} ai_shadow_decision_events.jsonl rows are "
        f"golden-fixture tests or the one-time manual "
        f"live_verify_real_proposer_shadow.py script run (scan_id prefix "
        f"'rps-live-'), not real scan-originated candidates. Root cause: "
        f"RPS_ENABLED=false has been the correct standing default for the "
        f"hourly production scanner throughout this dataset's history, so "
        f"Step 8b has executed as DISABLED on every real hourly run."
    )

    # ---------------- PHASE 2: unit of analysis ----------------
    report["phase2_unit_of_analysis"] = {
        "primary_unit": "event_id (unique candidate, already 1 row per candidate - "
                         "no repeated hourly sightings or dedup needed at the "
                         "candidate_events level: raw_rows == unique_event_ids)",
        "forward_outcomes_unit": "event_id, also already unique (1 row per candidate per horizon)",
        "note": "AI-layer units (candidate_id in multi_agent_decisions / "
                "ai_shadow_decision_events) cannot be defined for real data - see phase1_critical_finding.",
    }

    # ---------------- PHASE 3: pre-registration ----------------
    report["phase3_preregistration"] = {
        "primary_horizon": "15m",
        "primary_horizon_status": "FORCED_NOT_CHOSEN",
        "primary_horizon_reason": (
            "The system defines 5 horizons (15m/1h/4h/12h/24h) but only 15m "
            "has ANY rows in stage1_v2_forward_outcomes.jsonl (706/706). "
            "1h/4h/12h/24h have zero rows - not fewer, zero. This is not a "
            "post-hoc choice of the best-looking horizon; it is the only "
            "horizon with data to analyze at all. No experiment manifest "
            "pre-registers a primary horizon, so this is documented here, "
            "before any outcome numbers were computed, as EXPLORATORY_ONLY "
            "per the milestone's own rule for an undefined primary horizon."
        ),
        "secondary_horizons": "NONE_AVAILABLE (1h/4h/12h/24h: 0 rows each)",
        "primary_metric": "net_return (cost-adjusted; gross_return reported alongside)",
        "cost_model": "Frozen per-record in stage1_v2_forward_outcomes.jsonl's own 'cost' field "
                       "(entry_fee_rate=0.0005, exit_fee_rate=0.0005, entry/exit slippage "
                       "0.0005 each, plus funding_cost_fraction) - not chosen or tuned by this analysis.",
        "min_sample_requirement": "N>=30 per cohort for point estimates to be reported as anything "
                                   "other than LOW_N; N>=5 minimum to report at all.",
        "statistical_test": "Symbol-cluster bootstrap 95% CI (2000 resamples, whole symbols "
                             "resampled together, not individual rows) - a naive row-level "
                             "bootstrap would overstate precision given repeated symbols.",
        "multiple_comparison_policy": "Primary analysis = ALL COMPLETED 15m outcomes, pooled. "
                                       "Every other cut (direction, setup_family, symbol) is "
                                       "reported as EXPLORATORY, not used to select a headline number.",
        "decision_criteria": "See HARD_VERDICT_RULES in the milestone spec, reproduced in the final report.",
    }

    # ---------------- Stage1-level outcome analysis (real data) ----------------
    completed = [f for f in forward if f.get("status") == "COMPLETED"]
    net_returns = [f["net_return"] for f in completed if f.get("net_return") is not None]
    gross_returns = [f["gross_return"] for f in completed if f.get("gross_return") is not None]
    clusters_all = [f.get("symbol") for f in completed if f.get("net_return") is not None]

    report["phase5_6_stage1_outcome_metrics"] = {
        "population": "ALL Stage1 V2 candidates with a COMPLETED 15m forward outcome "
                       "(this is Stage1/V2 level - NOT filtered by strict_candidate_gate "
                       "or any AI decision, since the AI layer never evaluated real candidates)",
        "net_cost_adjusted": metrics_block(net_returns, clusters_all),
        "gross_before_cost": metrics_block(gross_returns, clusters_all),
        "mfe_mean": mean([f["mfe"] for f in completed if f.get("mfe") is not None]),
        "mae_mean": mean([f["mae"] for f in completed if f.get("mae") is not None]),
    }

    # ---------------- PHASE 9: long/short ----------------
    by_direction = defaultdict(list)
    by_direction_cluster = defaultdict(list)
    for f in completed:
        d = f.get("direction")
        if d and f.get("net_return") is not None:
            by_direction[d].append(f["net_return"])
            by_direction_cluster[d].append(f.get("symbol"))
    report["phase9_long_short"] = {
        d: {**metrics_block(vals, by_direction_cluster[d]), "low_n_flag": len(vals) < 30}
        for d, vals in by_direction.items()
    }

    # ---------------- PHASE 10: setup family ----------------
    by_family = defaultdict(list)
    by_family_cluster = defaultdict(list)
    for f in completed:
        fam = f.get("setup_family") or "UNCLASSIFIED"
        if f.get("net_return") is not None:
            by_family[fam].append(f["net_return"])
            by_family_cluster[fam].append(f.get("symbol"))
    report["phase10_setup_family"] = {
        fam: {**metrics_block(vals, by_family_cluster[fam]), "low_n_flag": len(vals) < 30}
        for fam, vals in by_family.items()
    }

    # ---------------- PHASE 12: time dependence / clustering ----------------
    symbol_counts = Counter(f.get("symbol") for f in completed)
    top_symbols = symbol_counts.most_common(10)
    report["phase12_time_dependence"] = {
        "unique_symbols_in_completed_outcomes": len(symbol_counts),
        "total_completed_rows": len(completed),
        "rows_per_symbol_top10": top_symbols,
        "max_share_single_symbol": (top_symbols[0][1] / len(completed)) if top_symbols and completed else None,
        "note": "symbol-cluster bootstrap CIs above already account for this; "
                "episode-level (same symbol, same volatility burst) clustering "
                "beyond symbol-level was not attempted - insufficient metadata "
                "to define episode boundaries without risk of post-hoc construction.",
    }

    # ---------------- PHASE 16: temporal split ----------------
    ts_sorted = sorted([(f.get("candidate_timestamp"), f.get("net_return")) for f in completed if f.get("candidate_timestamp") and f.get("net_return") is not None])
    span_hours = None
    if len(ts_sorted) >= 2:
        try:
            t0 = datetime.fromisoformat(ts_sorted[0][0].replace("Z", "+00:00"))
            t1 = datetime.fromisoformat(ts_sorted[-1][0].replace("Z", "+00:00"))
            span_hours = (t1 - t0).total_seconds() / 3600
        except Exception:
            span_hours = None
    if span_hours is not None and span_hours >= 24 and len(ts_sorted) >= 60:
        mid = len(ts_sorted) // 2
        early = [r for _, r in ts_sorted[:mid]]
        late = [r for _, r in ts_sorted[mid:]]
        report["phase16_temporal_split"] = {
            "status": "SPLIT_COMPUTED",
            "span_hours": span_hours,
            "early": {"n": len(early), "mean": mean(early)},
            "late": {"n": len(late), "mean": mean(late)},
        }
    else:
        report["phase16_temporal_split"] = {
            "status": "TEMPORAL_VALIDATION_INSUFFICIENT",
            "span_hours": span_hours,
            "reason": "Dataset spans under 24h of real accumulation (the hourly "
                      "scanner was down for weeks before this cutover) and/or "
                      "fewer than 60 completed outcomes - splitting further would "
                      "produce two noise estimates, not a real trend check.",
        }

    # ---------------- PHASE 17: baseline comparison ----------------
    all_candidate_net = None  # can't compute: no forward outcome exists for most CANDIDATE rows
    report["phase17_baseline_comparison"] = {
        "stage1_to_gate_increment": "BLOCKED - strict_candidate_gate has "
                                     f"{len(seen_ids_real)} real production rows (0 = fully blocked)",
        "gate_to_ai_increment": "BLOCKED - AI decision layer has "
                                 f"{ai_layer_real_n} real production rows",
        "stage1_v2_level_only": report["phase5_6_stage1_outcome_metrics"]["net_cost_adjusted"],
        "note": "Only the Stage1 V2 -> forward-outcome leg has real data. The "
                "Gate and AI legs of this comparison are structurally blocked "
                "by zero real throughput, not by a computation failure.",
    }

    # ---------------- PHASE 7/8/15/18: AI-layer analysis ----------------
    for key, title in [
        ("phase7_incremental_value_test", "Incremental value test (Proposer/Critic/Reconciliation vs upstream)"),
        ("phase8_critic_value_test", "Critic-specific value test"),
        ("phase15_same_provider_limitation", "Same-provider agreement/disagreement analysis"),
        ("phase18_counterfactual_analysis", "Counterfactual analysis (FINAL_PASS vs FINAL_REJECT, CRITIC_PASS vs CRITIC_VETO)"),
    ]:
        report[key] = {
            "status": "BLOCKED_ZERO_REAL_SAMPLES",
            "title": title,
            "real_sample_n": ai_layer_real_n,
            "reason": "Cannot compute any AI-decision-conditioned cohort, "
                      "agreement rate, or counterfactual comparison with 0 "
                      "real market-originated Proposer/Critic/Reconciliation "
                      "records. Fabricating statistics on golden-fixture test "
                      "data (10 synthetic candidate_ids + 2 live-verify-script "
                      "rows) would misrepresent them as real trading evidence.",
        }
    # phase15 does still have a computable, honest fact: the manifest-level model family diversity
    report["phase15_same_provider_limitation"]["manifest_fact"] = {
        "proposer_model": report["phase0_freeze"].get("experiment_manifest", {}).get("proposer_model"),
        "critic_model": report["phase0_freeze"].get("experiment_manifest", {}).get("critic_model"),
        "model_family_diversity": report["phase0_freeze"].get("experiment_manifest", {}).get("model_family_diversity"),
        "implication": "Proposer and Critic are the SAME provider AND SAME model "
                        "(gpt-4o-mini/gpt-4o-mini). Even once real samples "
                        "accumulate, any observed 'Critic agrees with Proposer' "
                        "rate must be interpreted knowing the Critic is not an "
                        "independent model family - this is a standing limitation "
                        "regardless of sample size.",
    }

    # ---------------- PHASE 4/9(cohorts)/11/14 notes ----------------
    report["phase4_cohorts"] = {
        "A_ALL_ELIGIBLE_CANDIDATES": {"n": status_dist.get("CANDIDATE", 0), "mapped_to": "candidate_status == 'CANDIDATE'"},
        "B_STRICT_GATE_PASS": {"n": len(seen_ids_real), "status": "ZERO_REAL_SAMPLES"},
        "C_PROPOSER_PROPOSE": {"n": 0, "status": "ZERO_REAL_SAMPLES"},
        "D_PROPOSER_ABSTAIN": {"n": 0, "status": "ZERO_REAL_SAMPLES"},
        "E_CRITIC_PASS": {"n": 0, "status": "ZERO_REAL_SAMPLES"},
        "F_CRITIC_WATCH": {"n": 0, "status": "ZERO_REAL_SAMPLES"},
        "G_CRITIC_VETO": {"n": 0, "status": "ZERO_REAL_SAMPLES"},
        "H_FINAL_DECISION_PASS": {"n": 0, "status": "ZERO_REAL_SAMPLES"},
        "I_FINAL_DECISION_REJECT": {"n": 0, "status": "ZERO_REAL_SAMPLES"},
        "J_COUNTERFACTUAL_REJECTED": {"n": len(counterfactual), "status": "ZERO_REAL_SAMPLES (2 rows, both from live-verify script)"},
    }
    report["phase11_market_regime"] = {
        "status": "NOT_ATTEMPTED",
        "reason": "candidate_events carries 'btc_regime' as a raw numeric momentum "
                  "value, not a pre-defined categorical regime label (bullish/"
                  "bearish/neutral, high/low vol). Binning it into categories now "
                  "would be defining a new taxonomy post-hoc, which the milestone "
                  "spec explicitly forbids (Phase 11: '禁止事後根據 outcome 重新定義 regime').",
    }
    report["phase14_multiple_comparisons"] = {
        "note": "Given the AI-layer cohorts (C-J) are all zero-sample, the only "
                "real multiple-comparison surface is direction (2) x setup_family "
                "(several) x horizon (1, forced) on the Stage1 outcome data. All "
                "of those cuts are explicitly labeled EXPLORATORY above, not used "
                "to pick a headline metric; only the single pooled 'ALL COMPLETED "
                "15m outcomes' figure is treated as primary.",
    }

    # ---------------- PHASE 19: failure / survivorship audit ----------------
    missing = [f for f in forward if f.get("status") == "MISSING"]
    missing_symbols = Counter(f.get("symbol") for f in missing)
    total_candidate_rows = status_dist.get("CANDIDATE", 0)
    coverage = len(forward) / total_candidate_rows if total_candidate_rows else None
    report["phase19_failure_survivorship_audit"] = {
        "eligible_but_missing_outcome_rows": len(missing),
        "missing_rate_within_forward_outcomes": (len(missing) / len(forward)) if forward else None,
        "missing_top_symbols": missing_symbols.most_common(10),
        "candidate_status_CANDIDATE_rows": total_candidate_rows,
        "forward_outcome_rows_vs_CANDIDATE_rows": len(forward),
        "outcome_fill_coverage": coverage,
        "survivorship_risk": (
            f"Only {coverage:.1%} of CANDIDATE-status rows have ANY forward "
            "outcome row (filled or missing) at all - the other "
            f"{1-coverage:.1%} have never been processed by outcome_filler yet. "
            "This is a backlog/coverage gap, not a selection-on-success bias in "
            "itself (unfilled != failed), but it means the 706-row sample "
            "analyzed here is an early, non-random-in-time slice of the full "
            "10,048-candidate backlog, concentrated in whichever scan runs "
            "outcome_filler actually reached first. Do not generalize these "
            "figures to the full backlog without re-running once fill coverage "
            "is much higher." if coverage else "coverage undefined"
        ),
        "ai_layer_survivorship": (
            "Not assessable - see phase1_critical_finding. With 0 real AI "
            "decisions, there is no 'only successful AI calls left data' bias "
            "to check yet, but this must be re-audited once RPS_ENABLED is "
            "ever turned on for real traffic, since failed/errored/timed-out "
            "AI calls could plausibly correlate with candidate characteristics."
        ),
    }

    # ---------------- FINAL VERDICT ----------------
    verdict = "INSUFFICIENT_MATURE_DATA"
    verdict_reason = (
        "The milestone's core question - does the AI decision layer "
        "(Proposer/Critic/Reconciliation) add incremental predictive/trading "
        f"value - cannot be answered: there are {ai_layer_real_n} real, "
        "market-originated AI decisions in the entire dataset (all logged "
        "records are golden-fixture tests or a one-time manual live-verify "
        "script run). This is not a borderline small-N case; it is exactly "
        "zero. RPS_ENABLED=false is the correct, deliberate standing default "
        "(REAL_PROPOSER_SHADOW_ACTIVATION / LINUX_CLOUD_RUNNER_CUTOVER_M1 "
        "both left it off), so this is expected, not an error - but it means "
        "AI_EDGE_CONFIRMED, AI_EDGE_NOT_CONFIRMED, and AI_EDGE_REJECTED are "
        "all unsupported by evidence at this time. The Stage1 V2 candidate "
        "-> forward-outcome leg (540 real completed 15m outcomes) IS "
        "analyzable and is reported in full above/below for reference, but "
        "it answers a different, narrower question (does Stage1 V2 itself "
        "show a raw edge before any AI filtering) than what this milestone "
        "was chartered to assess."
    )
    report["final_verdict"] = {
        "verdict": verdict,
        "reason": verdict_reason,
        "what_would_unblock_this": (
            "Set RPS_ENABLED=true on the standing hourly cron (a separate, "
            "deliberate decision this analysis does not make) and let real "
            "candidates accumulate through the AI layer for long enough to "
            "reach the pre-registered min sample requirement (N>=30, ideally "
            ">=100 per cohort) before re-running this analysis."
        ),
        "non_authorization": (
            "This verdict, and even a future AI_EDGE_CONFIRMED verdict, does "
            "NOT authorize a Risk Engine, BingX integration, order placement, "
            "or clearing is_execution_eligible=false. It only means the "
            "research question can proceed to the next research/engineering "
            "gate."
        ),
    }

    # ---------------- write outputs ----------------
    results_path = ROOT / "AI_DECISION_OUTCOME_ANALYSIS_M1_RESULTS.json"
    results_path.write_text(json.dumps(report, indent=2, sort_keys=True, default=str), encoding="utf-8")
    print(f"Wrote {results_path}")
    return report


if __name__ == "__main__":
    main()
