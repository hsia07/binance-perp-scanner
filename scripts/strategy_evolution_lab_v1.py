#!/usr/bin/env python3
"""Strategy Evolution Lab v1.

Research only. No order placement.

This is a deliberately constrained genetic search over FILTER DNA applied to the
already-frozen Structure v3.7 candidate rows. Entry, stop, target, costs and net_r
are inherited unchanged from the source rows.

Critical anti-overfit rule:
- generations see DISCOVERY only;
- at most K unique discovery-selected genomes are evaluated once on VALIDATION;
- validation never feeds back into breeding;
- FINAL HOLDOUT is revealed only for genomes passing both frozen D and V gates.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import random
import statistics
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Tuple

SPEC_DEFAULT = "research_specs/strategy_evolution_lab_v1.json"
INPUT_DEFAULT = "backtest_results/structure_v3_7/candidate_trades_v37.csv"
OUTDIR_DEFAULT = "backtest_results/strategy_evolution_lab_v1"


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


def b(x) -> bool:
    if isinstance(x, bool):
        return x
    return str(x).strip().lower() in {"1", "true", "yes", "y"}


def ms(iso: str) -> int:
    return int(datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(timezone.utc).timestamp() * 1000)


def max_dd(vals: List[float]) -> float:
    eq = peak = dd = 0.0
    for x in vals:
        eq += x
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
    return dd


def metrics(rows: List[dict]) -> dict:
    vals = [f(r.get("net_r")) for r in rows]
    vals = [x for x in vals if x is not None]
    if not vals:
        return {"trades": 0}
    gains = sum(x for x in vals if x > 0)
    losses = abs(sum(x for x in vals if x <= 0))
    streak = max_streak = 0
    for x in vals:
        if x <= 0:
            streak += 1
            max_streak = max(max_streak, streak)
        else:
            streak = 0
    return {
        "trades": len(vals),
        "win_rate": sum(x > 0 for x in vals) / len(vals),
        "avg_r": statistics.mean(vals),
        "median_r": statistics.median(vals),
        "sum_r": sum(vals),
        "pf": (gains / losses) if losses else None,
        "max_dd_r": max_dd(vals),
        "max_losing_streak": max_streak,
    }


def bootstrap_positive_probability(rows: List[dict], iterations: int, seed: int) -> float:
    vals = [f(r.get("net_r")) for r in rows]
    vals = [x for x in vals if x is not None]
    if not vals:
        return 0.0
    rng = random.Random(seed)
    n = len(vals)
    positive = 0
    for _ in range(iterations):
        m = sum(vals[rng.randrange(n)] for _ in range(n)) / n
        positive += m > 0
    return positive / iterations


def load_rows(path: Path) -> List[dict]:
    with path.open(newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    rows.sort(key=lambda r: i(r.get("entry_t")))
    return rows


def confluence_count(r: dict) -> int:
    s = str(r.get("confluences") or "").strip()
    if not s:
        return sum(b(r.get(k)) for k in ("fib", "fvg", "neckline_retest", "double_pattern"))
    return len([x for x in s.split("+") if x.strip()])


def split_rows(rows: List[dict], spec: dict) -> Dict[str, List[dict]]:
    sp = spec["splits_utc"]
    d0, v0, f0, end = map(ms, (sp["discovery_start"], sp["validation_start"], sp["final_holdout_start"], sp["end_exclusive"]))
    out = {"discovery": [], "validation": [], "final": []}
    for r in rows:
        t = i(r.get("entry_t"))
        if d0 <= t < v0:
            out["discovery"].append(r)
        elif v0 <= t < f0:
            out["validation"].append(r)
        elif f0 <= t < end:
            out["final"].append(r)
    return out


def signature(g: dict) -> str:
    return json.dumps(g, sort_keys=True, separators=(",", ":"))


def sig_seed(g: dict, base: int) -> int:
    h = hashlib.sha256(signature(g).encode("utf-8")).hexdigest()
    return base + int(h[:8], 16)


def baseline_genome(grammar: dict) -> dict:
    return {
        "event_return_min": min(grammar["event_return_min"]),
        "target_rr_min": min(grammar["target_rr_min"]),
        "risk_pct_max": max(grammar["risk_pct_max"]),
        "confluence_min": min(grammar["confluence_min"]),
        "require_fib": False,
        "require_fvg": False,
        "require_neckline_retest": False,
        "require_double_pattern": False,
        "require_one_hour_confirm": False,
        "require_four_hour_ok": False,
        "veto_risk_off": False,
        "veto_strong_btc_momentum": False,
    }


def random_genome(grammar: dict, rng: random.Random) -> dict:
    return {k: rng.choice(v) for k, v in grammar.items()}


def complexity(g: dict, grammar: dict) -> int:
    base = baseline_genome(grammar)
    n = 0
    for k, v in g.items():
        if isinstance(v, bool):
            n += int(v)
        elif v != base[k]:
            n += 1
    return n


def eligible(r: dict, g: dict) -> bool:
    er = f(r.get("event_return"), -999)
    rr = f(r.get("target_rr"), -999)
    rp = f(r.get("risk_pct"), 999)
    if er < g["event_return_min"]:
        return False
    if rr < g["target_rr_min"]:
        return False
    if rp > g["risk_pct_max"]:
        return False
    if confluence_count(r) < g["confluence_min"]:
        return False
    req_map = {
        "require_fib": "fib",
        "require_fvg": "fvg",
        "require_neckline_retest": "neckline_retest",
        "require_double_pattern": "double_pattern",
        "require_one_hour_confirm": "one_hour_confirm",
        "require_four_hour_ok": "four_hour_ok",
    }
    for gene, field in req_map.items():
        if g[gene] and not b(r.get(field)):
            return False
    if g["veto_risk_off"] and b(r.get("risk_off")):
        return False
    if g["veto_strong_btc_momentum"] and b(r.get("strong_btc_momentum")):
        return False
    return True


def apply(rows: List[dict], g: dict) -> List[dict]:
    return [r for r in rows if eligible(r, g)]


def pass_gate(m: dict, gate: dict) -> bool:
    return (
        m.get("trades", 0) >= int(gate["minimum_trades"])
        and (m.get("pf") or 0.0) >= float(gate["pf_min"])
        and (m.get("avg_r") if m.get("avg_r") is not None else -999.0) >= float(gate["avg_r_min"])
    )


def discovery_fitness(m: dict, g: dict, spec: dict) -> float:
    min_n = int(spec["fitness"]["minimum_trades_before_fitness"])
    if m.get("trades", 0) < min_n:
        return -1e9
    pf = max(0.01, min(10.0, m.get("pf") or 0.01))
    avg = m.get("avg_r") or 0.0
    dd = m.get("max_dd_r") or 0.0
    c = complexity(g, spec["genome"])
    return avg + 0.10 * math.log(pf) - 0.0025 * dd - 0.0125 * max(0, c - 3)


def evaluate(rows: List[dict], g: dict, spec: dict) -> Tuple[dict, float]:
    sub = apply(rows, g)
    m = metrics(sub)
    return m, discovery_fitness(m, g, spec)


def crossover(a: dict, b_: dict, rng: random.Random) -> dict:
    return {k: (a[k] if rng.random() < 0.5 else b_[k]) for k in a}


def mutate(g: dict, grammar: dict, rng: random.Random, p: float) -> dict:
    out = dict(g)
    for k, choices in grammar.items():
        if rng.random() < p:
            alt = [x for x in choices if x != out[k]]
            if alt:
                out[k] = rng.choice(alt)
    return out


def make_initial_population(spec: dict, rng: random.Random) -> List[dict]:
    grammar = spec["genome"]
    n = int(spec["methodology"]["population_size"])
    pop = [baseline_genome(grammar)]
    seen = {signature(pop[0])}
    while len(pop) < n:
        g = random_genome(grammar, rng)
        s = signature(g)
        if s not in seen:
            pop.append(g); seen.add(s)
    return pop


def evolve(discovery: List[dict], spec: dict) -> Tuple[List[dict], List[dict]]:
    meth = spec["methodology"]
    grammar = spec["genome"]
    rng = random.Random(int(meth["seed"]))
    pop = make_initial_population(spec, rng)
    generations_report = []
    all_seen: Dict[str, Tuple[dict, dict, float]] = {}

    for gen in range(int(meth["generations"])):
        ranked = []
        for g in pop:
            s = signature(g)
            if s in all_seen:
                m, fit = all_seen[s][1], all_seen[s][2]
            else:
                m, fit = evaluate(discovery, g, spec)
                all_seen[s] = (g, m, fit)
            ranked.append((fit, g, m))
        ranked.sort(key=lambda x: (x[0], x[2].get("trades", 0)), reverse=True)

        top = ranked[0]
        generations_report.append({
            "generation": gen,
            "unique_population": len({signature(x[1]) for x in ranked}),
            "best_fitness": top[0],
            "best_genome": top[1],
            "best_discovery": top[2],
            "discovery_gate_pass_count": sum(pass_gate(x[2], spec["discovery_gate"]) for x in ranked),
        })

        n = int(meth["population_size"])
        elite_n = max(2, int(n * float(meth["elite_fraction"])))
        parent_n = max(elite_n, int(n * float(meth["parent_pool_fraction"])))
        immigrant_n = max(1, int(n * float(meth["random_immigrant_fraction"])))
        elites = [x[1] for x in ranked[:elite_n]]
        parents = [x[1] for x in ranked[:parent_n]]
        new = list(elites)
        seen_new = {signature(g) for g in new}

        while len(new) < n - immigrant_n:
            child = crossover(rng.choice(parents), rng.choice(parents), rng)
            child = mutate(child, grammar, rng, float(meth["mutation_probability_per_gene"]))
            s = signature(child)
            if s not in seen_new:
                new.append(child); seen_new.add(s)
            elif len(seen_new) >= 49000:
                break
        while len(new) < n:
            g = random_genome(grammar, rng)
            s = signature(g)
            if s not in seen_new:
                new.append(g); seen_new.add(s)
        pop = new

    all_ranked = [(fit, g, m) for g, m, fit in all_seen.values()]
    all_ranked.sort(key=lambda x: (x[0], x[2].get("trades", 0)), reverse=True)
    discovery_passers = [
        {"genome": g, "fitness": fit, "discovery": m, "complexity": complexity(g, grammar)}
        for fit, g, m in all_ranked if pass_gate(m, spec["discovery_gate"])
    ]
    # unique by construction, but cap before validation to prevent validation fishing.
    return discovery_passers[: int(meth["max_validation_candidates"])], generations_report


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default=INPUT_DEFAULT)
    ap.add_argument("--spec", default=SPEC_DEFAULT)
    ap.add_argument("--output-dir", default=OUTDIR_DEFAULT)
    ap.add_argument("--bootstrap-iterations", type=int, default=2000)
    args = ap.parse_args()

    spec = json.loads(Path(args.spec).read_text(encoding="utf-8"))
    rows = load_rows(Path(args.input))
    splits = split_rows(rows, spec)
    if not splits["discovery"] or not splits["validation"] or not splits["final"]:
        raise SystemExit(f"Missing split rows: { {k: len(v) for k,v in splits.items()} }")

    candidates, generations = evolve(splits["discovery"], spec)
    vg = spec["validation_gate"]
    evaluated = []
    dv_passers = []
    for rank, item in enumerate(candidates, 1):
        g = item["genome"]
        vr = apply(splits["validation"], g)
        vm = metrics(vr)
        prob = bootstrap_positive_probability(vr, args.bootstrap_iterations, sig_seed(g, int(spec["methodology"]["seed"])))
        vpass = pass_gate(vm, vg) and prob >= float(vg["bootstrap_probability_mean_r_positive_min"])
        rec = {
            **item,
            "discovery_rank": rank,
            "validation": vm,
            "validation_bootstrap_probability_mean_r_positive": prob,
            "validation_pass": vpass,
        }
        evaluated.append(rec)
        if vpass:
            dv_passers.append(rec)

    # FINAL HOLDOUT is deliberately untouched unless D and V both pass.
    finals = []
    for item in dv_passers:
        g = item["genome"]
        fm = metrics(apply(splits["final"], g))
        finals.append({
            "genome": g,
            "discovery_rank": item["discovery_rank"],
            "discovery": item["discovery"],
            "validation": item["validation"],
            "validation_bootstrap_probability_mean_r_positive": item["validation_bootstrap_probability_mean_r_positive"],
            "final_holdout": fm,
            "final_interpretable": fm.get("trades", 0) >= int(spec["final_holdout_reporting"]["minimum_trades_for_interpretation"]),
            "complexity": item["complexity"],
        })

    summary = {
        "meta": {
            "version": spec["version"],
            "research_only": True,
            "source": args.input,
            "rows_total": len(rows),
            "split_counts": {k: len(v) for k, v in splits.items()},
            "seed": spec["methodology"]["seed"],
            "population_size": spec["methodology"]["population_size"],
            "generations": spec["methodology"]["generations"],
            "validation_candidates_evaluated": len(evaluated),
            "discovery_validation_passers": len(dv_passers),
            "final_holdout_revealed_for": len(finals),
            "warning": "Retrospective research only. Survivors require a separately frozen future-only paper test. PUMP20_v1 is not retuned by this lab.",
        },
        "generation_history": generations,
        "validation_candidates": evaluated,
        "final_holdout_survivors": finals,
        "decision": {
            "status": "SURVIVORS_REQUIRE_NEW_FUTURE_FREEZE" if finals else "NO_DV_SURVIVOR",
            "deployable_strategy_count": 0,
        },
    }

    out = Path(args.output_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True), encoding="utf-8")

    with (out / "validation_candidates.csv").open("w", newline="", encoding="utf-8") as fh:
        fields = ["discovery_rank", "fitness", "complexity", "genome", "d_n", "d_pf", "d_avg_r", "d_dd", "v_n", "v_pf", "v_avg_r", "v_dd", "v_boot_prob", "validation_pass"]
        w = csv.DictWriter(fh, fieldnames=fields); w.writeheader()
        for x in evaluated:
            w.writerow({
                "discovery_rank": x["discovery_rank"], "fitness": x["fitness"], "complexity": x["complexity"],
                "genome": signature(x["genome"]),
                "d_n": x["discovery"].get("trades"), "d_pf": x["discovery"].get("pf"), "d_avg_r": x["discovery"].get("avg_r"), "d_dd": x["discovery"].get("max_dd_r"),
                "v_n": x["validation"].get("trades"), "v_pf": x["validation"].get("pf"), "v_avg_r": x["validation"].get("avg_r"), "v_dd": x["validation"].get("max_dd_r"),
                "v_boot_prob": x["validation_bootstrap_probability_mean_r_positive"], "validation_pass": x["validation_pass"],
            })

    report = [
        "# Strategy Evolution Lab v1",
        "",
        "Research only. Genetic search over frozen Structure v3.7 FILTER DNA; no entry/SL/TP/cost mutation.",
        "",
        f"- Source rows: {len(rows)}",
        f"- Split counts: {summary['meta']['split_counts']}",
        f"- Population: {spec['methodology']['population_size']} x {spec['methodology']['generations']} generations",
        f"- Validation candidates revealed: {len(evaluated)} / max {spec['methodology']['max_validation_candidates']}",
        f"- D+V survivors: {len(dv_passers)}",
        f"- Final holdout revealed for: {len(finals)}",
        "",
        "## Anti-overfit contract",
        "",
        "1. Breeding sees discovery only.",
        "2. Validation never feeds back into breeding.",
        "3. Final holdout is revealed only for D+V passers.",
        "4. Any survivor is still retrospective and must be frozen again for future-only paper validation.",
        "5. PUMP20_v1 remains a separate frozen experiment and cannot be retuned from this lab.",
        "",
        "## Final survivors",
        "",
        "```json",
        json.dumps(finals, indent=2, sort_keys=True),
        "```",
    ]
    (out / "REPORT.md").write_text("\n".join(report) + "\n", encoding="utf-8")
    print(json.dumps(summary["meta"], indent=2, sort_keys=True), flush=True)
    print(json.dumps(summary["decision"], indent=2, sort_keys=True), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
