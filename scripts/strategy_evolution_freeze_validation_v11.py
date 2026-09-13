#!/usr/bin/env python3
"""Frozen v11: evolve on period A, freeze DNA, test unchanged on period B.

Research only. No orders. Final holdout is never read.
"""
from __future__ import annotations

import csv, json, math, random, statistics
from collections import Counter, defaultdict
from pathlib import Path

import strategy_evolution_ecology_v6 as base

SPEC = Path("research_specs/strategy_evolution_freeze_validation_v11.json")
INPUT = Path("backtest_results/structure_v3_7/candidate_trades_v37.csv")
OUT = Path("backtest_results/strategy_evolution_freeze_validation_v11")


def median(xs):
    xs = [x for x in xs if x is not None]
    return statistics.median(xs) if xs else None


def make_org(oid, island, genome, birth_idx, parents=None, generation=0):
    return {
        "id": oid, "island": island, "genome": dict(genome), "birth_idx": birth_idx,
        "parents": parents or [], "generation": generation, "age": 0,
        "outcomes": [], "season_sums": [], "trades": 0, "sum_r": 0.0,
    }


def max_drawdown(xs):
    eq = peak = dd = 0.0
    for x in xs:
        eq += x; peak = max(peak, eq); dd = max(dd, peak - eq)
    return dd


def profit_factor(xs, cap=999.0):
    wins = sum(x for x in xs if x > 0)
    losses = -sum(x for x in xs if x < 0)
    if losses <= 1e-12:
        return cap if wins > 0 else 0.0
    return wins / losses


def metrics(o, grammar, fit):
    xs = o["outcomes"]
    n = len(xs)
    prior = int(fit["prior_zero_r_trades"])
    raw_avg = sum(xs) / n if n else 0.0
    shrunk_avg = sum(xs) / (n + prior) if n + prior else 0.0
    if n >= 2:
        sd = statistics.stdev(xs)
    elif n == 1:
        sd = max(abs(xs[0]), 1.0)
    else:
        sd = 1.0
    se = sd / math.sqrt(max(1, n + prior))
    lcb = shrunk_avg - float(fit["lcb_z"]) * se
    pf = profit_factor(xs, float(fit["pf_cap"]))
    dd = max_drawdown(xs)
    traded = [x for x in o["season_sums"] if x is not None]
    pos_frac = sum(x > 0 for x in traded) / len(traded) if traded else 0.0
    complexity = base.active_complexity(o["genome"], grammar)
    maturity = n / (n + float(fit["maturity_half_life_trades"])) if n else 0.0
    activity = min(1.0, n / float(fit["activity_full_credit_trades"]))
    safe_pf = max(1e-6, min(float(fit["pf_cap"]), pf))
    score = (
        float(fit["lcb_avg_r_weight"]) * lcb
        + maturity * float(fit["log_pf_weight"]) * math.log(safe_pf)
        + maturity * float(fit["positive_season_weight"]) * (2.0 * pos_frac - 1.0)
        + float(fit["activity_weight"]) * activity
        - float(fit["drawdown_penalty"]) * dd
        - float(fit["complexity_penalty"]) * complexity
    )
    return {
        "n": n, "avg_r": raw_avg, "shrunk_avg_r": shrunk_avg, "lcb_avg_r": lcb,
        "pf": pf, "max_dd_r": dd, "positive_season_fraction": pos_frac,
        "complexity": complexity, "maturity": maturity, "score": score,
        "sum_r": sum(xs),
    }


def monthly_null_rows(rows, seed):
    rng = random.Random(seed)
    out = [dict(r) for r in rows]
    groups = defaultdict(list)
    for idx, r in enumerate(out):
        groups[base.month_key(base.i(r.get("entry_t")))].append(idx)
    for idxs in groups.values():
        vals = [out[i].get("net_r") for i in idxs]
        rng.shuffle(vals)
        for i, v in zip(idxs, vals): out[i]["net_r"] = v
    return out


def unique_random_genome(grammar, rng, seen):
    for _ in range(10000):
        g = base.random_genome(grammar, rng); s = base.signature(g)
        if s not in seen:
            seen.add(s); return g
    raise RuntimeError("unique genome exhaustion")


def apply_season(pop, rows):
    for o in pop:
        o["age"] += 1
        vals = []
        for r in rows:
            if not base.eligible(r, o["genome"]): continue
            rr = base.f(r.get("net_r"))
            if rr is not None: vals.append(rr)
        o["outcomes"].extend(vals)
        o["trades"] += len(vals)
        o["sum_r"] += sum(vals)
        o["season_sums"].append(sum(vals) if vals else None)


def breed_child(oid, island, parent_pool, grammar, eco, rng, birth_idx, seen):
    if not parent_pool: return None
    p1 = rng.choice(parent_pool)
    p2 = None
    if len(parent_pool) > 1 and rng.random() < float(eco["crossover_probability"]):
        choices = [x for x in parent_pool if x["id"] != p1["id"]]
        if choices: p2 = rng.choice(choices)
    for _ in range(250):
        g = base.crossover(p1["genome"], p2["genome"], rng) if p2 else dict(p1["genome"])
        g = base.mutate(g, grammar, rng, float(eco["mutation_probability_per_gene"]))
        sig = base.signature(g)
        if sig in seen: continue
        seen.add(sig)
        generation = max(p1["generation"], p2["generation"] if p2 else p1["generation"]) + 1
        return make_org(oid, island, g, birth_idx, [p1["id"]] + ([p2["id"]] if p2 else []), generation)
    return None


def evolve(evo_rows, spec, seed):
    eco, fit, grammar = spec["ecology"], spec["fitness"], spec["genome"]
    rng = random.Random(seed)
    seasons = defaultdict(list)
    for r in evo_rows: seasons[base.month_key(base.i(r.get("entry_t")))].append(r)
    keys = sorted(seasons)
    islands_n, cap = int(eco["islands"]), int(eco["population_per_island"])
    next_id = 1; global_seen = set(); islands = []
    for isl in range(islands_n):
        pop = []
        while len(pop) < cap:
            g = unique_random_genome(grammar, rng, global_seen)
            pop.append(make_org(next_id, isl, g, 0)); next_id += 1
        islands.append(pop)
    births = islands_n * cap; culls = migrations = 0; max_generation = 0

    for sidx, sk in enumerate(keys, 1):
        for isl, pop in enumerate(islands):
            apply_season(pop, seasons[sk])
            scored = [(metrics(o, grammar, fit)["score"], o) for o in pop]
            juveniles = [o for _, o in scored if o["age"] <= int(eco["grace_seasons"])]
            adults = sorted([o for _, o in scored if o["age"] > int(eco["grace_seasons"])],
                            key=lambda o: metrics(o, grammar, fit)["score"], reverse=True)
            target_cull = min(len(adults), max(0, int(round(cap * float(eco["cull_fraction_per_season"])))))
            adult_survivors = adults[:max(0, len(adults) - target_cull)]
            culls += len(adults) - len(adult_survivors)
            survivors = juveniles + adult_survivors
            survivors = sorted(survivors, key=lambda o: metrics(o, grammar, fit)["score"], reverse=True)[:cap]

            mature = [o for o in survivors if o["trades"] >= int(eco["minimum_parent_trades"])]
            mature.sort(key=lambda o: metrics(o, grammar, fit)["score"], reverse=True)
            k = max(1, int(math.ceil(len(mature) * float(eco["elite_parent_fraction"])))) if mature else 0
            parent_pool = mature[:k]
            if not parent_pool:
                parent_pool = survivors[:max(1, min(8, len(survivors)))]
            seen = {base.signature(o["genome"]) for o in survivors}
            attempts = 0
            while len(survivors) < cap and attempts < cap * 8:
                attempts += 1
                child = breed_child(next_id, isl, parent_pool, grammar, eco, rng, sidx, seen)
                if child is None: continue
                next_id += 1; births += 1; max_generation = max(max_generation, child["generation"])
                survivors.append(child)
            islands[isl] = survivors

        if sidx % int(eco["migration_every_seasons"]) == 0 and islands_n > 1:
            m = int(eco["migrants_per_island"])
            donors = []
            for pop in islands:
                donors.append(sorted(pop, key=lambda o: metrics(o, grammar, fit)["score"], reverse=True)[:m])
            for src, ds in enumerate(donors):
                tgt = (src + 1) % islands_n; pop = islands[tgt]
                seen = {base.signature(o["genome"]) for o in pop}
                for d in ds:
                    sig = base.signature(d["genome"])
                    if sig in seen: continue
                    worst = min(pop, key=lambda o: metrics(o, grammar, fit)["score"])
                    pop.remove(worst); culls += 1
                    child = make_org(next_id, tgt, d["genome"], sidx, [d["id"]], d["generation"] + 1)
                    next_id += 1; births += 1; migrations += 1; max_generation = max(max_generation, child["generation"])
                    pop.append(child); seen.add(sig)

    flat = [o for pop in islands for o in pop]
    freeze = spec["freeze_selection"]
    eligible = [o for o in flat if o["trades"] >= int(freeze["minimum_evolution_trades"]) and o["age"] >= int(freeze["minimum_age_seasons"])]
    eligible.sort(key=lambda o: metrics(o, grammar, fit)["score"], reverse=True)
    frozen = []; seen = set()
    for o in eligible:
        sig = base.signature(o["genome"])
        if sig in seen: continue
        seen.add(sig); frozen.append(o)
        if len(frozen) >= int(freeze["top_unique_genomes_per_world"]): break
    return frozen, {"births": births, "culls": culls, "migrations": migrations, "max_generation": max_generation, "final_population": len(flat)}


def evaluate_frozen(o, val_rows, spec):
    fit, grammar = spec["fitness"], spec["genome"]
    test = make_org(o["id"], o["island"], o["genome"], 0, o["parents"], o["generation"])
    by_month = defaultdict(list)
    for r in val_rows: by_month[base.month_key(base.i(r.get("entry_t")))].append(r)
    for k in sorted(by_month): apply_season([test], by_month[k])
    return test, metrics(test, grammar, fit)


def validation_pass(m, gate):
    return (m["n"] >= int(gate["minimum_validation_trades"])
            and m["pf"] >= float(gate["minimum_pf"])
            and m["avg_r"] >= float(gate["minimum_avg_r"])
            and m["max_dd_r"] <= float(gate["maximum_drawdown_r"]))


def run_world(all_rows, spec, world_type, run_idx):
    base_seed = int(spec["worlds"]["base_seed"])
    seed = base_seed + run_idx + (0 if world_type == "real" else 100000)
    rows = all_rows if world_type == "real" else monthly_null_rows(all_rows, seed + 777777)
    evo_start, freeze_t, val_end = base.ms(spec["evolution_start_utc"]), base.ms(spec["freeze_utc"]), base.ms(spec["validation_end_utc"])
    evo_rows = [r for r in rows if evo_start <= base.i(r.get("entry_t")) < freeze_t]
    val_rows = [r for r in rows if freeze_t <= base.i(r.get("entry_t")) < val_end]
    frozen, stats = evolve(evo_rows, spec, seed)
    evaluated = []
    for o in frozen:
        test, vm = evaluate_frozen(o, val_rows, spec)
        em = metrics(o, spec["genome"], spec["fitness"])
        evaluated.append({"genome": o["genome"], "generation": o["generation"], "evolution": em, "validation": vm,
                          "pass": validation_pass(vm, spec["validation_gate"])})
    evaluated.sort(key=lambda x: x["validation"]["score"], reverse=True)
    passes = [x for x in evaluated if x["pass"]]
    best = evaluated[0] if evaluated else None
    return {
        "world": world_type, "run_idx": run_idx, "seed": seed,
        "evolution_rows": len(evo_rows), "validation_rows": len(val_rows),
        "frozen_count": len(frozen), "validation_pass_count": len(passes),
        "best_validation_score": best["validation"]["score"] if best else None,
        "best_validation_avg_r": best["validation"]["avg_r"] if best else None,
        "best_validation_pf": best["validation"]["pf"] if best else None,
        "best_validation_n": best["validation"]["n"] if best else None,
        "best_validation_dd": best["validation"]["max_dd_r"] if best else None,
        "best_generation": best["generation"] if best else None,
        "top": evaluated[:int(spec["validation_gate"]["top_genomes_per_world_for_gene_frequency"])],
        **stats,
    }


def gene_counts(runs):
    c = Counter(); total = 0
    for run in runs:
        for item in run["top"]:
            total += 1
            for k, v in item["genome"].items(): c[f"{k}={json.dumps(v, sort_keys=True)}"] += 1
    return c, total


def main():
    spec = json.loads(SPEC.read_text(encoding="utf-8"))
    start, end = base.ms(spec["evolution_start_utc"]), base.ms(spec["validation_end_utc"])
    with INPUT.open(newline="", encoding="utf-8") as fh: rows = list(csv.DictReader(fh))
    rows = [r for r in rows if start <= base.i(r.get("entry_t")) < end]
    rows.sort(key=lambda r: base.i(r.get("entry_t")))

    real = [run_world(rows, spec, "real", i) for i in range(int(spec["worlds"]["real_seed_count"]))]
    null = [run_world(rows, spec, "null", i) for i in range(int(spec["worlds"]["null_seed_count"]))]
    r_scores = [x["best_validation_score"] for x in real if x["best_validation_score"] is not None]
    n_scores = [x["best_validation_score"] for x in null if x["best_validation_score"] is not None]
    rmed, nmed = median(r_scores), median(n_scores)
    effect = (rmed - nmed) if rmed is not None and nmed is not None else None
    empirical_p = ((1 + sum(x >= rmed for x in n_scores)) / (1 + len(n_scores))) if rmed is not None and n_scores else None
    rc, rt = gene_counts(real); nc, nt = gene_counts(null)
    genes = sorted(set(rc) | set(nc))
    gene_diff = [{"gene": g, "real_frequency": rc[g] / rt if rt else 0.0, "null_frequency": nc[g] / nt if nt else 0.0,
                  "difference": (rc[g] / rt if rt else 0.0) - (nc[g] / nt if nt else 0.0)} for g in genes]
    gene_diff.sort(key=lambda x: abs(x["difference"]), reverse=True)

    def world_summary(xs):
        return {
            "runs": len(xs),
            "median_frozen_count": median([x["frozen_count"] for x in xs]),
            "median_best_validation_score": median([x["best_validation_score"] for x in xs]),
            "median_best_validation_avg_r": median([x["best_validation_avg_r"] for x in xs]),
            "median_best_validation_pf": median([x["best_validation_pf"] for x in xs]),
            "median_best_validation_n": median([x["best_validation_n"] for x in xs]),
            "runs_with_validation_pass": sum(x["validation_pass_count"] > 0 for x in xs),
            "median_validation_pass_count": median([x["validation_pass_count"] for x in xs]),
            "median_max_generation": median([x["max_generation"] for x in xs]),
        }

    summary = {
        "version": spec["version"], "research_only": True, "final_holdout_read": False,
        "development_rows": len(rows), "real": world_summary(real), "null": world_summary(null),
        "validation_score_effect_real_minus_null": effect, "empirical_p": empirical_p,
        "top_gene_frequency_differences": gene_diff[:30], "anti_overfit": spec["anti_overfit"],
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True), encoding="utf-8")
    (OUT / "worlds.json").write_text(json.dumps({"real": real, "null": null}, indent=2, sort_keys=True), encoding="utf-8")
    with (OUT / "gene_presence_diff.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["gene", "real_frequency", "null_frequency", "difference"]); w.writeheader(); w.writerows(gene_diff)
    report = ["# Strategy Evolution Freeze Validation v11", "", "Final Holdout was not read.", "",
              f"- Development rows: **{len(rows)}**", f"- Real worlds: **{len(real)}**", f"- Null worlds: **{len(null)}**",
              f"- Real median best validation score: **{summary['real']['median_best_validation_score']}**",
              f"- Null median best validation score: **{summary['null']['median_best_validation_score']}**",
              f"- Effect (real-null): **{effect}**", f"- Empirical p: **{empirical_p}**",
              f"- Real runs with validation pass: **{summary['real']['runs_with_validation_pass']}**",
              f"- Null runs with validation pass: **{summary['null']['runs_with_validation_pass']}**"]
    (OUT / "REPORT.md").write_text("\n".join(report) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2), flush=True)


if __name__ == "__main__": main()
