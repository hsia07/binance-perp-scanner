#!/usr/bin/env python3
"""v3.5 frozen regime allocation diagnostic.

Purpose
-------
Evaluate whether a simple, PRE-SPECIFIED regime allocation can preserve most of the
v3.2 frozen Candidate A signals while concentrating risk in the market-behavior
conditions that looked healthier in v3.4.

IMPORTANT: this is NOT an untouched validation set. The thresholds below are frozen
before this run, but they were motivated by v3.4 on the same historical sample.
Therefore v3.5 is a robustness/allocation diagnostic only. Promotion still requires
truly forward paper data or a genuinely untouched historical sample.

Frozen inputs
-------------
- Use the exact v3.4 candidate_trades_behavior.csv rows. No new trade selection.
- No change to entry, SL, TP, fees, or trade outcome.

Frozen hard gate
----------------
  40 <= behavior_event_n < 100
  pump_reversal_rate >= 0.35
  btc_7d_range <= 0.20

Frozen soft allocation (minimum of three independent weights)
--------------------------------------------------------------
Activity weight:
  event_n <20      -> 0.10R
  20 <= n <40      -> 0.25R
  40 <= n <100     -> 1.00R
  n >=100          -> 0.50R
Reversal weight:
  reversal <0.35   -> 0.25R
  0.35-0.45        -> 0.75R
  >=0.45           -> 1.00R
Volatility weight:
  BTC 7d range >20% -> 0.25R
  otherwise         -> 1.00R
Final soft risk weight = min(activity, reversal, volatility).

The soft version intentionally keeps every frozen signal at non-zero risk so that
trade frequency is preserved; poor regimes are de-risked rather than deleted.
"""
from __future__ import annotations

import argparse
import csv
import json
import random
import statistics
from collections import Counter
from pathlib import Path
from typing import Dict, List, Optional


def f(x, default=None):
    try:
        if x is None or x == "":
            return default
        return float(x)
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


def hard_eligible(r: dict) -> bool:
    n = i(r.get("behavior_event_n"))
    rev = f(r.get("pump_reversal_rate"), -1.0)
    btc_range = f(r.get("btc_7d_range"), 999.0)
    return 40 <= n < 100 and rev >= 0.35 and btc_range <= 0.20


def activity_weight(n: int) -> float:
    if n < 20:
        return 0.10
    if n < 40:
        return 0.25
    if n < 100:
        return 1.00
    return 0.50


def reversal_weight(rev: float) -> float:
    if rev < 0.35:
        return 0.25
    if rev < 0.45:
        return 0.75
    return 1.00


def volatility_weight(btc_range: float) -> float:
    return 0.25 if btc_range > 0.20 else 1.00


def soft_weight(r: dict) -> float:
    n = i(r.get("behavior_event_n"))
    rev = f(r.get("pump_reversal_rate"), 0.0)
    btc_range = f(r.get("btc_7d_range"), 999.0)
    return min(activity_weight(n), reversal_weight(rev), volatility_weight(btc_range))


def max_dd(rs: List[float]) -> float:
    eq = peak = dd = 0.0
    for r in rs:
        eq += r
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
    return dd


def metrics(rows: List[dict], mode: str = "baseline") -> dict:
    if not rows:
        return {"signals": 0, "active_trades": 0, "exposure_r": 0.0}

    vals: List[float] = []
    weights: List[float] = []
    raw: List[float] = []
    for r in rows:
        rr = f(r.get("net_r"), 0.0)
        if mode == "baseline" or mode == "hard":
            w = 1.0
        elif mode == "soft":
            w = soft_weight(r)
        else:
            raise ValueError(mode)
        raw.append(rr)
        weights.append(w)
        vals.append(w * rr)

    exposure = sum(weights)
    gains = sum(v for v in vals if v > 0)
    losses = abs(sum(v for v in vals if v <= 0))
    weighted_wins = sum(w for w, rr in zip(weights, raw) if rr > 0)

    streak = max_streak = 0
    for v in vals:
        if v <= 0:
            streak += 1
            max_streak = max(max_streak, streak)
        else:
            streak = 0

    return {
        "signals": len(rows),
        "active_trades": sum(1 for w in weights if w > 0),
        "exposure_r": exposure,
        "full_risk_equivalent_trades": exposure,
        "sum_r": sum(vals),
        "avg_r_per_signal": statistics.mean(vals),
        "avg_r_per_allocated_r": (sum(vals) / exposure) if exposure else None,
        "weighted_win_rate": (weighted_wins / exposure) if exposure else None,
        "pf": (gains / losses) if losses else None,
        "max_dd_r": max_dd(vals),
        "max_losing_streak": max_streak,
    }


def raw_metrics(rows: List[dict]) -> dict:
    """Conventional unweighted trade metrics for hard-filter subsets."""
    if not rows:
        return {"trades": 0}
    rs = [f(r.get("net_r"), 0.0) for r in rows]
    wins = [x for x in rs if x > 0]
    losses = [x for x in rs if x <= 0]
    return {
        "trades": len(rs),
        "win_rate": len(wins) / len(rs),
        "avg_r": statistics.mean(rs),
        "median_r": statistics.median(rs),
        "sum_r": sum(rs),
        "pf": sum(wins) / abs(sum(losses)) if losses else None,
        "max_dd_r": max_dd(rs),
    }


def bootstrap_mean(rs: List[float], iterations=10000, seed=35026) -> dict:
    if not rs:
        return {"n": 0}
    rng = random.Random(seed)
    n = len(rs)
    out = []
    for _ in range(iterations):
        out.append(sum(rs[rng.randrange(n)] for _ in range(n)) / n)
    out.sort()
    def q(p):
        return out[min(len(out)-1, max(0, int(round((len(out)-1)*p))))]
    return {"n": n, "iterations": iterations, "mean": statistics.mean(rs), "p2_5": q(.025), "p50": q(.50), "p97_5": q(.975)}


def bootstrap_hard_diff(kept: List[dict], excluded: List[dict], iterations=10000, seed=35101) -> dict:
    if not kept or not excluded:
        return {"kept_n": len(kept), "excluded_n": len(excluded)}
    a = [f(r.get("net_r"), 0.0) for r in kept]
    b = [f(r.get("net_r"), 0.0) for r in excluded]
    rng = random.Random(seed)
    ds = []
    for _ in range(iterations):
        ma = sum(a[rng.randrange(len(a))] for _ in a) / len(a)
        mb = sum(b[rng.randrange(len(b))] for _ in b) / len(b)
        ds.append(ma - mb)
    ds.sort()
    def q(p):
        return ds[min(len(ds)-1, max(0, int(round((len(ds)-1)*p))))]
    return {
        "kept_n": len(a), "excluded_n": len(b), "iterations": iterations,
        "observed_diff_r": statistics.mean(a) - statistics.mean(b),
        "p2_5": q(.025), "p50": q(.50), "p97_5": q(.975),
    }


def bootstrap_soft_allocated_expectancy(rows: List[dict], iterations=10000, seed=35201) -> dict:
    if not rows:
        return {"n": 0}
    rng = random.Random(seed)
    n = len(rows)
    norm = []
    realized = []
    diffs = []
    for _ in range(iterations):
        sample = [rows[rng.randrange(n)] for _ in range(n)]
        ws = [soft_weight(r) for r in sample]
        rs = [f(r.get("net_r"), 0.0) for r in sample]
        wr = [w * rr for w, rr in zip(ws, rs)]
        exp = sum(ws)
        soft_norm = sum(wr) / exp if exp else 0.0
        base_mean = sum(rs) / n
        norm.append(soft_norm)
        realized.append(sum(wr) / n)
        diffs.append(soft_norm - base_mean)
    def qs(xs):
        xs = sorted(xs)
        def q(p):
            return xs[min(len(xs)-1, max(0, int(round((len(xs)-1)*p))))]
        return {"p2_5": q(.025), "p50": q(.50), "p97_5": q(.975)}
    return {
        "n": n,
        "iterations": iterations,
        "allocated_r_expectancy": qs(norm),
        "realized_r_per_signal": qs(realized),
        "allocated_expectancy_minus_baseline_mean": qs(diffs),
    }


def split_stats(rows: List[dict], mode: str, hard=False) -> dict:
    years = sorted({str(r.get("year")) for r in rows})
    segments = sorted({str(r.get("segment")) for r in rows})
    fn = raw_metrics if hard else (lambda xs: metrics(xs, mode))
    return {
        "by_year": {y: fn([r for r in rows if str(r.get("year")) == y]) for y in years},
        "by_segment": {s: fn([r for r in rows if str(r.get("segment")) == s]) for s in segments},
    }


def six_month_bucket(entry_t_ms: int) -> str:
    from datetime import datetime, timezone
    dt = datetime.fromtimestamp(entry_t_ms / 1000, tz=timezone.utc)
    return f"{dt.year}-H{1 if dt.month <= 6 else 2}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default="backtest_results/structure_v3_4/candidate_trades_behavior.csv")
    ap.add_argument("--output-dir", default="backtest_results/structure_v3_5")
    args = ap.parse_args()

    rows = load_rows(Path(args.input))
    if not rows:
        raise SystemExit("No frozen v3.4 rows found")

    hard_rows = [r for r in rows if hard_eligible(r)]
    excluded_rows = [r for r in rows if not hard_eligible(r)]

    base = metrics(rows, "baseline")
    hard = raw_metrics(hard_rows)
    soft = metrics(rows, "soft")

    weight_counts = Counter(f"{soft_weight(r):.2f}" for r in rows)
    h2 = {}
    for bucket in sorted({six_month_bucket(i(r.get("entry_t"))) for r in rows}):
        xs = [r for r in rows if six_month_bucket(i(r.get("entry_t"))) == bucket]
        h2[bucket] = {
            "baseline": metrics(xs, "baseline"),
            "hard": raw_metrics([r for r in xs if hard_eligible(r)]),
            "soft": metrics(xs, "soft"),
        }

    summary = {
        "meta": {
            "input": args.input,
            "signals": len(rows),
            "rules_frozen_before_run": True,
            "same_sample_warning": "v3.5 thresholds were motivated by v3.4 using this same historical sample. This is not an untouched validation and cannot by itself justify live promotion.",
            "survivorship_warning": "The underlying v3.2/v3.4 universe is selected from today's currently-trading/liquid perpetuals; delisted historical contracts remain missing.",
            "hard_gate": "40 <= behavior_event_n < 100 AND pump_reversal_rate >= 0.35 AND btc_7d_range <= 0.20",
            "soft_rule": {
                "activity": {"lt20": 0.10, "20_40": 0.25, "40_100": 1.00, "gte100": 0.50},
                "reversal": {"lt0.35": 0.25, "0.35_0.45": 0.75, "gte0.45": 1.00},
                "btc_7d_range": {"gt0.20": 0.25, "otherwise": 1.00},
                "combine": "minimum",
                "zero_weight_signals": 0,
            },
        },
        "baseline": base,
        "hard_filter": {
            "overall": hard,
            **split_stats(hard_rows, "hard", hard=True),
            "bootstrap_kept_minus_excluded": bootstrap_hard_diff(hard_rows, excluded_rows),
        },
        "soft_allocation": {
            "overall": soft,
            "weight_counts": dict(sorted(weight_counts.items())),
            **split_stats(rows, "soft", hard=False),
            "bootstrap": bootstrap_soft_allocated_expectancy(rows),
        },
        "baseline_splits": split_stats(rows, "baseline", hard=False),
        "six_month_windows": h2,
    }

    # Frozen diagnostic criteria. Passing means 'worthy of forward validation', not proven.
    hard_years = summary["hard_filter"]["by_year"]
    hard_core_years = [y for y in ("2024", "2025", "2026") if y in hard_years]
    hard_pass = (
        hard.get("trades", 0) >= 100
        and (hard.get("pf") or 0) >= 1.20
        and all((hard_years[y].get("avg_r") or -999) > 0 for y in hard_core_years)
    )

    soft_years = summary["soft_allocation"]["by_year"]
    soft_core_years = [y for y in ("2024", "2025", "2026") if y in soft_years]
    soft_pass = (
        soft.get("active_trades", 0) >= int(0.80 * len(rows))
        and soft.get("exposure_r", 0) >= 0.35 * len(rows)
        and (soft.get("pf") or 0) >= 1.20
        and soft.get("max_dd_r", 999999) <= 0.70 * base.get("max_dd_r", 0)
        and all((soft_years[y].get("sum_r") or -999) > 0 for y in soft_core_years)
    )
    summary["frozen_diagnostic_decision"] = {
        "hard_pass": hard_pass,
        "soft_pass": soft_pass,
        "interpretation": "PASS only means the frozen allocation is worth a separate untouched/forward validation. It is not live-trading approval.",
    }

    outdir = Path(args.output_dir)
    outdir.mkdir(parents=True, exist_ok=True)
    (outdir / "summary_v35.json").write_text(json.dumps(summary, indent=2, sort_keys=True), encoding="utf-8")

    # Write row-level weights for auditability.
    enriched = []
    for r in rows:
        x = dict(r)
        x["v35_hard_eligible"] = hard_eligible(r)
        x["v35_activity_weight"] = activity_weight(i(r.get("behavior_event_n")))
        x["v35_reversal_weight"] = reversal_weight(f(r.get("pump_reversal_rate"), 0.0))
        x["v35_volatility_weight"] = volatility_weight(f(r.get("btc_7d_range"), 999.0))
        x["v35_soft_weight"] = soft_weight(r)
        x["v35_weighted_net_r"] = soft_weight(r) * f(r.get("net_r"), 0.0)
        enriched.append(x)
    with (outdir / "candidate_trades_v35.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(enriched[0].keys()))
        w.writeheader(); w.writerows(enriched)

    report = []
    report.append("# v3.5 Frozen Regime Allocation Diagnostic\n")
    report.append("**Not an untouched validation.** Thresholds were motivated by v3.4 on the same historical sample.\n")
    report.append("## Overall\n")
    report.append(f"- Baseline: signals={base['signals']}, AvgR/signal={base['avg_r_per_signal']:.4f}, PF={base['pf']:.3f}, DD={base['max_dd_r']:.2f}R, Sum={base['sum_r']:.2f}R")
    report.append(f"- Hard filter: trades={hard.get('trades',0)}, AvgR={hard.get('avg_r',0):.4f}, PF={(hard.get('pf') or 0):.3f}, DD={hard.get('max_dd_r',0):.2f}R, Sum={hard.get('sum_r',0):.2f}R")
    report.append(f"- Soft: active={soft['active_trades']}/{len(rows)}, exposure={soft['exposure_r']:.1f} full-R equivalents, realized AvgR/signal={soft['avg_r_per_signal']:.4f}, AvgR/allocated-R={soft['avg_r_per_allocated_r']:.4f}, PF={soft['pf']:.3f}, DD={soft['max_dd_r']:.2f}R, Sum={soft['sum_r']:.2f}R")
    report.append("\n## Frozen diagnostic decision\n")
    report.append(f"- Hard gate pass: **{hard_pass}**")
    report.append(f"- Soft allocation pass: **{soft_pass}**")
    report.append("- A pass means only: freeze it for separate untouched/forward paper validation. It does not authorize live trading.\n")
    report.append("## Weight distribution\n")
    for k, v in sorted(weight_counts.items()):
        report.append(f"- {k}R: {v} signals")
    report.append("\n## Yearly comparison\n")
    for y in sorted({str(r.get('year')) for r in rows}):
        b = summary['baseline_splits']['by_year'][y]
        h = summary['hard_filter']['by_year'].get(y, {'trades':0})
        s = summary['soft_allocation']['by_year'][y]
        report.append(f"- {y}: baseline {b['avg_r_per_signal']:.4f}R/PF{(b.get('pf') or 0):.3f}; hard N{h.get('trades',0)} AvgR{h.get('avg_r',0):.4f}; soft Sum{s.get('sum_r',0):.2f}R PF{(s.get('pf') or 0):.3f} DD{s.get('max_dd_r',0):.2f}R")
    report.append("\n## Caveats\n")
    report.append("- Same-sample reuse: v3.5 cannot establish a new independent edge.")
    report.append("- Current-universe survivorship bias from v3.2 remains.")
    report.append("- Soft allocation preserves signal count, but economic frequency must be judged by full-R-equivalent exposure, not raw signal count alone.")
    (outdir / "REPORT_v35.md").write_text("\n".join(report) + "\n", encoding="utf-8")

    print(json.dumps(summary["frozen_diagnostic_decision"], indent=2))
    print(f"baseline signals={len(rows)} hard trades={len(hard_rows)} soft exposure={soft['exposure_r']:.2f}")


if __name__ == "__main__":
    main()
