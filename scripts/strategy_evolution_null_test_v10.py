#!/usr/bin/env python3
"""Frozen v10 evolutionary filter-search validity test.

Research only. No order placement. Final holdout is never read.

The experiment runs the exact same forward-only evolutionary engine on:
  1) REAL development rows; and
  2) NULL rows where net_r is shuffled within each UTC month.

Unlike ecology v6-v9, organisms do not randomly compete for executions. Every
organism sees every current-season trade matching its genome. Scarcity is only
population space: weak organisms are culled and offspring fill finite slots.
"""
from __future__ import annotations

import csv
import json
import math
import random
import statistics
from collections import Counter, defaultdict
from copy import deepcopy
from pathlib import Path

import strategy_evolution_ecology_v6 as base

SPEC = Path("research_specs/strategy_evolution_null_test_v10.json")
INPUT = Path("backtest_results/structure_v3_7/candidate_trades_v37.csv")
OUT = Path("backtest_results/strategy_evolution_null_test_v10")


def median(xs):
    return statistics.median(xs) if xs else None


def make_org(org_id, island, genome, birth_idx):
    return {
        "id": org_id,
        "island": island,
        "genome": dict(genome),
        "birth_idx": int(birth_idx),
        "age": 0,
        "outcomes": [],
        "season_sums": [],
        "trades": 0,
        "sum_r": 0.0,
        "early_trades": 0,
        "early_sum_r": 0.0,
        "late_trades": 0,
        "late_sum_r": 0.0,
        "parents": [],
        "generation": 0,
    }


def max_drawdown(outcomes):
    eq = 0.0
    peak = 0.0
    dd = 0.0
    for r in outcomes:
        eq += r
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
    return dd


def profit_factor(outcomes, cap=999.0):
    wins = sum(x for x in outcomes if x > 0)
    losses = -sum(x for x in outcomes if x < 0)
    if losses <= 1e-12:
        return cap if wins > 0 else 0.0
    return wins / losses


def org_metrics(o, grammar, fit):
    xs = o["outcomes"]
    n = len(xs)
    prior = int(fit["prior_zero_r_trades"])
    avg = (sum(xs) / n) if n else 0.0
    shrunk_avg = sum(xs) / (n + prior) if (n + prior) else 0.0
    if n >= 2:
        sd = statistics.stdev(xs)
    elif n == 1:
        sd = abs(xs[0])
    else:
        sd = 1.0
    se = sd / math.sqrt(max(1, n + prior))
    lcb = shrunk_avg - float(fit["lcb_z"]) * se
    pf = profit_factor(xs, float(fit["pf_cap"]))
    dd = max_drawdown(xs)
    traded_seasons = [x for x in o["season_sums"] if x is not None]
    pos_frac = (sum(x > 0 for x in traded_seasons) / len(traded_seasons)) if traded_seasons else 0.0
    complexity = base.active_complexity(o["genome"], grammar)
    activity = min(1.0, n / float(fit["activity_full_credit_trades"]))
    safe_pf = max(1e-6, min(float(fit["pf_cap"]), pf))
    score = (
        float(fit["lcb_avg_r_weight"]) * lcb
        + float(fit["log_pf_weight"]) * math.log(safe_pf)
        + float(fit["positive_season_weight"]) * (2.0 * pos_frac - 1.0)
        + float(fit["activity_weight"]) * activity
        - float(fit["drawdown_penalty"]) * dd
        - float(fit["complexity_penalty"]) * complexity
    )
    return {
        "n": n,
        "avg_r": avg,
        "shrunk_avg_r": shrunk_avg,
        "lcb_avg_r": lcb,
        "pf": pf,
        "max_dd_r": dd,
        "positive_season_fraction": pos_frac,
        "complexity": complexity,
        "score": score,
    }


def dominates(a, b):
    # Larger is better for every transformed objective.
    va = (a["avg_r"], min(a["pf"], 3.0), -a["max_dd_r"], a["positive_season_fraction"], -a["complexity"], min(a["n"], 50))
    vb = (b["avg_r"], min(b["pf"], 3.0), -b["max_dd_r"], b["positive_season_fraction"], -b["complexity"], min(b["n"], 50))
    return all(x >= y for x, y in zip(va, vb)) and any(x > y for x, y in zip(va, vb))


def pareto_front(items):
    out = []
    for idx, a in enumerate(items):
        beaten = False
        for jdx, b in enumerate(items):
            if idx != jdx and dominates(b["metrics"], a["metrics"]):
                beaten = True
                break
        if not beaten:
            out.append(a)
    return out


def monthly_null_rows(rows, seed):
    rng = random.Random(seed)
    out = [dict(r) for r in rows]
    groups = defaultdict(list)
    for idx, r in enumerate(out):
        groups[base.month_key(base.i(r.get("entry_t")))].append(idx)
    for idxs in groups.values():
        vals = [out[i].get("net_r") for i in idxs]
        rng.shuffle(vals)
        for i, v in zip(idxs, vals):
            out[i]["net_r"] = v
    return out


def unique_random_genome(grammar, rng, seen):
    for _ in range(10000):
        g = base.random_genome(grammar, rng)
        s = base.signature(g)
        if s not in seen:
            seen.add(s)
            return g
    raise RuntimeError("Could not generate unique genome")


def eligible_rows_for_org(season_rows, org):
    return [r for r in season_rows if base.eligible(r, org["genome"])]


def candidate_gate(o, gate):
    return (
        o["trades"] >= int(gate["minimum_total_trades"])
        and o["early_trades"] >= int(gate["minimum_early_trades"])
        and o["late_trades"] >= int(gate["minimum_late_trades"])
        and o["age"] >= int(gate["minimum_age_seasons"])
        and o["early_sum_r"] > 0
        and o["late_sum_r"] > 0
    )


def breed_child(org_id, island_idx, parents, grammar, eco, rng, birth_idx, seen_island):
    p1 = rng.choice(parents)
    p2 = rng.choice([x for x in parents if x["id"] != p1["id"]]) if len(parents) > 1 and rng.random() < float(eco["crossover_probability"]) else None
    for _ in range(200):
        g = base.crossover(p1["genome"], p2["genome"], rng) if p2 else dict(p1["genome"])
        g = base.mutate(g, grammar, rng, float(eco["mutation_probability_per_gene"]))
        sig = base.signature(g)
        if sig not in seen_island:
            child = make_org(org_id, island_idx, g, birth_idx)
            child["parents"] = [p1["id"]] + ([p2["id"]] if p2 else [])
            child["generation"] = max(p1["generation"], p2["generation"] if p2 else p1["generation"]) + 1
            seen_island.add(sig)
            return child
    return None


def migrate_genes(islands, next_id, grammar, eco, fit, rng, birth_idx):
    count = int(eco["migrants_per_island"])
    if count <= 0 or len(islands) <= 1:
        return next_id, 0
    migrants = []
    for pop in islands:
        ranked = sorted(pop, key=lambda o: org_metrics(o, grammar, fit)["score"], reverse=True)
        migrants.append(ranked[:count])
    inserted = 0
    for src_idx, srcs in enumerate(migrants):
        target_idx = (src_idx + 1) % len(islands)
        pop = islands[target_idx]
        seen = {base.signature(o["genome"]) for o in pop}
        for src in srcs:
            if base.signature(src["genome"]) in seen:
                continue
            worst = min(pop, key=lambda o: org_metrics(o, grammar, fit)["score"])
            pop.remove(worst)
            child = make_org(next_id, target_idx, src["genome"], birth_idx)
            child["parents"] = [src["id"]]
            child["generation"] = src["generation"] + 1
            pop.append(child)
            seen.add(base.signature(child["genome"]))
            next_id += 1
            inserted += 1
    return next_id, inserted


def run_world(rows, spec, world_type, run_idx):
    eco = spec["ecology"]
    fit = spec["fitness"]
    grammar = spec["genome"]
    gate = spec["final_candidate_gate"]
    base_seed = int(spec["worlds"]["base_seed"])
    evo_seed = base_seed + run_idx + (0 if world_type == "real" else 100000)
    rng = random.Random(evo_seed)
    work_rows = rows if world_type == "real" else monthly_null_rows(rows, evo_seed + 777777)

    seasons = defaultdict(list)
    for r in work_rows:
        seasons[base.month_key(base.i(r.get("entry_t")))].append(r)
    keys = sorted(seasons)
    midpoint = base.ms(spec["development_start_utc"]) + (base.ms(spec["development_end_utc"]) - base.ms(spec["development_start_utc"])) // 2

    islands_n = int(eco["islands"])
    cap = int(eco["population_per_island"])
    next_id = 1
    global_seen = set()
    islands = []
    for island_idx in range(islands_n):
        pop = []
        while len(pop) < cap:
            g = unique_random_genome(grammar, rng, global_seen)
            pop.append(make_org(next_id, island_idx, g, 0))
            next_id += 1
        islands.append(pop)

    births = islands_n * cap
    culls = 0
    migrations = 0
    max_generation = 0

    for sidx, sk in enumerate(keys):
        sr = seasons[sk]
        for island_idx, pop in enumerate(islands):
            for o in pop:
                o["age"] += 1
                matched = eligible_rows_for_org(sr, o)
                season_sum = None
                if matched:
                    season_sum = 0.0
                    for r in matched:
                        rr = base.f(r.get("net_r"))
                        if rr is None:
                            continue
                        o["outcomes"].append(rr)
                        o["trades"] += 1
                        o["sum_r"] += rr
                        season_sum += rr
                        if base.i(r.get("entry_t")) < midpoint:
                            o["early_trades"] += 1
                            o["early_sum_r"] += rr
                        else:
                            o["late_trades"] += 1
                            o["late_sum_r"] += rr
                o["season_sums"].append(season_sum)

            aged = [o for o in pop if o["age"] > int(eco["grace_seasons"])]
            target_culls = min(len(aged), int(round(cap * float(eco["cull_fraction_per_season"]))))
            if target_culls > 0:
                aged_sorted = sorted(aged, key=lambda o: org_metrics(o, grammar, fit)["score"])
                doomed = set(o["id"] for o in aged_sorted[:target_culls])
                pop[:] = [o for o in pop if o["id"] not in doomed]
                culls += len(doomed)

            while len(pop) < cap:
                eligible_parents = [o for o in pop if o["trades"] >= int(eco["minimum_parent_trades"])]
                if eligible_parents:
                    ranked = sorted(eligible_parents, key=lambda o: org_metrics(o, grammar, fit)["score"], reverse=True)
                    nparents = max(1, int(math.ceil(len(ranked) * float(eco["elite_parent_fraction"]))))
                    parents = ranked[:nparents]
                    seen_island = {base.signature(o["genome"]) for o in pop}
                    child = breed_child(next_id, island_idx, parents, grammar, eco, rng, sidx + 1, seen_island)
                else:
                    child = None
                if child is None:
                    seen_island = {base.signature(o["genome"]) for o in pop}
                    g = unique_random_genome(grammar, rng, seen_island)
                    child = make_org(next_id, island_idx, g, sidx + 1)
                pop.append(child)
                max_generation = max(max_generation, child["generation"])
                next_id += 1
                births += 1

        if (sidx + 1) % int(eco["migration_every_seasons"]) == 0:
            next_id, moved = migrate_genes(islands, next_id, grammar, eco, fit, rng, sidx + 1)
            births += moved
            migrations += moved
            if moved:
                max_generation = max(max_generation, max(o["generation"] for pop in islands for o in pop))

    final_pop = [o for pop in islands for o in pop]
    evaluated = []
    for o in final_pop:
        m = org_metrics(o, grammar, fit)
        if candidate_gate(o, gate):
            evaluated.append({"org": o, "metrics": m})
    front = pareto_front(evaluated) if evaluated else []
    ranking_pool = front if front else evaluated
    ranking_pool = sorted(ranking_pool, key=lambda x: x["metrics"]["score"], reverse=True)
    top_n = int(gate["top_unique_per_seed_for_gene_frequency"])
    top = ranking_pool[:top_n]

    all_ranked = sorted(
        ({"org": o, "metrics": org_metrics(o, grammar, fit)} for o in final_pop),
        key=lambda x: x["metrics"]["score"],
        reverse=True,
    )
    best = all_ranked[0] if all_ranked else None
    return {
        "world_type": world_type,
        "run_idx": run_idx,
        "seed": evo_seed,
        "births": births,
        "culls": culls,
        "migrations": migrations,
        "max_generation": max_generation,
        "candidate_count": len(evaluated),
        "pareto_count": len(front),
        "best_score": best["metrics"]["score"] if best else None,
        "best_metrics": best["metrics"] if best else None,
        "best_genome": best["org"]["genome"] if best else None,
        "selected": [
            {
                "genome": x["org"]["genome"],
                "generation": x["org"]["generation"],
                "age": x["org"]["age"],
                "trades": x["org"]["trades"],
                "early_sum_r": x["org"]["early_sum_r"],
                "late_sum_r": x["org"]["late_sum_r"],
                "metrics": x["metrics"],
            }
            for x in top
        ],
    }


def gene_stats(runs, grammar):
    selected = [x for run in runs for x in run["selected"]]
    total = len(selected)
    out = {}
    for gene in grammar:
        value_counts = Counter(json.dumps(x["genome"][gene], sort_keys=True) for x in selected)
        seed_presence = Counter()
        for run in runs:
            vals = set(json.dumps(x["genome"][gene], sort_keys=True) for x in run["selected"])
            for v in vals:
                seed_presence[v] += 1
        out[gene] = {
            "selected_value_fraction": {k: (v / total if total else 0.0) for k, v in sorted(value_counts.items())},
            "seed_presence_fraction": {k: v / len(runs) for k, v in sorted(seed_presence.items())},
        }
    return out


def aggregate_runs(runs):
    return {
        "runs": len(runs),
        "median_best_score": median([x["best_score"] for x in runs if x["best_score"] is not None]),
        "median_candidate_count": median([x["candidate_count"] for x in runs]),
        "median_pareto_count": median([x["pareto_count"] for x in runs]),
        "median_max_generation": median([x["max_generation"] for x in runs]),
        "runs_with_candidates": sum(x["candidate_count"] > 0 for x in runs),
        "runs_with_selected": sum(bool(x["selected"]) for x in runs),
    }


def differential_gene_values(real_stats, null_stats):
    rows = []
    for gene in real_stats:
        rv = real_stats[gene]["seed_presence_fraction"]
        nv = null_stats.get(gene, {}).get("seed_presence_fraction", {})
        for value in set(rv) | set(nv):
            r = rv.get(value, 0.0)
            n = nv.get(value, 0.0)
            rows.append({"gene": gene, "value": value, "real_seed_presence": r, "null_seed_presence": n, "delta": r - n})
    rows.sort(key=lambda x: abs(x["delta"]), reverse=True)
    return rows


def main():
    spec = json.loads(SPEC.read_text(encoding="utf-8"))
    start_ms = base.ms(spec["development_start_utc"])
    end_ms = base.ms(spec["development_end_utc"])
    with INPUT.open(newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    rows = [r for r in rows if start_ms <= base.i(r.get("entry_t")) < end_ms]
    rows.sort(key=lambda r: base.i(r.get("entry_t")))
    if not rows:
        raise SystemExit("No development rows")

    real_n = int(spec["worlds"]["real_seed_count"])
    null_n = int(spec["worlds"]["null_seed_count"])
    real_runs = [run_world(rows, spec, "real", i) for i in range(real_n)]
    null_runs = [run_world(rows, spec, "null", i) for i in range(null_n)]
    real_gene = gene_stats(real_runs, spec["genome"])
    null_gene = gene_stats(null_runs, spec["genome"])
    real_agg = aggregate_runs(real_runs)
    null_agg = aggregate_runs(null_runs)
    real_median = real_agg["median_best_score"]
    null_scores = [x["best_score"] for x in null_runs if x["best_score"] is not None]
    empirical_p = ((1 + sum(x >= real_median for x in null_scores)) / (1 + len(null_scores))) if real_median is not None and null_scores else None

    summary = {
        "version": spec["version"],
        "engine_frozen_before_first_result": bool(spec["engine_frozen_before_first_result"]),
        "research_only": True,
        "final_holdout_read": False,
        "development_rows": len(rows),
        "real": real_agg,
        "null": null_agg,
        "median_best_score_effect_real_minus_null": (real_agg["median_best_score"] - null_agg["median_best_score"]) if real_agg["median_best_score"] is not None and null_agg["median_best_score"] is not None else None,
        "empirical_null_tail_p_for_real_median_best_score": empirical_p,
        "real_gene_stats": real_gene,
        "null_gene_stats": null_gene,
        "top_gene_presence_differences": differential_gene_values(real_gene, null_gene)[:50],
        "anti_overfit": spec["anti_overfit"],
    }

    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True), encoding="utf-8")
    (OUT / "real_runs.json").write_text(json.dumps(real_runs, indent=2, sort_keys=True), encoding="utf-8")
    (OUT / "null_runs.json").write_text(json.dumps(null_runs, indent=2, sort_keys=True), encoding="utf-8")
    with (OUT / "gene_presence_diff.csv").open("w", newline="", encoding="utf-8") as fh:
        fields = ["gene", "value", "real_seed_presence", "null_seed_presence", "delta"]
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        w.writerows(differential_gene_values(real_gene, null_gene))
    report = (
        "# Strategy Evolution Null Test v10\n\n"
        f"- Development rows: **{len(rows)}**\n"
        f"- Real worlds: **{real_n}**\n"
        f"- Null worlds: **{null_n}**\n"
        f"- Real median best score: **{real_agg['median_best_score']:.6f}**\n"
        f"- Null median best score: **{null_agg['median_best_score']:.6f}**\n"
        f"- Effect (real-null): **{summary['median_best_score_effect_real_minus_null']:.6f}**\n"
        f"- Empirical null-tail p: **{empirical_p:.6f}**\n"
        f"- Real runs with gated candidates: **{real_agg['runs_with_candidates']}/{real_n}**\n"
        f"- Null runs with gated candidates: **{null_agg['runs_with_candidates']}/{null_n}**\n\n"
        "Final Holdout was not read. v10 is frozen after this first result.\n"
    )
    (OUT / "REPORT.md").write_text(report, encoding="utf-8")
    print(json.dumps({
        "development_rows": len(rows),
        "real": real_agg,
        "null": null_agg,
        "effect": summary["median_best_score_effect_real_minus_null"],
        "empirical_p": empirical_p,
    }, indent=2), flush=True)


if __name__ == "__main__":
    main()
