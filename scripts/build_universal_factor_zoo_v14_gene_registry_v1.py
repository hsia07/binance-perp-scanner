#!/usr/bin/env python3
"""Build v14 outcome-blind gene registry from the frozen causal factor panel."""
from __future__ import annotations

import csv
import gzip
import hashlib
import json
import math
from pathlib import Path

SPEC = Path("research_specs/universal_factor_zoo_v14_gene_registry_v1.json")
PARENT = Path("parent/oi_positioning_factor_panel.csv.gz")
OUT = Path("backtest_results/universal_factor_zoo_v14_gene_registry_v1")


def classify(name: str) -> str:
    if name.startswith(("open_interest", "oi_change", "top_trader", "global_long_short", "taker_long_short")):
        return "oi_positioning"
    if name.startswith(("latest_realized_funding", "realized_funding", "funding_", "premium_", "mark_minus_index")):
        return "funding_basis"
    if name.startswith(("quotevol", "median_daily_quotevol", "liquidity_", "volume_impulse")):
        return "liquidity"
    if name.startswith(("breadth_", "median_ret_", "dispersion_", "btc_")):
        return "market_context"
    if name.startswith(("ret_", "rv_", "realized_vol_", "range_", "distance_to_", "atr14_")):
        return "price_volatility"
    return "other_causal"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            b = f.read(1024 * 1024)
            if not b:
                break
            h.update(b)
    return "sha256:" + h.hexdigest()


def main() -> None:
    spec = json.loads(SPEC.read_text(encoding="utf-8"))
    if not PARENT.exists():
        raise SystemExit(f"missing frozen factor parent: {PARENT}")
    OUT.mkdir(parents=True, exist_ok=True)

    with gzip.open(PARENT, "rt", newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        header = reader.fieldnames or []
    excluded = set(spec["hard_exclusions"])
    forbidden = tuple(x.lower() for x in spec["forbidden_sources"])
    candidates = []
    for c in header:
        if c in excluded:
            continue
        lc = c.lower()
        if any(tok in lc for tok in forbidden):
            raise AssertionError(f"forbidden source column present in candidate space: {c}")
        candidates.append(c)

    stats = {c: {"n": 0, "mean": 0.0, "m2": 0.0, "min": None, "max": None} for c in candidates}
    rows = 0
    with gzip.open(PARENT, "rt", newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            rows += 1
            for c in candidates:
                try:
                    x = float(r[c])
                except Exception:
                    continue
                if not math.isfinite(x):
                    continue
                s = stats[c]
                s["n"] += 1
                n = s["n"]
                d = x - s["mean"]
                s["mean"] += d / n
                s["m2"] += d * (x - s["mean"])
                s["min"] = x if s["min"] is None else min(s["min"], x)
                s["max"] = x if s["max"] is None else max(s["max"], x)
    if rows != int(spec["parents"]["factor_rows_expected"]):
        raise AssertionError(("row_count", rows, spec["parents"]["factor_rows_expected"]))

    min_cov = float(spec["quality_rules"]["minimum_finite_coverage"])
    primitive = []
    for c in candidates:
        s = stats[c]
        cov = s["n"] / rows if rows else 0.0
        var = s["m2"] / (s["n"] - 1) if s["n"] > 1 else 0.0
        nonconstant = s["min"] is not None and s["max"] is not None and s["max"] > s["min"]
        enabled = cov >= min_cov and nonconstant
        primitive.append({
            "gene_id": f"primitive::{c}",
            "source_column": c,
            "family": classify(c),
            "finite_count": s["n"],
            "finite_coverage": cov,
            "min": s["min"],
            "max": s["max"],
            "mean": s["mean"] if s["n"] else None,
            "std": math.sqrt(var) if var > 0 else 0.0,
            "enabled": enabled,
            "disabled_reason": None if enabled else ("coverage" if cov < min_cov else "constant"),
            "complexity_cost": 1,
        })

    enabled_cols = [g["source_column"] for g in primitive if g["enabled"]]
    templates = []
    unary = spec["transform_grammar"]["primitive"] + spec["transform_grammar"]["unary"] + spec["transform_grammar"]["time_series"] + spec["transform_grammar"]["cross_section"]
    for c in enabled_cols:
        fam = classify(c)
        for tr in unary:
            templates.append({
                "template_id": f"{c}::{tr}",
                "source_column": c,
                "family": fam,
                "operator": tr,
                "fit_scope": "none" if tr != "clip_train_q01_q99" else "training_partition_only",
                "complexity_cost": 1 if tr in ("identity", "negate") else 2,
            })
        for q in spec["transform_grammar"]["thresholds"]["quantiles"]:
            templates.append({
                "template_id": f"{c}::threshold_q{int(round(q*100)):02d}",
                "source_column": c,
                "family": fam,
                "operator": "threshold",
                "quantile": q,
                "fit_scope": "training_partition_only",
                "complexity_cost": 2,
            })

    pair_count = len(enabled_cols) * (len(enabled_cols) - 1) // 2
    pair_ops = len(spec["transform_grammar"]["pairwise"])
    potential_pairwise_templates = pair_count * pair_ops

    with (OUT / "gene_registry.csv").open("w", newline="", encoding="utf-8") as f:
        fields = ["gene_id", "source_column", "family", "finite_count", "finite_coverage", "min", "max", "mean", "std", "enabled", "disabled_reason", "complexity_cost"]
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader(); w.writerows(primitive)
    (OUT / "gene_templates.json").write_text(json.dumps(templates, indent=2, sort_keys=True), encoding="utf-8")

    family_counts = {}
    for g in primitive:
        if g["enabled"]:
            family_counts[g["family"]] = family_counts.get(g["family"], 0) + 1
    summary = {
        "status": "PASS",
        "rows": rows,
        "input_columns": len(header),
        "primitive_candidates": len(primitive),
        "enabled_primitives": len(enabled_cols),
        "disabled_primitives": len(primitive) - len(enabled_cols),
        "materialized_template_count": len(templates),
        "potential_pairwise_template_count": potential_pairwise_templates,
        "potential_total_template_count": len(templates) + potential_pairwise_templates,
        "family_counts": family_counts,
        "factor_parent_artifact_id": spec["parents"]["factor_artifact_id"],
        "factor_parent_artifact_digest": spec["parents"]["factor_artifact_digest"],
        "factor_panel_file_digest": sha256_file(PARENT),
        "path_parent_artifact_id": spec["parents"]["path_artifact_id"],
        "path_parent_artifact_digest": spec["parents"]["path_artifact_digest"],
        "path_substrate_read": False,
        "strategy_selection": False,
        "future_labels_read": False,
        "outcomes_read": False,
        "final_holdout_read": False,
        "implementation_fix_only": True,
        "taxonomy_fix": "rv_* classified as price_volatility",
    }
    (OUT / "summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True), encoding="utf-8")
    (OUT / "REPORT.md").write_text(
        "# Universal Factor Zoo v14 Gene Registry v1 Fix1\n\n"
        f"Status: **PASS**\n\nRows audited: {rows:,}\n\n"
        f"Enabled primitive genes: {len(enabled_cols)}\n\n"
        f"Materialized unary/threshold templates: {len(templates)}\n\n"
        f"Potential pairwise templates: {potential_pairwise_templates}\n\n"
        "Taxonomy-only implementation fix: `rv_*` belongs to `price_volatility`.\n\n"
        "No strategy outcomes, future-return labels, path outcomes, or Final Holdout were read.\n",
        encoding="utf-8",
    )
    print(json.dumps(summary, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
