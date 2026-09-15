#!/usr/bin/env python3
"""v13 certification-only repair for the v12 champion engine.

Research only. No orders. Final holdout is never read.
The evolutionary engine, fitness, genome, freeze selection, and validation gate
are identical to v12. v13 only fixes the null reference universe and empirical-p
calculation, and increases null Monte Carlo resolution to the preregistered 200 worlds.
"""
from __future__ import annotations

import csv
import json
import math
import statistics
from collections import Counter
from pathlib import Path

import strategy_evolution_champion_v12 as v12

SPEC = Path("research_specs/strategy_evolution_certification_v13.json")
INPUT = Path("backtest_results/structure_v3_7/candidate_trades_v37.csv")
OUT = Path("backtest_results/strategy_evolution_certification_v13")
NULL_FLOOR = -1.0e12


def median(xs):
    xs = [x for x in xs if x is not None]
    return statistics.median(xs) if xs else None


def percentile_with_empty_worlds(scores, q):
    vals = sorted(NULL_FLOOR if x is None else float(x) for x in scores)
    if not vals:
        return None
    idx = max(0, min(len(vals) - 1, math.ceil(float(q) * len(vals)) - 1))
    out = vals[idx]
    return None if out <= NULL_FLOOR / 2 else out


def gene_frequency(items):
    c = Counter(); total = 0
    for item in items:
        total += 1
        for k, val in item["genome"].items():
            c[f"{k}={json.dumps(val, sort_keys=True)}"] += 1
    return c, total


def main():
    spec = json.loads(SPEC.read_text(encoding="utf-8"))
    v12._ACTIVE_FIT = spec["champion_fitness"]

    # Keep v12 accounting/fitness attached to v11's unchanged evolutionary engine.
    v12.v11.make_org = v12.make_org
    v12.v11.apply_season = v12.apply_season
    v12.v11.metrics = v12.champion_metrics

    start = v12.base.ms(spec["evolution_start_utc"])
    end = v12.base.ms(spec["validation_end_utc"])
    with INPUT.open(newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    rows = [r for r in rows if start <= v12.base.i(r.get("entry_t")) < end]
    rows.sort(key=lambda r: v12.base.i(r.get("entry_t")))

    real = [v12.run_world(rows, spec, "real", i) for i in range(int(spec["worlds"]["real_seed_count"]))]
    null = [v12.run_world(rows, spec, "null", i) for i in range(int(spec["worlds"]["null_seed_count"]))]

    null_world_scores = [r["best_validation_score"] for r in null]
    null_numeric = [x for x in null_world_scores if x is not None]
    q = float(spec["champion_certification"]["null_percentile"])
    null_q = percentile_with_empty_worlds(null_world_scores, q)
    null_95 = percentile_with_empty_worlds(null_world_scores, 0.95)
    null_median = percentile_with_empty_worlds(null_world_scores, 0.50)

    certified = []
    total_null_worlds = len(null)
    for run in real:
        for item in run["top"]:
            if not item["evidence_pass"]:
                continue
            s = float(item["validation"]["score"])
            exceed = sum(1 for x in null_world_scores if x is not None and float(x) >= s)
            p = (1 + exceed) / (1 + total_null_worlds)
            passes_null = null_q is not None and s > null_q
            passes_p = p <= float(spec["champion_certification"]["maximum_empirical_p"])
            if passes_null and passes_p:
                certified.append({
                    "run_idx": run["run_idx"],
                    "seed": run["seed"],
                    "empirical_p": p,
                    "null_exceedance_worlds": exceed,
                    "null_world_count": total_null_worlds,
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
    diffs = []
    for g in sorted(set(rc) | set(nc)):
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
            "runs_with_evidence_pass": sum(r["validation_evidence_pass_count"] > 0 for r in real),
            "median_champion_pool_count": median([r["champion_pool_count"] for r in real]),
        },
        "null": {
            "runs": len(null),
            "worlds_with_numeric_champion": len(null_numeric),
            "worlds_without_numeric_champion": len(null) - len(null_numeric),
            "median_best_validation_score": null_median,
            "p95_best_validation_score": null_95,
            "p99_best_validation_score": null_q,
            "runs_with_evidence_pass": sum(r["validation_evidence_pass_count"] > 0 for r in null),
            "median_champion_pool_count": median([r["champion_pool_count"] for r in null]),
        },
        "certification": {
            "minimum_possible_empirical_p": 1.0 / (1.0 + len(null)),
            "maximum_empirical_p": float(spec["champion_certification"]["maximum_empirical_p"]),
            "null_percentile": q,
            "empty_null_world_policy": spec["champion_certification"]["empty_null_world_policy"],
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
        w.writeheader(); w.writerows(diffs)

    report = [
        "# Strategy Evolution Certification v13",
        "",
        "Final Holdout was not read.",
        "",
        "v13 changes certification arithmetic only relative to v12; ecological and strategy-selection rules are unchanged.",
        f"- Real worlds: **{len(real)}**",
        f"- Null worlds: **{len(null)}**",
        f"- Null worlds with numeric champions: **{len(null_numeric)}**",
        f"- Minimum attainable empirical p: **{1/(1+len(null)):.6f}**",
        f"- Null 99th percentile: **{null_q}**",
        f"- Real worlds with evidence-pass candidate: **{summary['real']['runs_with_evidence_pass']}**",
        f"- Null worlds with evidence-pass candidate: **{summary['null']['runs_with_evidence_pass']}**",
        f"- Certified champions: **{len(certified)}** across **{summary['certified_world_count']}** real worlds",
    ]
    (OUT / "REPORT.md").write_text("\n".join(report) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2, sort_keys=True), flush=True)


if __name__ == "__main__":
    main()
