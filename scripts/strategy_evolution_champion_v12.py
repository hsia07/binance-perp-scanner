#!/usr/bin/env python3
"""v12 Champion Selection: expectancy x confidence x robustness.

Research only. No order placement. Final holdout is never read.

Evolution occurs only before freeze_utc. At freeze, a fixed mature top-K pool is
selected by a confidence-aware champion score. DNA is then immutable during the
validation period. The exact same protocol runs on real and monthly-shuffled null
worlds. Certification requires frozen-validation evidence plus beating the null
champion distribution.
"""
from __future__ import annotations

import csv
import json
import math
import random
import statistics
from collections import Counter, defaultdict
from pathlib import Path

import strategy_evolution_ecology_v6 as base
import strategy_evolution_freeze_validation_v11 as v11

SPEC = Path("research_specs/strategy_evolution_champion_v12.json")
INPUT = Path("backtest_results/structure_v3_7/candidate_trades_v37.csv")
OUT = Path("backtest_results/strategy_evolution_champion_v12")


def median(xs):
    xs = [x for x in xs if x is not None]
    return statistics.median(xs) if xs else None


def percentile(xs, q):
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    idx = max(0, min(len(xs) - 1, math.ceil(float(q) * len(xs)) - 1))
    return xs[idx]


def make_org(oid, island, genome, birth_idx, parents=None, generation=0):
    return {
        "id": oid,
        "island": island,
        "genome": dict(genome),
        "birth_idx": birth_idx,
        "parents": parents or [],
        "generation": generation,
        "age": 0,
        "outcomes": [],
        "cluster_means": [],
        "season_sums": [],
        "trades": 0,
        "sum_r": 0.0,
    }


def max_drawdown(xs):
    eq = peak = dd = 0.0
    for x in xs:
        eq += x
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
    return dd


def profit_factor(xs, cap=999.0):
    wins = sum(x for x in xs if x > 0)
    losses = -sum(x for x in xs if x < 0)
    if losses <= 1e-12:
        return cap if wins > 0 else 0.0
    return wins / losses


def apply_season(pop, rows):
    cluster_hours = float(_ACTIVE_FIT["cluster_hours"])
    cluster_ms = int(cluster_hours * 3600 * 1000)
    for o in pop:
        o["age"] += 1
        vals = []
        clusters = defaultdict(list)
        for r in rows:
            if not base.eligible(r, o["genome"]):
                continue
            rr = base.f(r.get("net_r"))
            if rr is None:
                continue
            vals.append(rr)
            t = base.i(r.get("entry_t"))
            clusters[t // cluster_ms].append(rr)
        o["outcomes"].extend(vals)
        o["cluster_means"].extend(sum(v) / len(v) for v in clusters.values() if v)
        o["trades"] += len(vals)
        o["sum_r"] += sum(vals)
        o["season_sums"].append(sum(vals) if vals else None)


def champion_metrics(o, grammar, fit):
    xs = list(o.get("outcomes", []))
    clusters = list(o.get("cluster_means", []))
    n = len(xs)
    n_eff = len(clusters)

    wins = [x for x in xs if x > 0]
    losses = [-x for x in xs if x < 0]
    zeros = n - len(wins) - len(losses)
    win_rate = len(wins) / n if n else 0.0
    loss_rate = len(losses) / n if n else 0.0
    zero_rate = zeros / n if n else 0.0
    avg_win = sum(wins) / len(wins) if wins else 0.0
    avg_loss = sum(losses) / len(losses) if losses else 0.0
    expectancy = win_rate * avg_win - loss_rate * avg_loss

    prior = int(fit["prior_effective_clusters"])
    cluster_sum = sum(clusters)
    cluster_expectancy = cluster_sum / n_eff if n_eff else 0.0
    shrunk = cluster_sum / (n_eff + prior) if (n_eff + prior) else 0.0
    if n_eff >= 2:
        sd = statistics.stdev(clusters)
    elif n_eff == 1:
        sd = max(abs(clusters[0]), 1.0)
    else:
        sd = 1.0
    se = sd / math.sqrt(max(1, n_eff))
    lcb = shrunk - float(fit["lcb_z"]) * se

    half = float(fit["confidence_half_life_effective_n"])
    confidence = n_eff / (n_eff + half) if n_eff else 0.0
    pf = profit_factor(xs, float(fit["pf_cap"]))
    dd = max_drawdown(xs)
    traded = [x for x in o.get("season_sums", []) if x is not None]
    pos_frac = sum(x > 0 for x in traded) / len(traded) if traded else 0.0
    complexity = base.active_complexity(o["genome"], grammar)
    safe_pf = max(1e-6, min(float(fit["pf_cap"]), pf))

    score = (
        float(fit["lcb_weight"]) * lcb
        + float(fit["confidence_expectancy_weight"]) * confidence * expectancy
        + float(fit["confidence_log_pf_weight"]) * confidence * math.log(safe_pf)
        + float(fit["confidence_stability_weight"]) * confidence * (2.0 * pos_frac - 1.0)
        + float(fit["confidence_bonus_weight"]) * confidence
        - float(fit["drawdown_penalty"]) * dd
        - float(fit["complexity_penalty"]) * complexity
    )

    return {
        "n": n,
        "effective_n": n_eff,
        "confidence": confidence,
        "win_rate": win_rate,
        "loss_rate": loss_rate,
        "zero_rate": zero_rate,
        "avg_win_r": avg_win,
        "avg_loss_r": avg_loss,
        "expectancy_r": expectancy,
        "cluster_expectancy_r": cluster_expectancy,
        "shrunk_cluster_expectancy_r": shrunk,
        "lcb_expectancy_r": lcb,
        "pf": pf,
        "max_dd_r": dd,
        "positive_season_fraction": pos_frac,
        "complexity": complexity,
        "sum_r": sum(xs),
        "score": score,
    }


def evaluate_genome(o, val_rows, spec):
    test = make_org(o["id"], o["island"], o["genome"], 0, o.get("parents"), o.get("generation", 0))
    by_month = defaultdict(list)
    for r in val_rows:
        by_month[base.month_key(base.i(r.get("entry_t")))].append(r)
    for k in sorted(by_month):
        apply_season([test], by_month[k])
    return champion_metrics(test, spec["genome"], spec["champion_fitness"])


def evidence_pass(m, gate):
    return (
        m["n"] >= int(gate["minimum_validation_trades"])
        and m["effective_n"] >= int(gate["minimum_effective_n"])
        and m["avg_loss_r"] >= 0.0
        and m["expectancy_r"] >= float(gate["minimum_avg_r"])
        and m["pf"] >= float(gate["minimum_pf"])
        and m["max_dd_r"] <= float(gate["maximum_drawdown_r"])
    )


def monthly_null_rows(rows, seed):
    return v11.monthly_null_rows(rows, seed)


def build_engine_spec(spec):
    e = dict(spec)
    e["fitness"] = dict(spec["champion_fitness"])
    e["freeze_selection"] = {
        "minimum_evolution_trades": int(spec["freeze_selection"]["minimum_evolution_trades"]),
        "minimum_age_seasons": int(spec["freeze_selection"]["minimum_age_seasons"]),
        "top_unique_genomes_per_world": int(spec["freeze_selection"]["preselect_unique_genomes_per_world"]),
    }
    return e


def run_world(all_rows, spec, world_type, run_idx):
    base_seed = int(spec["worlds"]["base_seed"])
    seed = base_seed + run_idx + (0 if world_type == "real" else 100000)
    rows = all_rows if world_type == "real" else monthly_null_rows(all_rows, seed + 777777)
    evo_start = base.ms(spec["evolution_start_utc"])
    freeze_t = base.ms(spec["freeze_utc"])
    val_end = base.ms(spec["validation_end_utc"])
    evo_rows = [r for r in rows if evo_start <= base.i(r.get("entry_t")) < freeze_t]
    val_rows = [r for r in rows if freeze_t <= base.i(r.get("entry_t")) < val_end]

    engine_spec = build_engine_spec(spec)
    frozen_pre, stats = v11.evolve(evo_rows, engine_spec, seed)
    ranked = []
    min_eff = int(spec["freeze_selection"]["minimum_effective_n_for_champion_pool"])
    for o in frozen_pre:
        em = champion_metrics(o, spec["genome"], spec["champion_fitness"])
        if em["effective_n"] < min_eff:
            continue
        ranked.append((em["score"], o, em))
    ranked.sort(key=lambda x: x[0], reverse=True)
    ranked = ranked[: int(spec["freeze_selection"]["top_champions_per_world"])]

    evaluated = []
    for _, o, em in ranked:
        vm = evaluate_genome(o, val_rows, spec)
        evaluated.append({
            "genome": o["genome"],
            "generation": o.get("generation", 0),
            "evolution": em,
            "validation": vm,
            "evidence_pass": evidence_pass(vm, spec["validation_evidence_gate"]),
        })
    evaluated.sort(key=lambda x: x["validation"]["score"], reverse=True)
    best_any = evaluated[0] if evaluated else None
    evidence = [x for x in evaluated if x["evidence_pass"]]
    best_evidence = evidence[0] if evidence else None
    return {
        "world": world_type,
        "run_idx": run_idx,
        "seed": seed,
        "evolution_rows": len(evo_rows),
        "validation_rows": len(val_rows),
        "champion_pool_count": len(ranked),
        "validation_evidence_pass_count": len(evidence),
        "best_validation_score": best_any["validation"]["score"] if best_any else None,
        "best_validation_n": best_any["validation"]["n"] if best_any else None,
        "best_validation_effective_n": best_any["validation"]["effective_n"] if best_any else None,
        "best_validation_expectancy_r": best_any["validation"]["expectancy_r"] if best_any else None,
        "best_validation_pf": best_any["validation"]["pf"] if best_any else None,
        "best_evidence_score": best_evidence["validation"]["score"] if best_evidence else None,
        "top": evaluated[:5],
        **stats,
    }


def gene_frequency(items):
    c = Counter()
    total = 0
    for item in items:
        total += 1
        for k, v in item["genome"].items():
            c[f"{k}={json.dumps(v, sort_keys=True)}"] += 1
    return c, total


def main():
    global _ACTIVE_FIT
    spec = json.loads(SPEC.read_text(encoding="utf-8"))
    _ACTIVE_FIT = spec["champion_fitness"]

    # Monkeypatch v11's evolutionary machinery with v12's organism accounting and score.
    v11.make_org = make_org
    v11.apply_season = apply_season
    v11.metrics = champion_metrics

    start = base.ms(spec["evolution_start_utc"])
    end = base.ms(spec["validation_end_utc"])
    with INPUT.open(newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    rows = [r for r in rows if start <= base.i(r.get("entry_t")) < end]
    rows.sort(key=lambda r: base.i(r.get("entry_t")))

    real = [run_world(rows, spec, "real", i) for i in range(int(spec["worlds"]["real_seed_count"]))]
    null = [run_world(rows, spec, "null", i) for i in range(int(spec["worlds"]["null_seed_count"]))]

    null_best = [x["best_validation_score"] for x in null if x["best_validation_score"] is not None]
    q = float(spec["champion_certification"]["null_percentile"])
    null_q = percentile(null_best, q)
    null_95 = percentile(null_best, 0.95)
    null_median = median(null_best)

    certified = []
    for run in real:
        for item in run["top"]:
            if not item["evidence_pass"]:
                continue
            s = item["validation"]["score"]
            p = (1 + sum(x >= s for x in null_best)) / (1 + len(null_best)) if null_best else None
            passes_null = null_q is not None and s > null_q
            passes_p = p is not None and p <= float(spec["champion_certification"]["maximum_empirical_p"])
            if passes_null and passes_p:
                certified.append({
                    "run_idx": run["run_idx"],
                    "seed": run["seed"],
                    "empirical_p": p,
                    "null_threshold": null_q,
                    **item,
                })
    certified.sort(key=lambda x: x["validation"]["score"], reverse=True)

    real_best = [x["best_validation_score"] for x in real if x["best_validation_score"] is not None]
    real_evidence = [x["best_evidence_score"] for x in real if x["best_evidence_score"] is not None]
    real_top_items = [item for r in real for item in r["top"]]
    null_top_items = [item for r in null for item in r["top"]]
    rc, rt = gene_frequency(real_top_items)
    nc, nt = gene_frequency(null_top_items)
    genes = sorted(set(rc) | set(nc))
    diffs = []
    for g in genes:
        rf = rc[g] / rt if rt else 0.0
        nf = nc[g] / nt if nt else 0.0
        diffs.append({"gene": g, "real_frequency": rf, "null_frequency": nf, "difference": rf - nf})
    diffs.sort(key=lambda x: abs(x["difference"]), reverse=True)

    summary = {
        "version": spec["version"],
        "research_only": True,
        "final_holdout_read": False,
        "development_rows": len(rows),
        "real": {
            "runs": len(real),
            "median_best_validation_score": median(real_best),
            "median_best_evidence_score": median(real_evidence),
            "runs_with_evidence_pass": sum(x["validation_evidence_pass_count"] > 0 for x in real),
            "median_champion_pool_count": median([x["champion_pool_count"] for x in real]),
        },
        "null": {
            "runs": len(null),
            "median_best_validation_score": null_median,
            "p95_best_validation_score": null_95,
            "p99_best_validation_score": null_q,
            "runs_with_evidence_pass": sum(x["validation_evidence_pass_count"] > 0 for x in null),
            "median_champion_pool_count": median([x["champion_pool_count"] for x in null]),
        },
        "certified_champion_count": len(certified),
        "certified_world_count": len({x["run_idx"] for x in certified}),
        "best_certified_champion": certified[0] if certified else None,
        "top_gene_frequency_differences": diffs[:30],
        "anti_overfit": spec["anti_overfit"],
    }

    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True), encoding="utf-8")
    (OUT / "worlds.json").write_text(json.dumps({"real": real, "null": null}, indent=2, sort_keys=True), encoding="utf-8")
    (OUT / "certified_champions.json").write_text(json.dumps(certified, indent=2, sort_keys=True), encoding="utf-8")
    with (OUT / "gene_presence_diff.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["gene", "real_frequency", "null_frequency", "difference"])
        w.writeheader()
        w.writerows(diffs)

    report = [
        "# Strategy Evolution Champion v12",
        "",
        "Final Holdout was not read.",
        "",
        f"- Development rows: **{len(rows)}**",
        f"- Real worlds: **{len(real)}**",
        f"- Null worlds: **{len(null)}**",
        f"- Real median best validation score: **{summary['real']['median_best_validation_score']}**",
        f"- Null median best validation score: **{null_median}**",
        f"- Null 95th percentile champion score: **{null_95}**",
        f"- Null 99th percentile champion score: **{null_q}**",
        f"- Real worlds with evidence-pass candidate: **{summary['real']['runs_with_evidence_pass']}**",
        f"- Null worlds with evidence-pass candidate: **{summary['null']['runs_with_evidence_pass']}**",
        f"- Certified champions: **{len(certified)}** across **{summary['certified_world_count']}** real worlds",
        "",
        "Champion score uses expectancy derived from win rate + average win/loss, effective-N confidence from 6h market-event clusters, LCB expectancy, stability, PF, drawdown and complexity.",
    ]
    (OUT / "REPORT.md").write_text("\n".join(report) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2, sort_keys=True), flush=True)


_ACTIVE_FIT = {
    "cluster_hours": 6,
    "prior_effective_clusters": 8,
    "confidence_half_life_effective_n": 12,
    "lcb_z": 1.0,
    "pf_cap": 3.0,
    "lcb_weight": 0.55,
    "confidence_expectancy_weight": 0.20,
    "confidence_log_pf_weight": 0.10,
    "confidence_stability_weight": 0.10,
    "confidence_bonus_weight": 0.05,
    "drawdown_penalty": 0.020,
    "complexity_penalty": 0.010,
}


if __name__ == "__main__":
    main()
