#!/usr/bin/env python3
"""Strategy Evolution Breeding v3.

Research only. No order placement.

Reconstructs every v2 Discovery-positive genome with >=20 trades, keeps them as
parents, then expands each parent through four additional causal/filter genes:
require_alt_hot, veto_high_vol, veto_deep_drawdown, require_v37_ready.

Methodology note: the old Validation window has already been observed in v2, so in
v3 it is explicitly a DEVELOPMENT SCREEN only. FINAL HOLDOUT IS NEVER READ here.
"""
from __future__ import annotations

import csv
import hashlib
import itertools
import json
import math
from pathlib import Path

from strategy_evolution_mega_v2 import (
    BOOL_GENES, NUM_GENES, INPUT_DEFAULT, SPEC_DEFAULT, build_masks, complexity,
    expected_space, genome_mask, genome_space, load_rows, metric_for_mask,
    metrics_from_vals, split_rows, values_from_mask,
)

OUTDIR = Path("backtest_results/strategy_evolution_breeding_v3")
EXTRA_GENES = (
    "require_alt_hot",
    "veto_high_vol",
    "veto_deep_drawdown",
    "require_v37_ready",
)


def b(x) -> bool:
    if isinstance(x, bool):
        return x
    return str(x).strip().lower() in {"1", "true", "yes", "y"}


def row_mask(rows: list[dict], pred) -> int:
    m = 0
    for idx, r in enumerate(rows):
        if pred(r):
            m |= 1 << idx
    return m


def extra_masks(rows: list[dict]) -> dict:
    all_mask = (1 << len(rows)) - 1
    return {
        "require_alt_hot": {False: all_mask, True: row_mask(rows, lambda r: b(r.get("alt_hot")))},
        "veto_high_vol": {False: all_mask, True: row_mask(rows, lambda r: not b(r.get("high_vol")))},
        "veto_deep_drawdown": {False: all_mask, True: row_mask(rows, lambda r: not b(r.get("deep_drawdown")))},
        "require_v37_ready": {False: all_mask, True: row_mask(rows, lambda r: b(r.get("v37_ready")))},
    }


def apply_extra(mask: int, g: dict, em: dict) -> int:
    out = mask
    for k in EXTRA_GENES:
        out &= em[k][bool(g[k])]
    return out


def positive(m: dict, min_n: int = 1) -> bool:
    n = int(m.get("trades", 0) or 0)
    avg = m.get("avg_r")
    pf = m.get("pf")
    return n >= min_n and avg is not None and avg > 0 and pf is not None and pf > 1.0


def robust(m: dict) -> bool:
    return (
        int(m.get("trades", 0) or 0) >= 40
        and (m.get("pf") or 0.0) >= 1.10
        and (m.get("avg_r") if m.get("avg_r") is not None else -999) >= 0.02
    )


def subset_id(mask: int, n: int) -> str:
    raw = mask.to_bytes(max(1, (n + 7) // 8), "little", signed=False)
    return hashlib.sha1(raw).hexdigest()[:16]


def expanded_complexity(g: dict, grammar: dict) -> int:
    base = {k: g[k] for k in list(NUM_GENES) + list(BOOL_GENES)}
    return complexity(base, grammar) + sum(bool(g[k]) for k in EXTRA_GENES)


def fit(m: dict, c: int) -> float:
    if int(m.get("trades", 0) or 0) < 20:
        return -1e9
    pf = max(0.01, min(10.0, m.get("pf") or 0.01))
    avg = m.get("avg_r") or 0.0
    dd = m.get("max_dd_r") or 0.0
    return avg + 0.10 * math.log(pf) - 0.0025 * dd - 0.0100 * max(0, c - 4)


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
    splits = split_rows(rows, spec)
    discovery = splits["discovery"]
    dev = splits["validation"]
    grammar = spec["genome"]

    dm = build_masks(discovery, grammar)
    dec = extra_masks(discovery)
    dcache: dict[int, dict] = {}

    parents: list[tuple[dict, int, dict]] = []
    for g in genome_space(grammar):
        bm = genome_mask(g, dm)
        met = metric_for_mask(discovery, bm, dcache)
        if positive(met, 20):
            parents.append((g, bm, met))

    expanded: list[dict] = []
    for parent, base_mask, parent_met in parents:
        for vals in itertools.product([False, True], repeat=len(EXTRA_GENES)):
            child = dict(parent)
            child.update(dict(zip(EXTRA_GENES, vals)))
            mask = apply_extra(base_mask, child, dec)
            met = metric_for_mask(discovery, mask, dcache)
            if not positive(met, 1):
                continue
            c = expanded_complexity(child, grammar)
            expanded.append({
                "genome": child,
                "subset_id": subset_id(mask, len(discovery)),
                "d_trades": met.get("trades"),
                "d_pf": met.get("pf"),
                "d_avg_r": met.get("avg_r"),
                "d_sum_r": met.get("sum_r"),
                "d_dd": met.get("max_dd_r"),
                "complexity": c,
                "fitness": fit(met, c),
                "d_breeding_eligible": positive(met, 20),
                "d_robust": robust(met),
            })

    # The old validation period is development-only now; read every positive child,
    # keep all results, and never open Final in this script.
    vm = build_masks(dev, grammar)
    vec = extra_masks(dev)
    vcache: dict[int, dict] = {}
    screened: list[dict] = []
    two_segment_positive = 0
    for rec in expanded:
        g = rec["genome"]
        base = {k: g[k] for k in list(NUM_GENES) + list(BOOL_GENES)}
        mask = apply_extra(genome_mask(base, vm), g, vec)
        met = metric_for_mask(dev, mask, vcache)
        out = dict(rec)
        out.update({
            "dev_trades": met.get("trades"),
            "dev_pf": met.get("pf"),
            "dev_avg_r": met.get("avg_r"),
            "dev_sum_r": met.get("sum_r"),
            "dev_dd": met.get("max_dd_r"),
            "dev_positive": positive(met, 1),
            "two_segment_positive": positive(met, 1),
        })
        two_segment_positive += int(out["two_segment_positive"])
        screened.append(out)

    screened.sort(
        key=lambda r: (
            bool(r["two_segment_positive"]),
            min(float(r["d_avg_r"] or -999), float(r["dev_avg_r"] or -999)),
            min(float(r["d_pf"] or 0), float(r["dev_pf"] or 0)),
            int(r["d_trades"] or 0) + int(r["dev_trades"] or 0),
            -int(r["complexity"]),
        ),
        reverse=True,
    )

    OUTDIR.mkdir(parents=True, exist_ok=True)
    flat = []
    for rank, r in enumerate(screened, 1):
        flat.append({
            "rank": rank,
            "genome": json.dumps(r["genome"], sort_keys=True, separators=(",", ":")),
            "subset_id": r["subset_id"],
            "complexity": r["complexity"],
            "fitness": r["fitness"],
            "d_trades": r["d_trades"], "d_pf": r["d_pf"], "d_avg_r": r["d_avg_r"],
            "d_sum_r": r["d_sum_r"], "d_dd": r["d_dd"],
            "d_breeding_eligible": r["d_breeding_eligible"], "d_robust": r["d_robust"],
            "dev_trades": r["dev_trades"], "dev_pf": r["dev_pf"], "dev_avg_r": r["dev_avg_r"],
            "dev_sum_r": r["dev_sum_r"], "dev_dd": r["dev_dd"],
            "dev_positive": r["dev_positive"], "two_segment_positive": r["two_segment_positive"],
        })
    write_csv(OUTDIR / "all_positive_children_screened.csv", flat)
    write_csv(OUTDIR / "two_segment_positive.csv", [r for r in flat if r["two_segment_positive"]])

    summary = {
        "version": "strategy_evolution_breeding_v3",
        "research_only": True,
        "final_holdout_read": False,
        "base_genome_space_scanned_to_reconstruct_parents": expected_space(grammar),
        "parent_definition": "Discovery avg_r>0 AND pf>1 AND trades>=20",
        "parent_count": len(parents),
        "extra_genes": list(EXTRA_GENES),
        "expanded_children_attempted": len(parents) * (2 ** len(EXTRA_GENES)),
        "discovery_positive_children": len(expanded),
        "discovery_breeding_eligible_children": sum(bool(r["d_breeding_eligible"]) for r in expanded),
        "discovery_robust_children": sum(bool(r["d_robust"]) for r in expanded),
        "development_screened_children": len(screened),
        "two_segment_positive_count": two_segment_positive,
        "development_warning": "The 2024-09 to 2025-09 window was already observed during v2 and is development-only in v3. It is not independent validation.",
        "final_rule": "Final holdout is never opened by this experiment. A later freeze must select candidates before any final-holdout read.",
        "top_50": flat[:50],
    }
    (OUTDIR / "summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True), encoding="utf-8")
    (OUTDIR / "REPORT.md").write_text(
        "# Strategy Evolution Breeding v3\n\n"
        f"- Positive N>=20 parents: **{len(parents):,}**\n"
        f"- Expanded children attempted: **{len(parents) * 16:,}**\n"
        f"- Discovery-positive children kept: **{len(expanded):,}**\n"
        f"- Positive in both Discovery + development screen: **{two_segment_positive:,}**\n\n"
        "Final holdout was not read.\n",
        encoding="utf-8",
    )
    print(json.dumps({k: summary[k] for k in (
        "parent_count", "expanded_children_attempted", "discovery_positive_children",
        "discovery_breeding_eligible_children", "discovery_robust_children",
        "two_segment_positive_count"
    )}, indent=2), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
