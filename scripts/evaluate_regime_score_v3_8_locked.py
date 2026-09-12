#!/usr/bin/env python3
"""v3.8 locked temporal-stability diagnostic for frozen Regime Score v1.

This script does NOT retune the v3.7 score or Candidate A. It consumes the exact
v3.7 scored trade rows and asks only whether the fixed allocation behaves coherently
through time. Because v3.6 inspected this overall historical period, these results
are NOT untouched validation. True promotion evidence must come from forward-paper
trades generated after the freeze date in research_specs/v38_validation_plan.json.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import statistics
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional

DAY_MS = 24 * 60 * 60 * 1000


def f(x, default=0.0):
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


def load_rows(path: Path) -> List[dict]:
    with path.open(newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    rows.sort(key=lambda r: i(r.get("entry_t")))
    return rows


def max_dd(values: List[float]) -> float:
    eq = peak = dd = 0.0
    for x in values:
        eq += x
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
    return dd


def raw_metrics(rows: List[dict]) -> dict:
    if not rows:
        return {"n": 0}
    xs = [f(r.get("net_r")) for r in rows]
    gains = sum(x for x in xs if x > 0)
    losses = abs(sum(x for x in xs if x <= 0))
    return {
        "n": len(xs),
        "avg_r": statistics.mean(xs),
        "median_r": statistics.median(xs),
        "sum_r": sum(xs),
        "pf": gains / losses if losses else None,
        "win_rate": sum(x > 0 for x in xs) / len(xs),
        "max_dd_r": max_dd(xs),
    }


def allocated_metrics(rows: List[dict]) -> dict:
    if not rows:
        return {"signals": 0, "active_signals": 0, "exposure_r": 0.0}
    weights = [f(r.get("v37_risk_weight")) for r in rows]
    raw = [f(r.get("net_r")) for r in rows]
    vals = [w * x for w, x in zip(weights, raw)]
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
    }


def group_diff(rows: List[dict], high_labels, low_labels) -> dict:
    hi = [r for r in rows if r.get("v37_regime_tier") in high_labels]
    lo = [r for r in rows if r.get("v37_regime_tier") in low_labels]
    hm = raw_metrics(hi)
    lm = raw_metrics(lo)
    diff = None
    if hm.get("n", 0) and lm.get("n", 0):
        diff = hm["avg_r"] - lm["avg_r"]
    return {"high": hm, "low": lm, "high_minus_low_avg_r": diff}


def dt_from_ms(ms: int) -> datetime:
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc)


def quarter_key(ms: int) -> str:
    d = dt_from_ms(ms)
    return f"{d.year}-Q{((d.month - 1) // 3) + 1}"


def window_summary(rows: List[dict], high_labels, low_labels) -> dict:
    return {
        "baseline": raw_metrics(rows),
        "allocated": allocated_metrics(rows),
        "score_groups": group_diff(rows, high_labels, low_labels),
        "tier_counts": dict(sorted(Counter(r.get("v37_regime_tier") for r in rows).items())),
    }


def audit_order(rows: List[dict]) -> dict:
    strict_future_violations = 0
    same_timestamp_prior_pairs = 0
    last_t = None
    counts = Counter(i(r.get("entry_t")) for r in rows)
    for idx, r in enumerate(rows):
        t = i(r.get("entry_t"))
        for p in rows[:idx]:
            pt = i(p.get("entry_t"))
            if pt > t:
                strict_future_violations += 1
            elif pt == t:
                same_timestamp_prior_pairs += 1
        if last_t is not None and t < last_t:
            strict_future_violations += 1
        last_t = t
    duplicate_groups = {str(k): v for k, v in counts.items() if v > 1}
    mathematical_same_time_pairs = sum(n * (n - 1) // 2 for n in counts.values() if n > 1)
    return {
        "strict_future_timestamp_leakage": strict_future_violations,
        "same_timestamp_prior_pairs": same_timestamp_prior_pairs,
        "same_timestamp_pair_count_expected": mathematical_same_time_pairs,
        "same_timestamp_pair_count_matches": same_timestamp_prior_pairs == mathematical_same_time_pairs,
        "duplicate_timestamp_group_count": len(duplicate_groups),
        "rows_in_duplicate_timestamp_groups": sum(duplicate_groups.values()),
        "interpretation": "Same-timestamp rows are not future leakage. They are tracked separately and were excluded from each other's causal percentile history in v3.7.",
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default="backtest_results/structure_v3_7/candidate_trades_v37.csv")
    ap.add_argument("--plan", default="research_specs/v38_validation_plan.json")
    ap.add_argument("--output-dir", default="backtest_results/structure_v3_8")
    args = ap.parse_args()

    rows = load_rows(Path(args.input))
    plan = json.loads(Path(args.plan).read_text(encoding="utf-8"))
    if not rows:
        raise SystemExit("No v3.7 scored rows found")

    high_labels = set(plan["score_groups"]["high"])
    low_labels = set(plan["score_groups"]["low"])
    audit = audit_order(rows)

    overall = window_summary(rows, high_labels, low_labels)

    quarters: Dict[str, dict] = {}
    qmin = int(plan["historical_windows"]["calendar_quarter"]["minimum_signals"])
    byq = defaultdict(list)
    for r in rows:
        byq[quarter_key(i(r.get("entry_t")))].append(r)
    for q, xs in sorted(byq.items()):
        quarters[q] = {"eligible": len(xs) >= qmin, **window_summary(xs, high_labels, low_labels)}

    years: Dict[str, dict] = {}
    for y in sorted({str(r.get("year")) for r in rows}):
        xs = [r for r in rows if str(r.get("year")) == y]
        years[y] = window_summary(xs, high_labels, low_labels)
        years[y]["tier_raw"] = {}
        for tier in ("WARMUP", "HOSTILE", "NEUTRAL", "FAVORABLE", "STRONG"):
            years[y]["tier_raw"][tier] = raw_metrics([r for r in xs if r.get("v37_regime_tier") == tier])

    segments = {}
    for s in sorted({str(r.get("segment")) for r in rows}):
        xs = [r for r in rows if str(r.get("segment")) == s]
        segments[s] = window_summary(xs, high_labels, low_labels)

    step_days = int(plan["historical_windows"]["rolling_180d"]["step_days"])
    min_signals = int(plan["historical_windows"]["rolling_180d"]["minimum_signals"])
    start = dt_from_ms(i(rows[0].get("entry_t"))).replace(hour=0, minute=0, second=0, microsecond=0)
    end_all = dt_from_ms(i(rows[-1].get("entry_t"))) + timedelta(seconds=1)
    rolling = []
    cursor = start
    while cursor < end_all:
        end = cursor + timedelta(days=180)
        lo = int(cursor.timestamp() * 1000)
        hi = int(end.timestamp() * 1000)
        xs = [r for r in rows if lo <= i(r.get("entry_t")) < hi]
        if len(xs) >= min_signals:
            s = window_summary(xs, high_labels, low_labels)
            s.update({"start_utc": cursor.isoformat(), "end_utc": end.isoformat(), "n": len(xs)})
            rolling.append(s)
        cursor += timedelta(days=step_days)

    checks_cfg = plan["retrospective_sanity_checks"]
    base = overall["baseline"]
    alloc = overall["allocated"]
    eligible_roll = rolling
    positive_alloc_frac = (
        sum((w["allocated"].get("sum_r") or 0) > 0 for w in eligible_roll) / len(eligible_roll)
        if eligible_roll else None
    )
    diff_windows = [w for w in eligible_roll if w["score_groups"].get("high_minus_low_avg_r") is not None]
    positive_diff_frac = (
        sum(w["score_groups"]["high_minus_low_avg_r"] > 0 for w in diff_windows) / len(diff_windows)
        if diff_windows else None
    )
    favorable_positive_years = 0
    for y in map(str, checks_cfg["core_years"]):
        m = years.get(y, {}).get("tier_raw", {}).get("FAVORABLE", {})
        if m.get("n", 0) and (m.get("avg_r") or 0) > 0:
            favorable_positive_years += 1

    dd_ratio = (alloc.get("max_dd_r") or 0) / (base.get("max_dd_r") or 1)
    checks = {
        "overall_allocated_pf": {
            "value": alloc.get("pf"),
            "threshold": checks_cfg["overall_allocated_pf_min"],
            "pass": (alloc.get("pf") or 0) >= checks_cfg["overall_allocated_pf_min"],
        },
        "overall_dd_ratio_vs_baseline": {
            "value": dd_ratio,
            "threshold_max": checks_cfg["overall_dd_ratio_vs_baseline_max"],
            "pass": dd_ratio <= checks_cfg["overall_dd_ratio_vs_baseline_max"],
        },
        "rolling_180d_positive_allocated_sum_fraction": {
            "value": positive_alloc_frac,
            "threshold": checks_cfg["rolling_180d_positive_allocated_sum_fraction_min"],
            "eligible_windows": len(eligible_roll),
            "pass": positive_alloc_frac is not None and positive_alloc_frac >= checks_cfg["rolling_180d_positive_allocated_sum_fraction_min"],
        },
        "rolling_180d_high_minus_low_positive_fraction": {
            "value": positive_diff_frac,
            "threshold": checks_cfg["rolling_180d_high_score_minus_low_score_positive_fraction_min"],
            "eligible_windows": len(diff_windows),
            "pass": positive_diff_frac is not None and positive_diff_frac >= checks_cfg["rolling_180d_high_score_minus_low_score_positive_fraction_min"],
        },
        "core_years_favorable_positive": {
            "value": favorable_positive_years,
            "threshold": checks_cfg["core_years_favorable_raw_positive_count_min"],
            "pass": favorable_positive_years >= checks_cfg["core_years_favorable_raw_positive_count_min"],
        },
        "strict_future_timestamp_leakage": {
            "value": audit["strict_future_timestamp_leakage"],
            "threshold": plan["audit"]["strict_future_timestamp_leakage_must_equal"],
            "pass": audit["strict_future_timestamp_leakage"] == plan["audit"]["strict_future_timestamp_leakage_must_equal"],
        },
    }
    diagnostic_pass = all(x["pass"] for x in checks.values())

    strong = raw_metrics([r for r in rows if r.get("v37_regime_tier") == "STRONG"])
    summary = {
        "meta": {
            "input": args.input,
            "plan": args.plan,
            "signals": len(rows),
            "historical_status": plan["historical_status"],
            "untouched_status": plan["untouched_status"],
            "warning": "This history was already inspected during v3.6 discovery. Even a perfect v3.8 historical diagnostic cannot approve live trading.",
        },
        "audit": audit,
        "overall": overall,
        "strong_anomaly_monitor": strong,
        "by_year": years,
        "by_segment": segments,
        "calendar_quarters": quarters,
        "rolling_180d": rolling,
        "retrospective_sanity_checks": checks,
        "retrospective_diagnostic_pass": diagnostic_pass,
        "forward_paper_gate": plan["forward_paper_gate"],
        "forward_paper_status": {
            "freeze_date_utc": plan["forward_paper_freeze_date_utc"],
            "closed_trades": 0,
            "calendar_days": 0,
            "promotion_evaluable": False,
            "note": "Populate only with genuinely new post-freeze paper trades. Historical rows must never be backfilled into this gate."
        },
        "known_limitations": plan["known_limitations"],
    }

    out = Path(args.output_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "summary_v38.json").write_text(json.dumps(summary, indent=2, sort_keys=True), encoding="utf-8")

    lines = [
        "# v3.8 Locked Temporal Stability + Forward Paper Gate",
        "",
        "The v3.7 score and risk tiers are frozen. No tuning occurs here.",
        "Historical v3.8 results are **not untouched validation** because v3.6 already inspected this period.",
        "",
        "## Overall",
        "",
        f"Baseline: `{json.dumps(base, sort_keys=True)}`",
        "",
        f"Allocated: `{json.dumps(alloc, sort_keys=True)}`",
        "",
        "## Corrected causal audit",
        "",
        f"`{json.dumps(audit, sort_keys=True)}`",
        "",
        "## Retrospective sanity checks",
        "",
        f"`{json.dumps(checks, sort_keys=True)}`",
        "",
        f"Diagnostic pass: **{diagnostic_pass}**. Passing only means 'continue forward paper'; it is not live approval.",
        "",
        "## STRONG anomaly monitor",
        "",
        f"`{json.dumps(strong, sort_keys=True)}`",
        "",
        "## Forward paper gate (frozen before new observations)",
        "",
        f"`{json.dumps(plan['forward_paper_gate'], sort_keys=True)}`",
        "",
        "## Limitations",
        "",
    ]
    lines.extend(f"- {x}" for x in plan["known_limitations"])
    (out / "REPORT_v38.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2, sort_keys=True), flush=True)


if __name__ == "__main__":
    main()
