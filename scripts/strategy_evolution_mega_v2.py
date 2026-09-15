#!/usr/bin/env python3
"""Strategy Evolution Mega v2.

Research only. No order placement.

Exhaustively evaluates every frozen filter/entry-selection genome in the v2 grammar
on Discovery. Only the top K unique Discovery-pass genomes are exposed to Validation
once. Validation never feeds back into search. Final Holdout remains unopened for
any genome that fails either D or V.

This deliberately does NOT synthesize alternate exits from row-level outcomes.
Entry/SL/TP/management breeding belongs in a later bar-level simulator.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import heapq
import itertools
import json
import math
import random
import statistics
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Iterable, List, Tuple

SPEC_DEFAULT = "research_specs/strategy_evolution_mega_v2.json"
INPUT_DEFAULT = "backtest_results/structure_v3_7/candidate_trades_v37.csv"
OUTDIR_DEFAULT = "backtest_results/strategy_evolution_mega_v2"
BOOL_GENES = (
    "require_fib", "require_fvg", "require_neckline_retest", "require_double_pattern",
    "require_one_hour_confirm", "require_four_hour_ok", "veto_risk_off",
    "veto_strong_btc_momentum",
)
NUM_GENES = ("event_return_min", "target_rr_min", "risk_pct_max", "confluence_min")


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


def load_rows(path: Path) -> List[dict]:
    with path.open(newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    rows.sort(key=lambda r: i(r.get("entry_t")))
    return rows


def confluence_count(r: dict) -> int:
    s = str(r.get("confluences") or "").strip()
    if s:
        return len([x for x in s.split("+") if x.strip()])
    return sum(b(r.get(k)) for k in ("fib", "fvg", "neckline_retest", "double_pattern"))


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


def genome_space(grammar: dict) -> Iterable[dict]:
    keys = list(NUM_GENES) + list(BOOL_GENES)
    choices = [grammar[k] for k in keys]
    for vals in itertools.product(*choices):
        yield dict(zip(keys, vals))


def expected_space(grammar: dict) -> int:
    n = 1
    for k in list(NUM_GENES) + list(BOOL_GENES):
        n *= len(grammar[k])
    return n


def complexity(g: dict, grammar: dict) -> int:
    baseline = {
        "event_return_min": min(grammar["event_return_min"]),
        "target_rr_min": min(grammar["target_rr_min"]),
        "risk_pct_max": max(grammar["risk_pct_max"]),
        "confluence_min": min(grammar["confluence_min"]),
    }
    n = sum(bool(g[k]) for k in BOOL_GENES)
    n += sum(g[k] != baseline[k] for k in NUM_GENES)
    return int(n)


def row_mask(rows: List[dict], pred) -> int:
    m = 0
    for idx, r in enumerate(rows):
        if pred(r):
            m |= 1 << idx
    return m


def build_masks(rows: List[dict], grammar: dict) -> dict:
    n = len(rows)
    all_mask = (1 << n) - 1
    masks = {"all": all_mask, "n": n}
    masks["event_return_min"] = {
        x: row_mask(rows, lambda r, x=x: (f(r.get("event_return"), -999.0) or -999.0) >= float(x))
        for x in grammar["event_return_min"]
    }
    masks["target_rr_min"] = {
        x: row_mask(rows, lambda r, x=x: (f(r.get("target_rr"), -999.0) or -999.0) >= float(x))
        for x in grammar["target_rr_min"]
    }
    masks["risk_pct_max"] = {
        x: row_mask(rows, lambda r, x=x: (f(r.get("risk_pct"), 999.0) or 999.0) <= float(x))
        for x in grammar["risk_pct_max"]
    }
    masks["confluence_min"] = {
        x: row_mask(rows, lambda r, x=x: confluence_count(r) >= int(x))
        for x in grammar["confluence_min"]
    }
    require_map = {
        "require_fib": "fib", "require_fvg": "fvg",
        "require_neckline_retest": "neckline_retest",
        "require_double_pattern": "double_pattern",
        "require_one_hour_confirm": "one_hour_confirm",
        "require_four_hour_ok": "four_hour_ok",
    }
    for gene, field in require_map.items():
        true_mask = row_mask(rows, lambda r, field=field: b(r.get(field)))
        masks[gene] = {False: all_mask, True: true_mask}
    veto_map = {"veto_risk_off": "risk_off", "veto_strong_btc_momentum": "strong_btc_momentum"}
    for gene, field in veto_map.items():
        keep_mask = row_mask(rows, lambda r, field=field: not b(r.get(field)))
        masks[gene] = {False: all_mask, True: keep_mask}
    return masks


def genome_mask(g: dict, masks: dict) -> int:
    m = masks["all"]
    for k in NUM_GENES:
        m &= masks[k][g[k]]
    for k in BOOL_GENES:
        m &= masks[k][bool(g[k])]
    return m


def values_from_mask(rows: List[dict], mask: int) -> List[float]:
    vals = []
    idx = 0
    m = mask
    while m:
        lsb = m & -m
        bit = lsb.bit_length() - 1
        idx = bit
        v = f(rows[idx].get("net_r"))
        if v is not None:
            vals.append(v)
        m ^= lsb
    return vals


def metrics_from_vals(vals: List[float]) -> dict:
    if not vals:
        return {"trades": 0}
    gains = sum(x for x in vals if x > 0)
    losses = abs(sum(x for x in vals if x <= 0))
    eq = peak = dd = 0.0
    streak = max_streak = 0
    for x in vals:
        eq += x
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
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
        "pf": gains / losses if losses else None,
        "max_dd_r": dd,
        "max_losing_streak": max_streak,
    }


def metric_for_mask(rows: List[dict], mask: int, cache: dict) -> dict:
    if mask not in cache:
        cache[mask] = metrics_from_vals(values_from_mask(rows, mask))
    return cache[mask]


def pass_gate(m: dict, gate: dict) -> bool:
    return (
        m.get("trades", 0) >= int(gate["minimum_trades"])
        and (m.get("pf") or 0.0) >= float(gate["pf_min"])
        and (m.get("avg_r") if m.get("avg_r") is not None else -999.0) >= float(gate["avg_r_min"])
    )


def fitness(m: dict, g: dict, spec: dict) -> float:
    if m.get("trades", 0) < int(spec["fitness"]["minimum_trades_before_fitness"]):
        return -1e9
    pf = max(0.01, min(10.0, m.get("pf") or 0.01))
    avg = m.get("avg_r") or 0.0
    dd = m.get("max_dd_r") or 0.0
    c = complexity(g, spec["genome"])
    return avg + 0.10 * math.log(pf) - 0.0025 * dd - 0.0100 * max(0, c - 3)


def push_top(heap: list, limit: int, fit: float, serial: int, rec: dict):
    item = (fit, serial, rec)
    if len(heap) < limit:
        heapq.heappush(heap, item)
    elif fit > heap[0][0]:
        heapq.heapreplace(heap, item)


def bootstrap_positive_probability(vals: List[float], iterations: int, seed: int) -> float:
    if not vals:
        return 0.0
    rng = random.Random(seed)
    n = len(vals)
    pos = 0
    for _ in range(iterations):
        mean = sum(vals[rng.randrange(n)] for _ in range(n)) / n
        pos += mean > 0
    return pos / iterations


def csv_write(path: Path, rows: List[dict]):
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    keys = sorted(set().union(*(r.keys() for r in rows)))
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=keys, extrasaction="ignore")
        w.writeheader(); w.writerows(rows)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default=INPUT_DEFAULT)
    ap.add_argument("--spec", default=SPEC_DEFAULT)
    ap.add_argument("--output-dir", default=OUTDIR_DEFAULT)
    ap.add_argument("--bootstrap-iterations", type=int, default=5000)
    args = ap.parse_args()

    spec = json.loads(Path(args.spec).read_text(encoding="utf-8"))
    rows = load_rows(Path(args.input))
    splits = split_rows(rows, spec)
    if not all(splits.values()):
        raise SystemExit(f"Missing split rows: { {k: len(v) for k, v in splits.items()} }")

    grammar = spec["genome"]
    total_space = expected_space(grammar)
    expected = int(spec["search"]["expected_unique_genomes"])
    if total_space != expected:
        raise SystemExit(f"Genome-space mismatch: computed={total_space} spec={expected}")

    dm = build_masks(splits["discovery"], grammar)
    dcache = {}
    top_pass = []
    top_overall = []
    dpass_count = 0
    evaluated = 0
    max_v = int(spec["search"]["max_validation_candidates"])

    for serial, g in enumerate(genome_space(grammar), 1):
        mask = genome_mask(g, dm)
        met = metric_for_mask(splits["discovery"], mask, dcache)
        fit = fitness(met, g, spec)
        rec = {"genome": g, "fitness": fit, "discovery": met, "complexity": complexity(g, grammar)}
        push_top(top_overall, 25, fit, serial, rec)
        if pass_gate(met, spec["discovery_gate"]):
            dpass_count += 1
            push_top(top_pass, max_v, fit, serial, rec)
        evaluated += 1
        if serial % 25000 == 0:
            print(f"evaluated={serial}/{total_space} unique_masks={len(dcache)} dpass={dpass_count}", flush=True)

    discovery_candidates = [x[2] for x in sorted(top_pass, key=lambda z: (z[0], z[1]), reverse=True)]
    leaderboard = [x[2] for x in sorted(top_overall, key=lambda z: (z[0], z[1]), reverse=True)]

    vm = build_masks(splits["validation"], grammar)
    vcache = {}
    validated = []
    dv_passers = []
    vg = spec["validation_gate"]
    seed_base = 20260913
    for rank, rec in enumerate(discovery_candidates, 1):
        g = rec["genome"]
        mask = genome_mask(g, vm)
        vals = values_from_mask(splits["validation"], mask)
        met = metrics_from_vals(vals)
        prob = bootstrap_positive_probability(vals, args.bootstrap_iterations, sig_seed(g, seed_base))
        vpass = pass_gate(met, vg) and prob >= float(vg["bootstrap_probability_mean_r_positive_min"])
        out = {**rec, "discovery_rank": rank, "validation": met,
               "validation_bootstrap_probability_mean_r_positive": prob,
               "validation_pass": vpass}
        validated.append(out)
        if vpass:
            dv_passers.append(out)

    fm = build_masks(splits["final"], grammar)
    final_cache = {}
    finals = []
    for rec in dv_passers:
        g = rec["genome"]
        mask = genome_mask(g, fm)
        met = metric_for_mask(splits["final"], mask, final_cache)
        finals.append({
            "genome": g,
            "discovery_rank": rec["discovery_rank"],
            "fitness": rec["fitness"],
            "complexity": rec["complexity"],
            "discovery": rec["discovery"],
            "validation": rec["validation"],
            "validation_bootstrap_probability_mean_r_positive": rec["validation_bootstrap_probability_mean_r_positive"],
            "final_holdout": met,
            "final_interpretable": met.get("trades", 0) >= int(spec["final_holdout_reporting"]["minimum_trades_for_interpretation"]),
        })

    summary = {
        "meta": {
            "version": spec["version"],
            "research_only": True,
            "input": args.input,
            "genomes_evaluated": evaluated,
            "expected_genome_space": total_space,
            "split_rows": {k: len(v) for k, v in splits.items()},
            "unique_discovery_trade_subsets": len(dcache),
            "validation_exposure_count": len(validated),
            "final_holdout_exposure_count": len(finals),
            "method": "exhaustive discovery sweep; one-shot validation; conditional final holdout",
        },
        "discovery_gate_pass_count": dpass_count,
        "top_discovery_leaderboard": leaderboard,
        "validation_candidates": validated,
        "discovery_and_validation_passers": len(dv_passers),
        "final_holdout_survivors": finals,
        "anti_overfit_rules": spec["anti_overfit_rules"],
        "limitations": spec["limitations"],
    }

    outdir = Path(args.output_dir); outdir.mkdir(parents=True, exist_ok=True)
    (outdir / "summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True), encoding="utf-8")
    flat_v = []
    for r in validated:
        flat_v.append({
            "rank": r["discovery_rank"], "fitness": r["fitness"], "complexity": r["complexity"],
            "genome": signature(r["genome"]), "d_n": r["discovery"].get("trades"),
            "d_pf": r["discovery"].get("pf"), "d_avg_r": r["discovery"].get("avg_r"),
            "d_dd": r["discovery"].get("max_dd_r"), "v_n": r["validation"].get("trades"),
            "v_pf": r["validation"].get("pf"), "v_avg_r": r["validation"].get("avg_r"),
            "v_dd": r["validation"].get("max_dd_r"),
            "v_boot_p_pos": r["validation_bootstrap_probability_mean_r_positive"],
            "validation_pass": r["validation_pass"],
        })
    csv_write(outdir / "validation_candidates.csv", flat_v)
    csv_write(outdir / "final_survivors.csv", [
        {"genome": signature(r["genome"]), "d_pf": r["discovery"].get("pf"),
         "d_avg_r": r["discovery"].get("avg_r"), "v_pf": r["validation"].get("pf"),
         "v_avg_r": r["validation"].get("avg_r"), "f_n": r["final_holdout"].get("trades"),
         "f_pf": r["final_holdout"].get("pf"), "f_avg_r": r["final_holdout"].get("avg_r"),
         "f_dd": r["final_holdout"].get("max_dd_r"), "final_interpretable": r["final_interpretable"]}
        for r in finals
    ])

    lines = [
        "# Strategy Evolution Mega v2", "",
        f"- Unique genomes exhaustively evaluated on Discovery: **{evaluated:,}**",
        f"- Discovery gate passers: **{dpass_count:,}**",
        f"- Genomes exposed once to Validation: **{len(validated)}**",
        f"- D+V passers allowed to reveal Final Holdout: **{len(finals)}**", "",
        "## Best Discovery genome", "",
        "```json", json.dumps(leaderboard[0] if leaderboard else {}, indent=2, sort_keys=True), "```", "",
        "## Interpretation", "",
        "A high Discovery rank is not an edge. Only D+V survivors may reveal Final Holdout, and even a Final survivor remains retrospective until frozen future-only paper validation.", "",
        "This v2 sweep changes only entry/filter selection over frozen Structure v3.7 rows. It does not fake alternative SL/TP/management outcomes from row-level data.",
    ]
    (outdir / "REPORT.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps({
        "genomes_evaluated": evaluated,
        "discovery_gate_pass_count": dpass_count,
        "validation_exposure_count": len(validated),
        "dv_passers": len(dv_passers),
        "final_holdout_exposure_count": len(finals),
        "best_discovery": leaderboard[0] if leaderboard else None,
    }, indent=2, sort_keys=True), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
