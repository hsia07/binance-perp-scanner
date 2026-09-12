#!/usr/bin/env python3
# Triggered after workflow registration; Discovery-only by design.
"""Archive every positive Discovery genome from Strategy Evolution Mega v2.

Research only. Discovery-only rerun: this script NEVER reads Validation or Final
outcomes. It preserves weak-positive genomes for future breeding without weakening
the formal promotion gates.
"""
from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path

from strategy_evolution_mega_v2 import (
    INPUT_DEFAULT, SPEC_DEFAULT, build_masks, complexity, expected_space, genome_mask,
    genome_space, load_rows, metric_for_mask, split_rows,
)

OUTDIR = Path("backtest_results/strategy_evolution_positive_pool_v2_1")


def subset_id(mask: int, n: int) -> str:
    raw = mask.to_bytes(max(1, (n + 7) // 8), "little", signed=False)
    return hashlib.sha1(raw).hexdigest()[:16]


def write_csv(path: Path, rows: list[dict]) -> None:
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    keys = list(rows[0].keys())
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=keys)
        w.writeheader(); w.writerows(rows)


def main() -> int:
    spec = json.loads(Path(SPEC_DEFAULT).read_text(encoding="utf-8"))
    rows = load_rows(Path(INPUT_DEFAULT))
    discovery = split_rows(rows, spec)["discovery"]
    grammar = spec["genome"]
    masks = build_masks(discovery, grammar)
    cache: dict[int, dict] = {}

    positive_all: list[dict] = []
    breeding: list[dict] = []
    robust: list[dict] = []
    total = expected_space(grammar)

    for serial, g in enumerate(genome_space(grammar), 1):
        mask = genome_mask(g, masks)
        m = metric_for_mask(discovery, mask, cache)
        n = int(m.get("trades", 0) or 0)
        avg = m.get("avg_r")
        pf = m.get("pf")
        is_positive = n > 0 and avg is not None and avg > 0 and pf is not None and pf > 1.0
        if not is_positive:
            continue
        rec = {
            "serial": serial,
            "subset_id": subset_id(mask, len(discovery)),
            "trades": n,
            "pf": pf,
            "avg_r": avg,
            "sum_r": m.get("sum_r"),
            "max_dd_r": m.get("max_dd_r"),
            "win_rate": m.get("win_rate"),
            "complexity": complexity(g, grammar),
            "genome": json.dumps(g, sort_keys=True, separators=(",", ":")),
        }
        positive_all.append(rec)
        if n >= 20:
            breeding.append(rec)
        if n >= 40 and pf >= 1.10 and avg >= 0.02:
            robust.append(rec)

    key = lambda r: (float(r["avg_r"]), float(r["pf"]), int(r["trades"]), -int(r["complexity"]))
    positive_all.sort(key=key, reverse=True)
    breeding.sort(key=key, reverse=True)
    robust.sort(key=key, reverse=True)

    OUTDIR.mkdir(parents=True, exist_ok=True)
    write_csv(OUTDIR / "positive_discovery_all.csv", positive_all)
    write_csv(OUTDIR / "breeding_pool_n20.csv", breeding)
    write_csv(OUTDIR / "robust_discovery_pool.csv", robust)

    summary = {
        "version": "strategy_evolution_positive_pool_v2_1",
        "research_only": True,
        "discovery_only": True,
        "validation_read": False,
        "final_holdout_read": False,
        "genomes_evaluated": total,
        "discovery_rows": len(discovery),
        "unique_trade_subsets": len(cache),
        "positive_definition": "trades>0 AND avg_r>0 AND pf>1.0",
        "positive_all_count": len(positive_all),
        "breeding_pool_definition": "positive AND trades>=20",
        "breeding_pool_count": len(breeding),
        "robust_pool_definition": "trades>=40 AND pf>=1.10 AND avg_r>=0.02",
        "robust_pool_count": len(robust),
        "top_positive": positive_all[:25],
        "note": "Positive/weak-positive genomes are preserved for breeding only. Preservation is not evidence of edge and does not weaken the locked Validation/Final gates.",
    }
    (OUTDIR / "summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True), encoding="utf-8")
    (OUTDIR / "REPORT.md").write_text(
        "# Positive Discovery Survivor Pool v2.1\n\n"
        f"- Evaluated: **{total:,}** genomes\n"
        f"- All positive archived: **{len(positive_all):,}**\n"
        f"- Breeding pool (N>=20): **{len(breeding):,}**\n"
        f"- Robust Discovery pool: **{len(robust):,}**\n\n"
        "This rerun reads Discovery only. Validation and Final Holdout are not opened.\n",
        encoding="utf-8",
    )
    print(json.dumps({k: summary[k] for k in (
        "genomes_evaluated", "positive_all_count", "breeding_pool_count", "robust_pool_count"
    )}, indent=2), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
