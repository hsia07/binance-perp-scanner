#!/usr/bin/env python3
"""Evaluate the frozen v3.8 forward-paper promotion gate.

Only genuinely post-freeze paper rows are eligible. This script never backfills
historical v3.x trades into the forward gate. Metrics use net_r, which must already
include fees, slippage, and funding before a trade can count as CLOSED.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import statistics
from datetime import datetime, timezone
from pathlib import Path
from typing import List


def f(x, default=None):
    try:
        if x is None or x == "":
            return default
        v = float(x)
        return v if math.isfinite(v) else default
    except (TypeError, ValueError):
        return default


def b(x) -> bool:
    return str(x).strip().lower() in {"1", "true", "yes", "y"}


def parse_dt(x: str) -> datetime:
    return datetime.fromisoformat(str(x).replace("Z", "+00:00")).astimezone(timezone.utc)


def raw_metrics(rows: List[dict]) -> dict:
    vals = [f(r.get("net_r")) for r in rows]
    vals = [x for x in vals if x is not None]
    if not vals:
        return {"n": 0}
    gains = sum(x for x in vals if x > 0)
    losses = abs(sum(x for x in vals if x <= 0))
    eq = peak = dd = 0.0
    for x in vals:
        eq += x
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
    return {
        "n": len(vals),
        "avg_r": statistics.mean(vals),
        "sum_r": sum(vals),
        "pf": gains / losses if losses else None,
        "win_rate": sum(x > 0 for x in vals) / len(vals),
        "max_dd_r": dd,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--journal", default="forward_paper/v1/forward_trades.csv")
    ap.add_argument("--plan", default="research_specs/v38_validation_plan.json")
    ap.add_argument("--output", default="forward_paper/v1/gate_status.json")
    args = ap.parse_args()

    plan = json.loads(Path(args.plan).read_text(encoding="utf-8"))
    gate = plan["forward_paper_gate"]
    freeze = parse_dt(plan["forward_paper_freeze_date_utc"])

    with Path(args.journal).open(newline="", encoding="utf-8") as fh:
        all_rows = list(csv.DictReader(fh))

    eligible = []
    prefreeze = 0
    bad_time = 0
    for r in all_rows:
        try:
            st = parse_dt(r.get("signal_time_utc", ""))
        except Exception:
            bad_time += 1
            continue
        if st < freeze:
            prefreeze += 1
            continue
        eligible.append(r)

    closed = [r for r in eligible if str(r.get("status", "")).upper() == "CLOSED" and f(r.get("net_r")) is not None]
    metrics = raw_metrics(closed)
    exposure = sum(f(r.get("risk_weight_r"), 0.0) or 0.0 for r in closed)
    sum_r = sum(f(r.get("net_r"), 0.0) or 0.0 for r in closed)
    avg_allocated = sum_r / exposure if exposure else None

    signal_times = []
    for r in eligible:
        try:
            signal_times.append(parse_dt(r["signal_time_utc"]))
        except Exception:
            pass
    calendar_days = 0
    if signal_times:
        calendar_days = max(1, (max(signal_times) - min(signal_times)).days + 1)

    fill_cov = sum(b(r.get("fill_observed")) for r in eligible) / len(eligible) if eligible else 0.0
    data_cov = sum(b(r.get("market_data_complete")) for r in eligible) / len(eligible) if eligible else 0.0
    integrity_failures = sum(b(r.get("execution_integrity_failure")) for r in eligible)

    high = [r for r in closed if r.get("regime_tier") in ("FAVORABLE", "STRONG")]
    low = [r for r in closed if r.get("regime_tier") in ("NEUTRAL", "HOSTILE")]
    hm = raw_metrics(high)
    lm = raw_metrics(low)
    high_low_diff = None
    if hm.get("n", 0) and lm.get("n", 0):
        high_low_diff = hm["avg_r"] - lm["avg_r"]

    fav = raw_metrics([r for r in closed if r.get("regime_tier") == "FAVORABLE"])
    strong = raw_metrics([r for r in closed if r.get("regime_tier") == "STRONG"])

    checks = {
        "minimum_closed_trades": {"value": len(closed), "threshold": gate["minimum_closed_trades"], "pass": len(closed) >= gate["minimum_closed_trades"]},
        "minimum_calendar_days": {"value": calendar_days, "threshold": gate["minimum_calendar_days"], "pass": calendar_days >= gate["minimum_calendar_days"]},
        "net_pf": {"value": metrics.get("pf"), "threshold": gate["net_pf_min"], "pass": (metrics.get("pf") or 0) >= gate["net_pf_min"]},
        "avg_r_per_allocated_r": {"value": avg_allocated, "threshold": gate["avg_r_per_allocated_r_min"], "pass": avg_allocated is not None and avg_allocated >= gate["avg_r_per_allocated_r_min"]},
        "max_drawdown_r": {"value": metrics.get("max_dd_r"), "threshold_max": gate["max_drawdown_r_max"], "pass": metrics.get("max_dd_r") is not None and metrics["max_dd_r"] <= gate["max_drawdown_r_max"]},
        "fill_observation_coverage": {"value": fill_cov, "threshold": gate["fill_observation_coverage_min"], "pass": fill_cov >= gate["fill_observation_coverage_min"]},
        "market_data_completeness": {"value": data_cov, "threshold": gate["market_data_completeness_min"], "pass": data_cov >= gate["market_data_completeness_min"]},
        "critical_execution_integrity_failures": {"value": integrity_failures, "threshold_max": gate["critical_execution_integrity_failures_max"], "pass": integrity_failures <= gate["critical_execution_integrity_failures_max"]},
        "high_score_minus_low_score": {"value": high_low_diff, "pass": high_low_diff is not None and high_low_diff > 0},
    }

    fav_checkable = fav.get("n", 0) >= gate["favorable_min_closed_trades_for_check"]
    checks["favorable_raw_pf"] = {
        "checkable": fav_checkable,
        "n": fav.get("n", 0),
        "value": fav.get("pf"),
        "threshold": gate["favorable_raw_pf_min_when_checkable"],
        "pass": (not fav_checkable) or ((fav.get("pf") or 0) >= gate["favorable_raw_pf_min_when_checkable"]),
    }

    strong_checkable = strong.get("n", 0) >= gate["strong_min_closed_trades_for_check"]
    checks["strong_avg_r"] = {
        "checkable": strong_checkable,
        "n": strong.get("n", 0),
        "value": strong.get("avg_r"),
        "threshold": gate["strong_avg_r_min_when_checkable"],
        "pass": (not strong_checkable) or ((strong.get("avg_r") or -999) >= gate["strong_avg_r_min_when_checkable"]),
    }

    promotion_evaluable = len(closed) >= gate["minimum_closed_trades"] and calendar_days >= gate["minimum_calendar_days"]
    promotion_pass = promotion_evaluable and all(x["pass"] for x in checks.values())

    result = {
        "freeze_date_utc": plan["forward_paper_freeze_date_utc"],
        "total_journal_rows": len(all_rows),
        "eligible_post_freeze_rows": len(eligible),
        "prefreeze_rows_rejected": prefreeze,
        "bad_signal_time_rows": bad_time,
        "closed_trades": len(closed),
        "calendar_days": calendar_days,
        "metrics_net_of_fees_slippage_funding": metrics,
        "exposure_r": exposure,
        "avg_r_per_allocated_r": avg_allocated,
        "high_score": hm,
        "low_score": lm,
        "high_minus_low_avg_r": high_low_diff,
        "favorable": fav,
        "strong": strong,
        "checks": checks,
        "promotion_evaluable": promotion_evaluable,
        "promotion_pass": promotion_pass,
        "promotion_meaning": gate["promotion_meaning"],
        "note": "A pass permits only a tiny-capital guarded live pilot. It is not unrestricted autonomous-trading approval."
    }

    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=2, sort_keys=True), encoding="utf-8")
    print(json.dumps(result, indent=2, sort_keys=True), flush=True)


if __name__ == "__main__":
    main()
