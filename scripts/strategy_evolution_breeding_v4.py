#!/usr/bin/env python3
"""Strategy Evolution Breeding v4.

Research only. No order placement.

Reconstructs the v3 parent pool using Discovery + the already-observed development
segment, requiring positive expectancy and >=20 trades in BOTH segments. It then
expands every parent across five additional causal context genes.

IMPORTANT: the 2024-09..2025-09 segment is DEVELOPMENT, not validation. The Final
Holdout beginning 2025-09-13 is never read by this script.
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
    genome_mask, genome_space, load_rows, metric_for_mask, split_rows,
)
from strategy_evolution_breeding_v3 import EXTRA_GENES, extra_masks, apply_extra, positive

V4_SPEC = Path("research_specs/strategy_evolution_breeding_v4.json")
OUTDIR = Path("backtest_results/strategy_evolution_breeding_v4")
NEW_GENES = (
    "behavior_event_n_min",
    "pump_reversal_rate_min",
    "btc_7d_range_max",
    "veto_btc_bull",
    "veto_behavior_momentum_dominant",
)


def f(x, default=None):
    try:
        if x is None or x == "":
            return default
        v = float(x)
        return v if math.isfinite(v) else default
    except (TypeError, ValueError):
        return default


def row_mask(rows: list[dict], pred) -> int:
    m = 0
    for idx, r in enumerate(rows):
        if pred(r):
            m |= 1 << idx
    return m


def new_masks(rows: list[dict], grammar: dict) -> dict:
    all_mask = (1 << len(rows)) - 1
    return {
        "behavior_event_n_min": {
            x: row_mask(rows, lambda r, x=x: (f(r.get("behavior_event_n"), -1) or -1) >= float(x))
            for x in grammar["behavior_event_n_min"]
        },
        "pump_reversal_rate_min": {
            x: row_mask(rows, lambda r, x=x: (f(r.get("pump_reversal_rate"), -1) or -1) >= float(x))
            for x in grammar["pump_reversal_rate_min"]
        },
        "btc_7d_range_max": {
            x: row_mask(rows, lambda r, x=x: (f(r.get("btc_7d_range"), 999) or 999) <= float(x))
            for x in grammar["btc_7d_range_max"]
        },
        "veto_btc_bull": {
            False: all_mask,
            True: row_mask(rows, lambda r: str(r.get("btc_trend") or "").lower() != "bull"),
        },
        "veto_behavior_momentum_dominant": {
            False: all_mask,
            True: row_mask(rows, lambda r: str(r.get("behavior_regime") or "").upper() != "MOMENTUM_DOMINANT"),
        },
    }


def apply_new(mask: int, g: dict, nm: dict) -> int:
    out = mask
    for k in NEW_GENES:
        out &= nm[k][g[k]]
    return out


def subset_id(mask: int, n: int) -> str:
    raw = mask.to_bytes(max(1, (n + 7) // 8), "little", signed=False)
    return hashlib.sha1(raw).hexdigest()[:16]


def pair_subset_id(dmask: int, dn: int, vmask: int, vn: int) -> str:
    dr = dmask.to_bytes(max(1, (dn + 7) // 8), "little", signed=False)
    vr = vmask.to_bytes(max(1, (vn + 7) // 8), "little", signed=False)
    return hashlib.sha1(dr + b"|" + vr).hexdigest()[:20]


def base_complexity(g: dict, grammar: dict) -> int:
    base = {k: g[k] for k in list(NUM_GENES) + list(BOOL_GENES)}
    return complexity(base, grammar) + sum(bool(g.get(k)) for k in EXTRA_GENES)


def expanded_complexity(g: dict, grammar: dict, v4grammar: dict) -> int:
    c = base_complexity(g, grammar)
    c += int(g["behavior_event_n_min"] != min(v4grammar["behavior_event_n_min"]))
    c += int(g["pump_reversal_rate_min"] != min(v4grammar["pump_reversal_rate_min"]))
    c += int(g["btc_7d_range_max"] != max(v4grammar["btc_7d_range_max"]))
    c += int(bool(g["veto_btc_bull"]))
    c += int(bool(g["veto_behavior_momentum_dominant"]))
    return c


def joint_score(dm: dict, vm: dict, c: int) -> float:
    if min(int(dm.get("trades", 0) or 0), int(vm.get("trades", 0) or 0)) < 20:
        return -1e9
    dpf, vpf = max(.01, dm.get("pf") or .01), max(.01, vm.get("pf") or .01)
    davg, vavg = dm.get("avg_r") or 0.0, vm.get("avg_r") or 0.0
    ddd, vdd = dm.get("max_dd_r") or 0.0, vm.get("max_dd_r") or 0.0
    worst_avg = min(davg, vavg)
    worst_pf = min(dpf, vpf)
    worst_dd = max(ddd, vdd)
    return worst_avg + .10 * math.log(max(.01, min(10.0, worst_pf))) - .0025 * worst_dd - .008 * max(0, c - 6)


def write_csv(path: Path, rows: list[dict]) -> None:
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    keys = list(rows[0].keys())
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=keys)
        w.writeheader(); w.writerows(rows)


def main() -> int:
    base_spec = json.loads(Path(SPEC_DEFAULT).read_text(encoding="utf-8"))
    v4spec = json.loads(V4_SPEC.read_text(encoding="utf-8"))
    rows = load_rows(Path(INPUT_DEFAULT))
    splits = split_rows(rows, base_spec)
    discovery, dev = splits["discovery"], splits["validation"]
    grammar = base_spec["genome"]
    v4g = v4spec["new_genes"]

    dm, vm = build_masks(discovery, grammar), build_masks(dev, grammar)
    dem, vem = extra_masks(discovery), extra_masks(dev)
    dcache: dict[int, dict] = {}
    vcache: dict[int, dict] = {}

    # Reconstruct v3 parents exactly, then keep only two-segment positive N>=20/N>=20.
    base_parents: list[tuple[dict, int]] = []
    for g in genome_space(grammar):
        bm = genome_mask(g, dm)
        met = metric_for_mask(discovery, bm, dcache)
        if positive(met, 20):
            base_parents.append((g, bm))

    parents: list[dict] = []
    for g, dbm in base_parents:
        vbm = genome_mask(g, vm)
        for vals in itertools.product([False, True], repeat=len(EXTRA_GENES)):
            pg = dict(g); pg.update(dict(zip(EXTRA_GENES, vals)))
            dmask = apply_extra(dbm, pg, dem)
            dmet = metric_for_mask(discovery, dmask, dcache)
            if not positive(dmet, 20):
                continue
            vmask = apply_extra(vbm, pg, vem)
            vmet = metric_for_mask(dev, vmask, vcache)
            if not positive(vmet, 20):
                continue
            parents.append({"genome": pg, "dmask": dmask, "vmask": vmask, "dmet": dmet, "vmet": vmet})

    dnm, vnm = new_masks(discovery, v4g), new_masks(dev, v4g)
    choices = [v4g[k] for k in NEW_GENES]
    d_positive: list[dict] = []
    two_positive: list[dict] = []
    next_parents: list[dict] = []

    for pidx, p in enumerate(parents, 1):
        for vals in itertools.product(*choices):
            child = dict(p["genome"]); child.update(dict(zip(NEW_GENES, vals)))
            dmask = apply_new(p["dmask"], child, dnm)
            dmet = metric_for_mask(discovery, dmask, dcache)
            if not positive(dmet, 1):
                continue
            vmask = apply_new(p["vmask"], child, vnm)
            vmet = metric_for_mask(dev, vmask, vcache)
            c = expanded_complexity(child, grammar, v4g)
            rec = {
                "genome": json.dumps(child, sort_keys=True, separators=(",", ":")),
                "d_subset_id": subset_id(dmask, len(discovery)),
                "dev_subset_id": subset_id(vmask, len(dev)),
                "pair_subset_id": pair_subset_id(dmask, len(discovery), vmask, len(dev)),
                "complexity": c,
                "joint_score": joint_score(dmet, vmet, c),
                "d_trades": dmet.get("trades"), "d_pf": dmet.get("pf"), "d_avg_r": dmet.get("avg_r"),
                "d_sum_r": dmet.get("sum_r"), "d_dd": dmet.get("max_dd_r"),
                "dev_trades": vmet.get("trades"), "dev_pf": vmet.get("pf"), "dev_avg_r": vmet.get("avg_r"),
                "dev_sum_r": vmet.get("sum_r"), "dev_dd": vmet.get("max_dd_r"),
                "dev_positive": positive(vmet, 1),
                "next_parent": positive(dmet, 20) and positive(vmet, 20),
            }
            d_positive.append(rec)
            if rec["dev_positive"]:
                two_positive.append(rec)
            if rec["next_parent"]:
                next_parents.append(rec)
        if pidx % 100 == 0:
            print(f"parents={pidx}/{len(parents)} dpos={len(d_positive)} twopos={len(two_positive)} next={len(next_parents)}", flush=True)

    rank_key = lambda r: (
        bool(r["next_parent"]),
        float(r["joint_score"]),
        min(float(r["d_avg_r"] or -999), float(r["dev_avg_r"] or -999)),
        min(float(r["d_pf"] or 0), float(r["dev_pf"] or 0)),
        int(r["d_trades"] or 0) + int(r["dev_trades"] or 0),
        -int(r["complexity"]),
    )
    d_positive.sort(key=rank_key, reverse=True)
    two_positive.sort(key=rank_key, reverse=True)
    next_parents.sort(key=rank_key, reverse=True)

    # Collapse exact behavioral clones for the next generation; keep the simplest/best representative.
    unique: dict[str, dict] = {}
    for r in next_parents:
        key = r["pair_subset_id"]
        prev = unique.get(key)
        if prev is None or rank_key(r) > rank_key(prev):
            unique[key] = r
    unique_next = sorted(unique.values(), key=rank_key, reverse=True)

    OUTDIR.mkdir(parents=True, exist_ok=True)
    write_csv(OUTDIR / "discovery_positive_all.csv", d_positive)
    write_csv(OUTDIR / "two_segment_positive_all.csv", two_positive)
    write_csv(OUTDIR / "next_parent_pool_all.csv", next_parents)
    write_csv(OUTDIR / "next_parent_pool_unique_subsets.csv", unique_next)

    attempted = len(parents)
    for k in NEW_GENES:
        attempted *= len(v4g[k])
    summary = {
        "version": v4spec["version"],
        "research_only": True,
        "final_holdout_read": False,
        "v3_parent_count_two_segment_n20": len(parents),
        "new_genes": v4g,
        "children_attempted": attempted,
        "discovery_positive_children": len(d_positive),
        "two_segment_positive_children": len(two_positive),
        "next_parent_pool_all_count": len(next_parents),
        "next_parent_unique_trade_subsets": len(unique_next),
        "unique_discovery_masks_seen": len(dcache),
        "unique_development_masks_seen": len(vcache),
        "top_50_unique_next_parents": unique_next[:50],
        "development_warning": "Both pre-2025-09-13 segments are development data now. No claim of independent validation is made.",
        "final_rule": "Final holdout is not read. A later frozen shortlist is required before any final-holdout exposure.",
    }
    (OUTDIR / "summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True), encoding="utf-8")
    (OUTDIR / "REPORT.md").write_text(
        "# Strategy Evolution Breeding v4\n\n"
        f"- v3 two-segment N>=20 parents: **{len(parents):,}**\n"
        f"- Children attempted: **{attempted:,}**\n"
        f"- Discovery-positive kept: **{len(d_positive):,}**\n"
        f"- Positive in both development segments: **{len(two_positive):,}**\n"
        f"- Next-parent pool (N>=20 in both): **{len(next_parents):,}**\n"
        f"- Unique effective trade-subset parents: **{len(unique_next):,}**\n\n"
        "Final holdout was not read.\n",
        encoding="utf-8",
    )
    print(json.dumps({k: summary[k] for k in (
        "v3_parent_count_two_segment_n20", "children_attempted", "discovery_positive_children",
        "two_segment_positive_children", "next_parent_pool_all_count", "next_parent_unique_trade_subsets"
    )}, indent=2), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
