#!/usr/bin/env python3
"""Future-only replication evaluator for the frozen PUMP20 factor.

Research only. No order placement.

This evaluator intentionally refuses all trades whose entry timestamp predates the
freeze timestamp in research_specs/pump20_forward_validation_v1.json.  It compares
future frozen Structure base candidates with event_return >= 20% against those below
20%; the threshold is never tuned here.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import random
import statistics
from datetime import datetime, timezone
from pathlib import Path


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


def parse_dt(x: str) -> datetime:
    return datetime.fromisoformat(str(x).replace("Z", "+00:00")).astimezone(timezone.utc)


def iso_ms(ms: int | None):
    if not ms:
        return None
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).isoformat()


def max_dd(vals):
    eq = peak = dd = 0.0
    for x in vals:
        eq += x
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
    return dd


def metrics(rows, key="net_r"):
    vals = [f(r.get(key)) for r in sorted(rows, key=lambda z: i(z.get("entry_t")))]
    vals = [x for x in vals if x is not None]
    if not vals:
        return {"n": 0, "pf": None, "avg_r": None, "sum_r": 0.0, "max_dd_r": 0.0, "win_rate": None}
    gp = sum(x for x in vals if x > 0)
    gl = -sum(x for x in vals if x <= 0)
    return {
        "n": len(vals),
        "pf": gp / gl if gl > 0 else None,
        "avg_r": statistics.mean(vals),
        "median_r": statistics.median(vals),
        "sum_r": sum(vals),
        "max_dd_r": max_dd(vals),
        "win_rate": sum(x > 0 for x in vals) / len(vals),
    }


def stressed_rows(rows, cost_rate):
    out = []
    for r in rows:
        entry = f(r.get("entry"))
        stop = f(r.get("initial_stop"))
        gross = f(r.get("gross_r"))
        if entry is None or stop is None or gross is None:
            continue
        risk = abs(stop - entry)
        if risk <= 0:
            continue
        y = dict(r)
        y["stress_net_r"] = gross - cost_rate * entry / risk
        out.append(y)
    return out


def bootstrap_delta(high, low, iterations=5000, seed=20001):
    a = [f(r.get("net_r")) for r in high]
    b = [f(r.get("net_r")) for r in low]
    a = [x for x in a if x is not None]
    b = [x for x in b if x is not None]
    if not a or not b:
        return {"iterations": iterations, "high_n": len(a), "low_n": len(b), "probability_delta_gt_zero": None}
    rng = random.Random(seed)
    ds = []
    gt = 0
    for _ in range(iterations):
        ma = sum(a[rng.randrange(len(a))] for _ in range(len(a))) / len(a)
        mb = sum(b[rng.randrange(len(b))] for _ in range(len(b))) / len(b)
        d = ma - mb
        ds.append(d)
        if d > 0:
            gt += 1
    ds.sort()
    def q(p):
        return ds[min(len(ds) - 1, max(0, int(round((len(ds) - 1) * p))))]
    return {
        "iterations": iterations,
        "high_n": len(a),
        "low_n": len(b),
        "observed_delta_avg_r": statistics.mean(a) - statistics.mean(b),
        "probability_delta_gt_zero": gt / iterations,
        "delta_p5": q(0.05),
        "delta_p50": q(0.50),
        "delta_p95": q(0.95),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--trades", default="backtest_results/pump20_forward_validation_v1/raw/candidate_trades.csv")
    ap.add_argument("--raw-summary", default="backtest_results/pump20_forward_validation_v1/raw/summary_v32.json")
    ap.add_argument("--spec", default="research_specs/pump20_forward_validation_v1.json")
    ap.add_argument("--output", default="backtest_results/pump20_forward_validation_v1/gate_status.json")
    args = ap.parse_args()

    spec = json.loads(Path(args.spec).read_text(encoding="utf-8"))
    freeze = parse_dt(spec["freeze_date_utc"])
    freeze_ms = int(freeze.timestamp() * 1000)
    threshold = float(spec["future_collection"]["candidate_threshold"])
    gate = spec["gate"]

    with Path(args.trades).open(newline="", encoding="utf-8") as fh:
        all_rows = list(csv.DictReader(fh))
    all_rows.sort(key=lambda r: i(r.get("entry_t")))
    future = [r for r in all_rows if i(r.get("entry_t")) >= freeze_ms]
    rejected_prefreeze = len(all_rows) - len(future)

    high = [r for r in future if f(r.get("event_return"), -999) >= threshold]
    low = [r for r in future if f(r.get("event_return"), -999) < threshold]

    control_m = metrics(future)
    high_m = metrics(high)
    low_m = metrics(low)
    delta = None
    if high_m.get("avg_r") is not None and low_m.get("avg_r") is not None:
        delta = high_m["avg_r"] - low_m["avg_r"]

    stress_rate = float(gate["cost_stress_rate"])
    high_stress = metrics(stressed_rows(high, stress_rate), key="stress_net_r")
    boot = bootstrap_delta(high, low)

    raw = json.loads(Path(args.raw_summary).read_text(encoding="utf-8"))
    raw_errors = raw.get("meta", {}).get("errors", []) or []
    now = datetime.now(timezone.utc)
    calendar_days = max(0, int((now - freeze).total_seconds() // 86400))

    checks = {
        "minimum_calendar_days": {
            "value": calendar_days,
            "threshold": gate["minimum_calendar_days"],
            "pass": calendar_days >= gate["minimum_calendar_days"],
        },
        "minimum_total_future_trades": {
            "value": len(future),
            "threshold": gate["minimum_total_future_trades"],
            "pass": len(future) >= gate["minimum_total_future_trades"],
        },
        "minimum_pump20_trades": {
            "value": len(high),
            "threshold": gate["minimum_pump20_trades"],
            "pass": len(high) >= gate["minimum_pump20_trades"],
        },
        "minimum_below20_trades": {
            "value": len(low),
            "threshold": gate["minimum_below20_trades"],
            "pass": len(low) >= gate["minimum_below20_trades"],
        },
        "pump20_pf": {
            "value": high_m.get("pf"),
            "threshold": gate["pump20_pf_min"],
            "pass": (high_m.get("pf") or 0.0) >= gate["pump20_pf_min"],
        },
        "pump20_avg_r": {
            "value": high_m.get("avg_r"),
            "threshold": gate["pump20_avg_r_min"],
            "pass": high_m.get("avg_r") is not None and high_m["avg_r"] >= gate["pump20_avg_r_min"],
        },
        "pump20_minus_below20_avg_r": {
            "value": delta,
            "threshold": gate["pump20_minus_below20_avg_r_min"],
            "pass": delta is not None and delta >= gate["pump20_minus_below20_avg_r_min"],
        },
        "bootstrap_probability_delta_gt_zero": {
            "value": boot.get("probability_delta_gt_zero"),
            "threshold": gate["bootstrap_probability_delta_avg_r_gt_zero_min"],
            "pass": boot.get("probability_delta_gt_zero") is not None and boot["probability_delta_gt_zero"] >= gate["bootstrap_probability_delta_avg_r_gt_zero_min"],
        },
        "pump20_cost_stress_pf": {
            "cost_rate": stress_rate,
            "value": high_stress.get("pf"),
            "threshold": gate["pump20_cost_stress_pf_min"],
            "pass": (high_stress.get("pf") or 0.0) >= gate["pump20_cost_stress_pf_min"],
        },
        "raw_collection_errors": {
            "value": len(raw_errors),
            "threshold_max": gate["raw_collection_errors_max"],
            "pass": len(raw_errors) <= gate["raw_collection_errors_max"],
        },
    }

    sample_evaluable = (
        calendar_days >= gate["minimum_calendar_days"]
        and len(future) >= gate["minimum_total_future_trades"]
        and len(high) >= gate["minimum_pump20_trades"]
        and len(low) >= gate["minimum_below20_trades"]
    )
    validation_pass = sample_evaluable and all(v["pass"] for v in checks.values())

    result = {
        "version": spec["version"],
        "research_only": True,
        "order_placement": False,
        "freeze_date_utc": spec["freeze_date_utc"],
        "as_of_utc": now.isoformat(),
        "calendar_days_since_freeze": calendar_days,
        "all_reconstructed_rows": len(all_rows),
        "prefreeze_rows_rejected": rejected_prefreeze,
        "future_rows": len(future),
        "latest_future_entry_utc": iso_ms(max((i(r.get("entry_t")) for r in future), default=0)),
        "threshold_frozen_event_return": threshold,
        "control_all_future": control_m,
        "pump20": high_m,
        "below20": low_m,
        "pump20_minus_below20_avg_r": delta,
        "bootstrap": boot,
        "pump20_cost_stress": {"cost_rate": stress_rate, "metrics": high_stress},
        "raw_collection_errors": raw_errors,
        "checks": checks,
        "sample_evaluable": sample_evaluable,
        "validation_pass": validation_pass,
        "interpretation": spec["interpretation"]["pass"] if validation_pass else (
            "Not yet evaluable; continue future-only collection without changing the threshold."
            if not sample_evaluable else spec["interpretation"]["fail"]
        ),
    }

    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=2, sort_keys=True), encoding="utf-8")
    print(json.dumps(result, indent=2, sort_keys=True), flush=True)


if __name__ == "__main__":
    main()
