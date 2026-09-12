#!/usr/bin/env python3
"""Finite-resource island ecology for strategy evolution.

Research only. No order placement.

Key rules:
- market time moves forward month by month; seasons are never replayed;
- each island has a hard carrying capacity;
- organisms pay metabolism, trade with fixed ecological risk, die, reproduce,
  crossover and mutate;
- exact clones are capped;
- Final Holdout is never read by this script.
"""
from __future__ import annotations

import csv
import json
import math
import random
from collections import defaultdict
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path

SPEC = Path("research_specs/evolution_ecology_v5.json")
INPUT = Path("backtest_results/structure_v3_7/candidate_trades_v37.csv")
OUT = Path("backtest_results/strategy_evolution_ecology_v5")
BOOL_GENES = (
    "require_fib", "require_fvg", "require_neckline_retest", "require_double_pattern",
    "require_one_hour_confirm", "require_four_hour_ok", "veto_risk_off",
    "veto_strong_btc_momentum", "require_alt_hot", "veto_high_vol",
    "veto_deep_drawdown", "require_v37_ready",
)
NUM_GENES = (
    "event_return_min", "target_rr_min", "risk_pct_max", "confluence_min",
    "behavior_event_n_min", "pump_reversal_rate_min", "btc_7d_range_max",
)


def f(x, default=None):
    try:
        if x is None or x == "":
            return default
        v = float(x)
        return v if math.isfinite(v) else default
    except (TypeError, ValueError):
        return default


def i(x, default=0):
    try:
        return int(float(x))
    except (TypeError, ValueError):
        return default


def b(x):
    if isinstance(x, bool):
        return x
    return str(x).strip().lower() in {"1", "true", "yes", "y"}


def ms(iso):
    return int(datetime.fromisoformat(str(iso).replace("Z", "+00:00")).astimezone(timezone.utc).timestamp() * 1000)


def month_key(t_ms):
    dt = datetime.fromtimestamp(t_ms / 1000, tz=timezone.utc)
    return f"{dt.year:04d}-{dt.month:02d}"


def confluence_count(r):
    s = str(r.get("confluences") or "").strip()
    if s:
        return len([x for x in s.split("+") if x.strip()])
    return sum(b(r.get(k)) for k in ("fib", "fvg", "neckline_retest", "double_pattern"))


def signature(g):
    return json.dumps(g, sort_keys=True, separators=(",", ":"))


def random_genome(grammar, rng):
    return {k: rng.choice(v) for k, v in grammar.items()}


def mutate(g, grammar, rng, p):
    out = dict(g)
    for k, choices in grammar.items():
        if rng.random() >= p:
            continue
        choices = list(choices)
        cur = out[k]
        if k in NUM_GENES and cur in choices and len(choices) > 1:
            idx = choices.index(cur)
            step = rng.choice([-1, 1])
            out[k] = choices[max(0, min(len(choices)-1, idx + step))]
        else:
            alt = [x for x in choices if x != cur]
            if alt:
                out[k] = rng.choice(alt)
    return out


def crossover(a, bb, rng):
    return {k: (a[k] if rng.random() < 0.5 else bb[k]) for k in a}


def eligible(r, g):
    if (f(r.get("event_return"), -999) or -999) < float(g["event_return_min"]): return False
    if (f(r.get("target_rr"), -999) or -999) < float(g["target_rr_min"]): return False
    if (f(r.get("risk_pct"), 999) or 999) > float(g["risk_pct_max"]): return False
    if confluence_count(r) < int(g["confluence_min"]): return False
    req = {
        "require_fib": "fib", "require_fvg": "fvg",
        "require_neckline_retest": "neckline_retest", "require_double_pattern": "double_pattern",
        "require_one_hour_confirm": "one_hour_confirm", "require_four_hour_ok": "four_hour_ok",
        "require_alt_hot": "alt_hot", "require_v37_ready": "v37_ready",
    }
    for gene, field in req.items():
        if g[gene] and not b(r.get(field)): return False
    if g["veto_risk_off"] and b(r.get("risk_off")): return False
    if g["veto_strong_btc_momentum"] and b(r.get("strong_btc_momentum")): return False
    if g["veto_high_vol"] and b(r.get("high_vol")): return False
    if g["veto_deep_drawdown"] and b(r.get("deep_drawdown")): return False
    if i(r.get("behavior_event_n"), 0) < int(g["behavior_event_n_min"]): return False
    if (f(r.get("pump_reversal_rate"), 0.0) or 0.0) < float(g["pump_reversal_rate_min"]): return False
    if (f(r.get("btc_7d_range"), 0.0) or 0.0) > float(g["btc_7d_range_max"]): return False
    return True


def new_org(org_id, island, genome, energy, parent_ids=None, lineage=None):
    return {
        "id": org_id,
        "island": island,
        "genome": genome,
        "energy": float(energy),
        "age": 0,
        "bad_seasons": 0,
        "trades": 0,
        "sum_r": 0.0,
        "early_trades": 0,
        "late_trades": 0,
        "early_sum_r": 0.0,
        "late_sum_r": 0.0,
        "birth_parent_ids": parent_ids or [],
        "lineage": lineage or str(org_id),
        "birth_season": None,
        "death_season": None,
    }


def weighted_parent(pool, rng, death_energy):
    if not pool:
        return None
    weights = [max(0.01, float(x["energy"]) - death_energy + 1.0) for x in pool]
    return rng.choices(pool, weights=weights, k=1)[0]


def keep_clone_cap(pop, cap):
    buckets = defaultdict(list)
    for o in sorted(pop, key=lambda z: (z["energy"], z["trades"]), reverse=True):
        s = signature(o["genome"])
        if len(buckets[s]) < cap:
            buckets[s].append(o)
    out = []
    for xs in buckets.values():
        out.extend(xs)
    return out


def main():
    spec = json.loads(SPEC.read_text(encoding="utf-8"))
    eco = spec["ecology"]
    grammar = spec["genome"]
    start_ms = ms(spec["development_start_utc"])
    end_ms = ms(spec["development_end_utc"])
    mid_ms = start_ms + (end_ms - start_ms) // 2

    with INPUT.open(newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    rows = [r for r in rows if start_ms <= i(r.get("entry_t")) < end_ms]
    rows.sort(key=lambda r: i(r.get("entry_t")))
    seasons = defaultdict(list)
    for r in rows:
        seasons[month_key(i(r.get("entry_t")))].append(r)
    season_keys = sorted(seasons)
    if not season_keys:
        raise SystemExit("No development rows")

    rng = random.Random(int(eco["seed"]))
    islands_n = int(eco["islands"])
    cap = int(eco["carrying_capacity_per_island"])
    next_id = 1
    islands = []
    seen_initial = set()
    for island in range(islands_n):
        pop = []
        while len(pop) < cap:
            g = random_genome(grammar, rng)
            s = signature(g)
            if s in seen_initial:
                continue
            seen_initial.add(s)
            o = new_org(next_id, island, g, eco["initial_energy"])
            o["birth_season"] = season_keys[0]
            next_id += 1
            pop.append(o)
        islands.append(pop)

    extinct = 0
    births = islands_n * cap
    migrations = 0
    season_report = []
    all_lineages = {}
    for pop in islands:
        for o in pop: all_lineages[o["id"]] = deepcopy(o)

    for sidx, sk in enumerate(season_keys, 1):
        sr = seasons[sk]
        for island_idx in range(islands_n):
            pop = islands[island_idx]
            for o in pop:
                o["age"] += 1
                o["energy"] -= float(eco["monthly_metabolism"])
                eligible_rows = [r for r in sr if eligible(r, o["genome"])]
                eligible_rows = eligible_rows[: int(eco["max_trades_per_month"])]
                season_sum = 0.0
                for r in eligible_rows:
                    rr = f(r.get("net_r"))
                    if rr is None:
                        continue
                    season_sum += rr
                    stake = max(0.0, o["energy"]) * float(eco["risk_fraction_per_trade"])
                    o["energy"] += stake * rr
                    o["energy"] = min(float(eco["max_energy"]), o["energy"])
                    o["trades"] += 1
                    o["sum_r"] += rr
                    if i(r.get("entry_t")) < mid_ms:
                        o["early_trades"] += 1; o["early_sum_r"] += rr
                    else:
                        o["late_trades"] += 1; o["late_sum_r"] += rr
                o["bad_seasons"] = o["bad_seasons"] + 1 if season_sum <= 0 else 0

            survivors = []
            for o in pop:
                if o["energy"] < float(eco["death_energy"]):
                    o["death_season"] = sk; extinct += 1; all_lineages[o["id"]] = deepcopy(o)
                else:
                    survivors.append(o)

            survivors = keep_clone_cap(survivors, int(eco["exact_genome_clone_cap"]))
            survivors.sort(key=lambda z: (z["energy"], z["trades"], z["sum_r"]), reverse=True)
            survivors = survivors[:cap]

            immigrant_target = max(1, int(round(cap * float(eco["random_immigrant_fraction"]))))
            if len(survivors) > cap - immigrant_target:
                survivors = survivors[: cap - immigrant_target]
            while len(survivors) < cap - immigrant_target:
                pa = weighted_parent(survivors, rng, float(eco["death_energy"])) if survivors else None
                if pa is None:
                    break
                pb = weighted_parent(survivors, rng, float(eco["death_energy"])) if rng.random() < float(eco["sexual_crossover_probability"]) else None
                child_g = crossover(pa["genome"], pb["genome"], rng) if pb else dict(pa["genome"])
                mp = float(eco["hypermutation_probability_per_gene"]) if pa["bad_seasons"] >= int(eco["hypermutation_after_nonpositive_seasons"]) else float(eco["base_mutation_probability_per_gene"])
                child_g = mutate(child_g, grammar, rng, mp)
                child_energy = float(eco["initial_energy"])
                if pa["energy"] >= float(eco["reproduction_energy"]):
                    pa["energy"] -= float(eco["reproduction_cost"])
                    child_energy += float(eco["reproduction_cost"]) * 0.25
                child = new_org(next_id, island_idx, child_g, child_energy,
                                [pa["id"]] + ([pb["id"]] if pb else []),
                                lineage=f"{pa['lineage']}>{next_id}")
                child["birth_season"] = sk
                next_id += 1; births += 1
                survivors.append(child); all_lineages[child["id"]] = deepcopy(child)
                survivors = keep_clone_cap(survivors, int(eco["exact_genome_clone_cap"]))

            while len(survivors) < cap:
                g = random_genome(grammar, rng)
                child = new_org(next_id, island_idx, g, eco["initial_energy"], [], f"immigrant>{next_id}")
                child["birth_season"] = sk
                next_id += 1; births += 1
                survivors.append(child); all_lineages[child["id"]] = deepcopy(child)
            islands[island_idx] = survivors[:cap]

        if sidx % int(eco["migration_every_seasons"]) == 0 and islands_n > 1:
            m = int(eco["migrants_per_island"])
            migrants = []
            for pop in islands:
                migrants.append(sorted(pop, key=lambda z: z["energy"], reverse=True)[:m])
            for idx in range(islands_n):
                target = (idx + 1) % islands_n
                target_pop = sorted(islands[target], key=lambda z: z["energy"], reverse=True)
                keep = target_pop[:-m] if m < len(target_pop) else []
                incoming = []
                for src in migrants[idx]:
                    c = deepcopy(src)
                    c["island"] = target
                    incoming.append(c)
                    migrations += 1
                islands[target] = (keep + incoming)[:cap]

        flat = [o for pop in islands for o in pop]
        energies = [o["energy"] for o in flat]
        season_report.append({
            "season": sk,
            "population": len(flat),
            "median_energy": sorted(energies)[len(energies)//2],
            "max_energy": max(energies),
            "unique_genomes": len({signature(o["genome"]) for o in flat}),
            "extinct_cumulative": extinct,
            "births_cumulative": births,
        })

    final_pop = [o for pop in islands for o in pop]
    freeze = spec["freeze_selection"]
    candidates = [
        o for o in final_pop
        if o["trades"] >= int(freeze["minimum_total_trades"])
        and o["early_trades"] >= int(freeze["minimum_early_trades"])
        and o["late_trades"] >= int(freeze["minimum_late_trades"])
        and o["early_sum_r"] > 0
        and o["late_sum_r"] > 0
    ]
    candidates.sort(key=lambda o: (o["energy"], min(o["early_sum_r"], o["late_sum_r"]), o["trades"]), reverse=True)
    unique = []
    seen = set()
    for o in candidates:
        s = signature(o["genome"])
        if s in seen: continue
        seen.add(s); unique.append(o)
        if len(unique) >= int(freeze["max_unique_frozen_candidates"]): break

    OUT.mkdir(parents=True, exist_ok=True)
    summary = {
        "version": spec["version"],
        "research_only": True,
        "final_holdout_read": False,
        "development_rows": len(rows),
        "seasons": len(season_keys),
        "initial_population": islands_n * cap,
        "births": births,
        "extinctions": extinct,
        "migrations": migrations,
        "final_population": len(final_pop),
        "final_unique_genomes": len({signature(o["genome"]) for o in final_pop}),
        "freeze_eligible": len(candidates),
        "frozen_candidate_count": len(unique),
        "frozen_candidates": [
            {"id": o["id"], "island": o["island"], "energy": o["energy"], "trades": o["trades"],
             "sum_r": o["sum_r"], "early_trades": o["early_trades"], "early_sum_r": o["early_sum_r"],
             "late_trades": o["late_trades"], "late_sum_r": o["late_sum_r"], "age": o["age"],
             "genome": o["genome"], "lineage": o["lineage"]}
            for o in unique
        ],
        "season_report": season_report,
        "anti_overfit": spec["anti_overfit"],
    }
    (OUT / "summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True), encoding="utf-8")
    with (OUT / "frozen_candidates.csv").open("w", newline="", encoding="utf-8") as fh:
        fields = ["rank","id","island","energy","trades","sum_r","early_trades","early_sum_r","late_trades","late_sum_r","age","genome","lineage"]
        w = csv.DictWriter(fh, fieldnames=fields); w.writeheader()
        for rank, o in enumerate(unique, 1):
            w.writerow({"rank": rank, "id": o["id"], "island": o["island"], "energy": o["energy"],
                        "trades": o["trades"], "sum_r": o["sum_r"], "early_trades": o["early_trades"],
                        "early_sum_r": o["early_sum_r"], "late_trades": o["late_trades"],
                        "late_sum_r": o["late_sum_r"], "age": o["age"],
                        "genome": signature(o["genome"]), "lineage": o["lineage"]})
    (OUT / "REPORT.md").write_text(
        "# Strategy Evolution Ecology v5\n\n"
        f"- Islands: **{islands_n}**\n- Capacity per island: **{cap}**\n"
        f"- Forward-only monthly seasons: **{len(season_keys)}**\n"
        f"- Births: **{births:,}**\n- Extinctions: **{extinct:,}**\n"
        f"- Final unique genomes: **{summary['final_unique_genomes']:,}**\n"
        f"- Frozen development candidates: **{len(unique)}**\n\n"
        "Final Holdout was not read.\n",
        encoding="utf-8",
    )
    print(json.dumps({k: summary[k] for k in (
        "development_rows","seasons","initial_population","births","extinctions",
        "migrations","final_unique_genomes","freeze_eligible","frozen_candidate_count")
    }, indent=2), flush=True)


if __name__ == "__main__":
    main()
