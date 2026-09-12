#!/usr/bin/env python3
"""v3.7 frozen Regime Score v1 retrospective diagnostic.

This script implements the exact specification in research_specs/regime_score_v1.json.
It does NOT change the frozen Candidate A entry, stop, target, fees, or raw outcome.

Methodological status
---------------------
- The score definition is frozen before this v3.7 run.
- Feature normalization is causal: each candidate uses only prior candidate-context
  observations from the preceding 180 days; current/future observations are excluded.
- HOWEVER, v3.7 still reuses the same historical trade sample that motivated v3.6.
  Therefore all performance results here are retrospective diagnostics, NOT untouched
  validation and NOT approval for live trading.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import random
import statistics
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

DAY_MS = 24 * 60 * 60 * 1000


def f(x, default=None):
    try:
        if x is None or x == "":
            return default
        v = float(x)
        if not math.isfinite(v):
            return default
        return v
    except (TypeError, ValueError):
        return default


def i(x, default=0):
    try:
        return int(float(x))
    except (TypeError, ValueError):
        return default


def load_rows(path: Path) -> List[dict]:
    with path.open(newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    rows.sort(key=lambda r: i(r.get("entry_t")))
    return rows


def percentile_midrank(value: float, history: List[float]) -> Optional[float]:
    if value is None or not history:
        return None
    less = sum(x < value for x in history)
    equal = sum(x == value for x in history)
    return (less + 0.5 * equal) / len(history)


def moderate_transform(p: float) -> float:
    return max(0.0, min(1.0, 1.0 - 2.0 * abs(p - 0.5)))


def max_dd(rs: List[float]) -> float:
    eq = peak = dd = 0.0
    for r in rs:
        eq += r
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
    return dd


def metrics_from_values(values: List[float]) -> dict:
    if not values:
        return {"n": 0}
    gains = sum(x for x in values if x > 0)
    losses = abs(sum(x for x in values if x <= 0))
    wins = sum(x > 0 for x in values)
    streak = max_streak = 0
    for x in values:
        if x <= 0:
            streak += 1
            max_streak = max(max_streak, streak)
        else:
            streak = 0
    return {
        "n": len(values),
        "win_rate": wins / len(values),
        "avg_r": statistics.mean(values),
        "median_r": statistics.median(values),
        "sum_r": sum(values),
        "pf": gains / losses if losses else None,
        "max_dd_r": max_dd(values),
        "max_losing_streak": max_streak,
    }


def allocated_metrics(rows: List[dict]) -> dict:
    if not rows:
        return {"signals": 0, "active_signals": 0, "exposure_r": 0.0}
    vals = [f(r.get("v37_weighted_net_r"), 0.0) for r in rows]
    raw = [f(r.get("net_r"), 0.0) for r in rows]
    weights = [f(r.get("v37_risk_weight"), 0.0) for r in rows]
    gains = sum(x for x in vals if x > 0)
    losses = abs(sum(x for x in vals if x <= 0))
    exposure = sum(weights)
    return {
        "signals": len(rows),
        "active_signals": sum(w > 0 for w in weights),
        "exposure_r": exposure,
        "full_risk_equivalent_trades": exposure,
        "sum_r": sum(vals),
        "avg_r_per_signal": statistics.mean(vals),
        "avg_r_per_allocated_r": sum(vals) / exposure if exposure else None,
        "pf": gains / losses if losses else None,
        "max_dd_r": max_dd(vals),
        "raw_avg_r": statistics.mean(raw),
        "raw_sum_r": sum(raw),
    }


def six_month_bucket(entry_t_ms: int) -> str:
    dt = datetime.fromtimestamp(entry_t_ms / 1000, tz=timezone.utc)
    return f"{dt.year}-H{1 if dt.month <= 6 else 2}"


def risk_tier(score: Optional[float], ready: bool) -> Tuple[float, str]:
    if not ready or score is None:
        return 0.25, "WARMUP"
    if score >= 0.75:
        return 1.00, "STRONG"
    if score >= 0.55:
        return 0.50, "FAVORABLE"
    if score >= 0.35:
        return 0.25, "NEUTRAL"
    return 0.10, "HOSTILE"


def build_score(rows: List[dict], lookback_days=180, min_history=20) -> Tuple[List[dict], dict]:
    feature_defs = {
        "pump_reversal_rate_14d": "high",
        "median_pump_return_14d": "high",
        "dispersion_24h": "high",
        "dispersion_7d": "high",
        "breadth_24h_pos": "high",
        "breadth_24h_gt3": "high",
        "median_quotevol_ratio_24h_to_30d": "moderate",
    }
    enriched = []
    leakage_violations = 0
    history_counts = []

    for idx, r in enumerate(rows):
        et = i(r.get("entry_t"))
        cutoff = et - lookback_days * DAY_MS
        prior = []
        for p in rows[:idx]:
            pt = i(p.get("entry_t"))
            if pt >= et:
                leakage_violations += 1
                continue
            if pt >= cutoff:
                prior.append(p)
        history_counts.append(len(prior))

        percentiles: Dict[str, Optional[float]] = {}
        feature_ready = True
        for field, direction in feature_defs.items():
            value = f(r.get(field))
            hist = [f(p.get(field)) for p in prior]
            hist = [x for x in hist if x is not None]
            if value is None or len(hist) < min_history:
                percentiles[field] = None
                feature_ready = False
                continue
            pctl = percentile_midrank(value, hist)
            if pctl is None:
                percentiles[field] = None
                feature_ready = False
            elif direction == "moderate":
                percentiles[field] = moderate_transform(pctl)
            else:
                percentiles[field] = pctl

        ready = feature_ready and len(prior) >= min_history
        score = None
        pump = dispersion = breadth = volume = None
        if ready:
            pump = (
                0.60 * percentiles["pump_reversal_rate_14d"]
                + 0.40 * percentiles["median_pump_return_14d"]
            )
            dispersion = (
                0.50 * percentiles["dispersion_24h"]
                + 0.50 * percentiles["dispersion_7d"]
            )
            breadth = (
                0.60 * percentiles["breadth_24h_pos"]
                + 0.40 * percentiles["breadth_24h_gt3"]
            )
            volume = percentiles["median_quotevol_ratio_24h_to_30d"]
            score = 0.40 * pump + 0.30 * dispersion + 0.20 * breadth + 0.10 * volume

        weight, tier = risk_tier(score, ready)
        y = dict(r)
        y.update({
            "v37_history_n": len(prior),
            "v37_ready": ready,
            "v37_pump_quality": pump,
            "v37_dispersion_score": dispersion,
            "v37_breadth_score": breadth,
            "v37_volume_score": volume,
            "v37_regime_score": score,
            "v37_regime_tier": tier,
            "v37_risk_weight": weight,
            "v37_weighted_net_r": weight * f(r.get("net_r"), 0.0),
        })
        for field, val in percentiles.items():
            y[f"v37_norm_{field}"] = val
        enriched.append(y)

    audit = {
        "leakage_violations": leakage_violations,
        "minimum_entry_history_n": min(history_counts) if history_counts else 0,
        "median_entry_history_n": statistics.median(history_counts) if history_counts else 0,
        "maximum_entry_history_n": max(history_counts) if history_counts else 0,
        "ready_n": sum(str(r.get("v37_ready")).lower() == "true" or r.get("v37_ready") is True for r in enriched),
        "warmup_n": sum(r.get("v37_regime_tier") == "WARMUP" for r in enriched),
    }
    return enriched, audit


def bootstrap_allocated(rows: List[dict], iterations=10000, seed=37001) -> dict:
    if not rows:
        return {"n": 0}
    rng = random.Random(seed)
    n = len(rows)
    alloc_exp = []
    realized = []
    delta_vs_base = []
    for _ in range(iterations):
        sample = [rows[rng.randrange(n)] for _ in range(n)]
        ws = [f(r.get("v37_risk_weight"), 0.0) for r in sample]
        rs = [f(r.get("net_r"), 0.0) for r in sample]
        wr = [w * rr for w, rr in zip(ws, rs)]
        exp = sum(ws)
        ae = sum(wr) / exp if exp else 0.0
        base = sum(rs) / n
        alloc_exp.append(ae)
        realized.append(sum(wr) / n)
        delta_vs_base.append(ae - base)

    def qs(xs):
        xs = sorted(xs)
        def q(p):
            return xs[min(len(xs) - 1, max(0, int(round((len(xs) - 1) * p))))]
        return {"p2_5": q(0.025), "p50": q(0.50), "p97_5": q(0.975)}

    return {
        "n": n,
        "iterations": iterations,
        "allocated_r_expectancy": qs(alloc_exp),
        "realized_r_per_signal": qs(realized),
        "allocated_expectancy_minus_baseline_mean": qs(delta_vs_base),
    }


def bootstrap_top_bottom(ready_rows: List[dict], iterations=10000, seed=37002) -> dict:
    strong = [f(r.get("net_r"), 0.0) for r in ready_rows if r.get("v37_regime_tier") in ("STRONG", "FAVORABLE")]
    weak = [f(r.get("net_r"), 0.0) for r in ready_rows if r.get("v37_regime_tier") in ("NEUTRAL", "HOSTILE")]
    if not strong or not weak:
        return {"strong_n": len(strong), "weak_n": len(weak)}
    rng = random.Random(seed)
    diffs = []
    for _ in range(iterations):
        a = sum(strong[rng.randrange(len(strong))] for _ in strong) / len(strong)
        b = sum(weak[rng.randrange(len(weak))] for _ in weak) / len(weak)
        diffs.append(a - b)
    diffs.sort()
    def q(p):
        return diffs[min(len(diffs) - 1, max(0, int(round((len(diffs) - 1) * p))))]
    return {
        "strong_n": len(strong),
        "weak_n": len(weak),
        "observed_diff_r": statistics.mean(strong) - statistics.mean(weak),
        "p2_5": q(.025),
        "p50": q(.50),
        "p97_5": q(.975),
        "iterations": iterations,
    }


def rankdata(vals: List[float]) -> List[float]:
    order = sorted(range(len(vals)), key=lambda k: vals[k])
    ranks = [0.0] * len(vals)
    pos = 0
    while pos < len(order):
        end = pos + 1
        while end < len(order) and vals[order[end]] == vals[order[pos]]:
            end += 1
        rank = (pos + end - 1) / 2.0 + 1.0
        for j in range(pos, end):
            ranks[order[j]] = rank
        pos = end
    return ranks


def pearson(a: List[float], b: List[float]) -> Optional[float]:
    if len(a) != len(b) or len(a) < 3:
        return None
    ma, mb = statistics.mean(a), statistics.mean(b)
    va = sum((x - ma) ** 2 for x in a)
    vb = sum((x - mb) ** 2 for x in b)
    if va == 0 or vb == 0:
        return None
    return sum((x - ma) * (y - mb) for x, y in zip(a, b)) / math.sqrt(va * vb)


def score_outcome_spearman(ready_rows: List[dict]) -> Optional[float]:
    scores = [f(r.get("v37_regime_score")) for r in ready_rows]
    outs = [f(r.get("net_r"), 0.0) for r in ready_rows]
    pairs = [(s, o) for s, o in zip(scores, outs) if s is not None]
    if len(pairs) < 3:
        return None
    s, o = zip(*pairs)
    return pearson(rankdata(list(s)), rankdata(list(o)))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default="backtest_results/structure_v3_6/candidate_trades_autopsy.csv")
    ap.add_argument("--spec", default="research_specs/regime_score_v1.json")
    ap.add_argument("--output-dir", default="backtest_results/structure_v3_7")
    args = ap.parse_args()

    spec = json.loads(Path(args.spec).read_text(encoding="utf-8"))
    rows = load_rows(Path(args.input))
    if not rows:
        raise SystemExit("No v3.6 frozen rows found")

    lookback = int(spec["normalization"]["lookback_days"])
    min_hist = int(spec["normalization"]["minimum_prior_observations"])
    enriched, audit = build_score(rows, lookback_days=lookback, min_history=min_hist)
    ready = [r for r in enriched if r.get("v37_ready") is True]

    baseline_vals = [f(r.get("net_r"), 0.0) for r in enriched]
    baseline = metrics_from_values(baseline_vals)
    allocated = allocated_metrics(enriched)

    tiers = ["WARMUP", "HOSTILE", "NEUTRAL", "FAVORABLE", "STRONG"]
    tier_stats = {}
    for tier in tiers:
        xs = [r for r in enriched if r.get("v37_regime_tier") == tier]
        tier_stats[tier] = {
            "raw": metrics_from_values([f(r.get("net_r"), 0.0) for r in xs]),
            "allocated": allocated_metrics(xs),
        }

    years = sorted({str(r.get("year")) for r in enriched})
    by_year = {}
    for y in years:
        xs = [r for r in enriched if str(r.get("year")) == y]
        by_year[y] = {
            "baseline": metrics_from_values([f(r.get("net_r"), 0.0) for r in xs]),
            "allocated": allocated_metrics(xs),
            "tier_counts": dict(Counter(r.get("v37_regime_tier") for r in xs)),
        }

    segments = sorted({str(r.get("segment")) for r in enriched})
    by_segment = {}
    for s in segments:
        xs = [r for r in enriched if str(r.get("segment")) == s]
        by_segment[s] = {
            "baseline": metrics_from_values([f(r.get("net_r"), 0.0) for r in xs]),
            "allocated": allocated_metrics(xs),
        }

    six_month = {}
    for bucket in sorted({six_month_bucket(i(r.get("entry_t"))) for r in enriched}):
        xs = [r for r in enriched if six_month_bucket(i(r.get("entry_t"))) == bucket]
        six_month[bucket] = {
            "baseline": metrics_from_values([f(r.get("net_r"), 0.0) for r in xs]),
            "allocated": allocated_metrics(xs),
            "tier_counts": dict(Counter(r.get("v37_regime_tier") for r in xs)),
        }

    top_bottom = bootstrap_top_bottom(ready)
    boot_alloc = bootstrap_allocated(enriched)
    spearman = score_outcome_spearman(ready)

    # Retrospective sanity checks only. These do not constitute validation.
    strong_fav = [r for r in ready if r.get("v37_regime_tier") in ("STRONG", "FAVORABLE")]
    neutral_hostile = [r for r in ready if r.get("v37_regime_tier") in ("NEUTRAL", "HOSTILE")]
    hi_avg = statistics.mean([f(r.get("net_r"), 0.0) for r in strong_fav]) if strong_fav else None
    lo_avg = statistics.mean([f(r.get("net_r"), 0.0) for r in neutral_hostile]) if neutral_hostile else None
    checks = {
        "causal_leakage_audit_zero": audit["leakage_violations"] == 0,
        "ready_fraction_ge_80pct": len(ready) >= 0.80 * len(enriched),
        "higher_score_group_avg_r_gt_lower_score_group": hi_avg is not None and lo_avg is not None and hi_avg > lo_avg,
        "allocated_pf_ge_1_10": (allocated.get("pf") or 0) >= 1.10,
        "allocated_dd_below_baseline": allocated.get("max_dd_r", 1e9) < baseline.get("max_dd_r", 0),
        "warning": "These are retrospective sanity checks on the discovery sample, not promotion criteria.",
    }

    summary = {
        "meta": {
            "input": args.input,
            "spec": args.spec,
            "signals": len(enriched),
            "spec_version": spec.get("version"),
            "score_frozen_before_run": True,
            "validation_status": "RETROSPECTIVE_DIAGNOSTIC_ONLY",
            "same_sample_warning": "v3.7 reuses the historical sample that informed v3.6 discovery. Even causal time normalization does not make this untouched validation.",
            "survivorship_warning": "Underlying universe still inherits current-universe survivorship bias; delisted historical perpetuals remain incomplete.",
            "funding_oi_warning": "Funding/OI intentionally excluded because full-history coverage is incomplete.",
        },
        "causal_audit": audit,
        "baseline": baseline,
        "allocated": allocated,
        "risk_weight_counts": dict(sorted(Counter(f"{f(r.get('v37_risk_weight'), 0.0):.2f}" for r in enriched).items())),
        "tier_stats": tier_stats,
        "by_year": by_year,
        "by_segment": by_segment,
        "six_month_windows": six_month,
        "score_outcome_spearman_ready_rows": spearman,
        "bootstrap_high_score_minus_low_score": top_bottom,
        "bootstrap_allocated": boot_alloc,
        "retrospective_sanity_checks": checks,
    }

    outdir = Path(args.output_dir)
    outdir.mkdir(parents=True, exist_ok=True)
    (outdir / "summary_v37.json").write_text(json.dumps(summary, indent=2, sort_keys=True), encoding="utf-8")
    (outdir / "REGIME_SCORE_V1_FREEZE.json").write_text(json.dumps(spec, indent=2, sort_keys=True), encoding="utf-8")

    keys = list(enriched[0].keys())
    with (outdir / "candidate_trades_v37.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=keys)
        w.writeheader()
        w.writerows(enriched)

    lines = [
        "# v3.7 Frozen Regime Score v1",
        "",
        "Retrospective diagnostic only. Same historical sample as v3.6 discovery; no live promotion is permitted from this run.",
        "",
        "## Frozen score",
        "",
        "- 40% pump quality: 60% causal percentile of 14d pump reversal rate + 40% causal percentile of median 14d pump return.",
        "- 30% dispersion: equal-weight causal percentiles of 24h and 7d cross-sectional dispersion.",
        "- 20% breadth: 60% breadth_24h_pos + 40% breadth_24h_gt3 causal percentiles.",
        "- 10% volume activity: centered percentile score; both unusually cold and unusually hot activity are penalized.",
        "- Percentile history: only prior candidate-context observations in trailing 180d; minimum 20 observations.",
        "- Risk tiers: >=0.75=1R; 0.55-0.75=0.5R; 0.35-0.55=0.25R; <0.35=0.1R; warmup=0.25R.",
        "",
        "## Baseline",
        "",
        json.dumps(baseline, sort_keys=True),
        "",
        "## Allocated",
        "",
        json.dumps(allocated, sort_keys=True),
        "",
        "## Tier raw performance",
        "",
    ]
    for tier in tiers:
        lines += [f"### {tier}", "", json.dumps(tier_stats[tier], sort_keys=True), ""]
    lines += [
        "## By year",
        "",
        json.dumps(by_year, sort_keys=True),
        "",
        "## By segment",
        "",
        json.dumps(by_segment, sort_keys=True),
        "",
        "## Six-month windows",
        "",
        json.dumps(six_month, sort_keys=True),
        "",
        "## Bootstrap",
        "",
        json.dumps({"high_minus_low": top_bottom, "allocated": boot_alloc}, sort_keys=True),
        "",
        "## Retrospective sanity checks",
        "",
        json.dumps(checks, sort_keys=True),
        "",
        "## Caveats",
        "",
        "1. v3.7 is not an untouched validation. It only freezes and sanity-checks a score discovered from v3.6.",
        "2. Percentiles are causal in time, but normalization observations occur only at candidate timestamps.",
        "3. Funding/OI remain excluded because full-history coverage is incomplete.",
        "4. Current-universe survivorship bias remains.",
        "5. The next legitimate efficacy test is a separately locked walk-forward/untouched historical test and forward paper tracking.",
    ]
    (outdir / "REPORT_v37.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2, sort_keys=True), flush=True)


if __name__ == "__main__":
    main()
