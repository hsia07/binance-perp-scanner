#!/usr/bin/env python3
"""Strategy 1 short-horizon exit research lab v1.

Research only. No order placement.

Purpose
-------
Keep the currently selected Candidate-A entry completely frozen and test whether
its economics are better described as a short-horizon failed-reclaim trade than
as a trade that must reach the original structural target.

Frozen entry
------------
- SHORT only
- causal REARM_6H construction from causal_confluence_lab_v1
- FAILED_RECLAIM entry mode
- event pump >= 20%
- Fib confluence required
- all original causal entry/risk filters unchanged, including structural target
  RR >= 1.5 and 1%-3% initial stop distance

This means this lab does NOT answer whether loosening entry rules creates more
trades. It isolates exit management first, exactly as intended.

Exploratory window
------------------
2023-09-13 00:00 UTC through 2026-09-12 00:00 UTC (end-exclusive). This overlaps
with the period used to discover the entry candidate, so every result here is
exploratory and requires a separately frozen replication before promotion.

Pre-specified exit policies
---------------------------
- original structural target, 24h maximum horizon
- fixed 0.50R / 0.75R / 1.00R / 1.25R / 1.50R / 2.00R targets, 24h horizon
- 1.00R target with 6h time stop
- 1.25R target with 8h time stop
- 1.50R target with break-even protection after +0.75R
- 1.50R target with break-even protection after +1.00R

Same-bar ambiguity is always adverse-first. Round-trip friction is charged in R.
"""
from __future__ import annotations

import json
import math
import statistics
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

from scripts.backtest_structure_confluence_v2 import fetch_15m
from scripts.backtest_structure_confluence_v3_2 import current_universe_meta
from scripts.causal_confluence_lab_v1 import build_mode_setups

OUTDIR = Path("backtest_results/strategy1_short_exit_lab_v1")
START = datetime(2023, 9, 13, tzinfo=timezone.utc)
END = datetime(2026, 9, 12, tzinfo=timezone.utc)
WARMUP = timedelta(days=14)
START_MS = int(START.timestamp() * 1000)
END_MS = int(END.timestamp() * 1000)
FETCH_START_MS = int((START - WARMUP).timestamp() * 1000)

TOP_N = 80
MIN_CURRENT_QV = 10_000_000.0
MIN_EVENT_QV = 5_000_000.0
ENTRY_MODE = "FAILED_RECLAIM"
PUMP_MIN = 0.20
COST_RATE = 0.001

POLICIES = {
    "STRUCTURAL_24H": {"kind": "structural", "max_bars": 96},
    "TP_0_50R": {"kind": "fixed", "rr": 0.50, "max_bars": 96},
    "TP_0_75R": {"kind": "fixed", "rr": 0.75, "max_bars": 96},
    "TP_1_00R": {"kind": "fixed", "rr": 1.00, "max_bars": 96},
    "TP_1_25R": {"kind": "fixed", "rr": 1.25, "max_bars": 96},
    "TP_1_50R": {"kind": "fixed", "rr": 1.50, "max_bars": 96},
    "TP_2_00R": {"kind": "fixed", "rr": 2.00, "max_bars": 96},
    "TP_1_00R_TIME6H": {"kind": "fixed", "rr": 1.00, "max_bars": 24},
    "TP_1_25R_TIME8H": {"kind": "fixed", "rr": 1.25, "max_bars": 32},
    "TP_1_50R_BE075": {"kind": "fixed_be", "rr": 1.50, "be_trigger": 0.75, "max_bars": 96},
    "TP_1_50R_BE100": {"kind": "fixed_be", "rr": 1.50, "be_trigger": 1.00, "max_bars": 96},
}


def bar_index(bars):
    return {b.t: i for i, b in enumerate(bars)}


def cost_r(setup):
    risk = setup.stop - setup.entry
    return COST_RATE * setup.entry / risk if risk > 0 else 0.0


def simulate_policy(setup, bars, index, name, cfg):
    ei = index.get(setup.entry_t)
    if ei is None:
        return None
    entry = setup.entry
    initial_stop = setup.stop
    risk = initial_stop - entry
    if risk <= 0:
        return None
    max_bars = int(cfg["max_bars"])
    end = min(len(bars) - 1, ei + max_bars - 1)
    active_stop = initial_stop
    be_armed = False
    outcome = "TIME"
    gross = None

    if cfg["kind"] == "structural":
        target = setup.structural_target
        gross_target_r = setup.target_rr
    else:
        rr = float(cfg["rr"])
        target = entry - rr * risk
        gross_target_r = rr

    for j in range(ei, end + 1):
        b = bars[j]
        # Conservative path assumption: adverse stop before any favorable event.
        if b.h >= active_stop:
            gross = (entry - active_stop) / risk
            outcome = "SL" if not be_armed else "BE_STOP"
            break

        if b.l <= target:
            gross = gross_target_r
            outcome = "TP"
            break

        if cfg["kind"] == "fixed_be" and not be_armed:
            trigger = entry - float(cfg["be_trigger"]) * risk
            if b.l <= trigger:
                # Arm BE for subsequent bars only; avoids assuming intrabar order
                # between trigger and a later rebound on the same candle.
                active_stop = entry
                be_armed = True

    if gross is None:
        close = bars[end].c
        gross = (entry - close) / risk
        outcome = "TIME"

    return {
        "symbol": setup.symbol,
        "entry_t": setup.entry_t,
        "year": datetime.fromtimestamp(setup.entry_t / 1000, tz=timezone.utc).year,
        "policy": name,
        "entry": entry,
        "initial_stop": initial_stop,
        "risk_pct": setup.risk_pct,
        "structural_rr": setup.target_rr,
        "event_return": setup.event_return,
        "gross_r": gross,
        "net_r": gross - cost_r(setup),
        "outcome": outcome,
    }


def excursion(setup, bars, index):
    ei = index.get(setup.entry_t)
    if ei is None:
        return None
    entry = setup.entry
    risk = setup.stop - entry
    if risk <= 0:
        return None
    end = min(len(bars) - 1, ei + 95)
    mfe = 0.0
    mae = 0.0
    stopped = False
    bars_alive = 0
    for j in range(ei, end + 1):
        b = bars[j]
        bars_alive += 1
        # adverse-first: if the stop is touched, terminate before counting any
        # favorable excursion from the same candle.
        if b.h >= setup.stop:
            mae = max(mae, 1.0)
            stopped = True
            break
        mfe = max(mfe, max(0.0, (entry - b.l) / risk))
        mae = max(mae, max(0.0, (b.h - entry) / risk))
    return {"mfe_r": mfe, "mae_r": mae, "stopped": stopped, "bars_alive": bars_alive}


def metrics(rows):
    if not rows:
        return {"trades": 0, "win_rate": None, "avg_r": None, "median_r": None,
                "pf": None, "sum_r": 0.0, "max_dd_r": 0.0, "max_losing_streak": 0}
    xs = sorted(rows, key=lambda r: r["entry_t"])
    rs = [float(r["net_r"]) for r in xs]
    wins = [x for x in rs if x > 0]
    losses = [x for x in rs if x <= 0]
    gp = sum(wins)
    gl = -sum(losses)
    eq = peak = dd = 0.0
    streak = best = 0
    for x in rs:
        eq += x
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
        if x <= 0:
            streak += 1
            best = max(best, streak)
        else:
            streak = 0
    return {
        "trades": len(rs),
        "win_rate": len(wins) / len(rs),
        "avg_r": statistics.mean(rs),
        "median_r": statistics.median(rs),
        "pf": gp / gl if gl > 0 else None,
        "sum_r": sum(rs),
        "max_dd_r": dd,
        "max_losing_streak": best,
    }


def by_year(rows):
    out = {}
    for y in sorted({r["year"] for r in rows}):
        out[str(y)] = metrics([r for r in rows if r["year"] == y])
    return out


def score_policy(block):
    m = block["full"]
    yrs = [v for v in block["by_year"].values() if v.get("trades", 0) >= 8 and v.get("avg_r") is not None]
    pos_years = sum(1 for v in yrs if v["avg_r"] > 0)
    worst_year = min((v["avg_r"] for v in yrs), default=-999.0)
    avg = m.get("avg_r") if m.get("avg_r") is not None else -999.0
    pf = m.get("pf") if m.get("pf") is not None else 0.0
    dd = m.get("max_dd_r") or 0.0
    # Stability-first exploratory ordering; not a validation claim.
    return (pos_years, min(avg, worst_year), pf, -dd)


def main():
    sess = requests.Session()
    sess.headers.update({"User-Agent": "strategy1-short-exit-lab-v1"})
    universe = current_universe_meta(sess, TOP_N, MIN_CURRENT_QV)
    all_results = {name: [] for name in POLICIES}
    excursions = []
    coverage = []
    errors = []

    for n, meta in enumerate(universe, 1):
        sym = meta["symbol"]
        onboard = int(meta.get("onboard_date") or FETCH_START_MS)
        sym_start = max(FETCH_START_MS, onboard)
        if sym_start >= END_MS:
            coverage.append({"symbol": sym, "eligible": False, "reason": "onboard_after_window"})
            continue
        try:
            bars = fetch_15m(sess, sym, sym_start, END_MS - 1)
            idx = bar_index(bars)
            pairs = build_mode_setups(sym, bars, ENTRY_MODE, .15, MIN_EVENT_QV)
            frozen = [
                (setup, ctx) for setup, ctx in pairs
                if START_MS <= setup.entry_t < END_MS
                and setup.event_return >= PUMP_MIN
                and bool(setup.fib)
            ]
            coverage.append({
                "symbol": sym,
                "eligible": True,
                "bars": len(bars),
                "raw_failed_reclaim": len(pairs),
                "frozen_entries": len(frozen),
            })
            for setup, ctx in frozen:
                ex = excursion(setup, bars, idx)
                if ex is not None:
                    excursions.append({
                        "symbol": sym,
                        "entry_t": setup.entry_t,
                        "year": datetime.fromtimestamp(setup.entry_t / 1000, tz=timezone.utc).year,
                        "structural_rr": setup.target_rr,
                        **ex,
                    })
                for name, cfg in POLICIES.items():
                    r = simulate_policy(setup, bars, idx, name, cfg)
                    if r is not None:
                        all_results[name].append(r)
            print(f"[{n}/{len(universe)}] {sym}: bars={len(bars)} raw={len(pairs)} frozen={len(frozen)}", flush=True)
        except Exception as exc:
            errors.append({"symbol": sym, "error": repr(exc)})
            print(f"ERROR {sym}: {exc!r}", flush=True)

    policy_report = {}
    for name, rows in all_results.items():
        block = {"full": metrics(rows), "by_year": by_year(rows)}
        yrs = [v for v in block["by_year"].values() if v.get("trades", 0) >= 8 and v.get("avg_r") is not None]
        block["positive_years"] = sum(1 for v in yrs if v["avg_r"] > 0)
        block["year_count_with_n8"] = len(yrs)
        block["worst_year_avg_r"] = min((v["avg_r"] for v in yrs), default=None)
        policy_report[name] = block

    ranked = sorted(policy_report.items(), key=lambda kv: score_policy(kv[1]), reverse=True)

    # Excursion audit, including the key question: how often did trades move in
    # our favor by a modest amount before eventually touching the original stop?
    thresholds = (0.25, 0.50, 0.75, 1.00, 1.25, 1.50, 2.00)
    stopped = [x for x in excursions if x["stopped"]]
    excursion_report = {
        "n": len(excursions),
        "stopped_n": len(stopped),
        "median_mfe_r": statistics.median([x["mfe_r"] for x in excursions]) if excursions else None,
        "median_mae_r": statistics.median([x["mae_r"] for x in excursions]) if excursions else None,
        "mfe_hit_rate_all": {str(t): (sum(x["mfe_r"] >= t for x in excursions) / len(excursions) if excursions else None) for t in thresholds},
        "mfe_before_stop_rate_among_stopped": {str(t): (sum(x["mfe_r"] >= t for x in stopped) / len(stopped) if stopped else None) for t in thresholds},
    }

    report = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "research_only": True,
        "order_placement": False,
        "exploratory_exit_selection": True,
        "entry_frozen": {
            "entry_mode": ENTRY_MODE,
            "pump_min": PUMP_MIN,
            "must_fib": True,
            "other_rules": "unchanged from causal_confluence_lab_v1 build_mode_setups, including structural RR>=1.5 and 1%-3% stop distance",
        },
        "window": {"start_utc": START.isoformat(), "end_exclusive_utc": END.isoformat()},
        "universe_caveat": "Current top-80 universe; survivorship/current-universe bias remains.",
        "cost_rate": COST_RATE,
        "policies": POLICIES,
        "coverage": coverage,
        "errors": errors,
        "exit_results": policy_report,
        "stability_ranked": [
            {"policy": name, **block} for name, block in ranked
        ],
        "excursion_audit": excursion_report,
        "notes": [
            "This lab deliberately does not loosen entry conditions.",
            "Results overlap the entry-discovery era and are exploratory multiple-policy research.",
            "A winning exit policy must be frozen and replicated separately before Strategy 1 status can improve.",
            "Same-bar ambiguity is adverse-first and BE protection becomes active only on subsequent bars after its trigger.",
        ],
    }

    OUTDIR.mkdir(parents=True, exist_ok=True)
    (OUTDIR / "summary.json").write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    (OUTDIR / "excursions.json").write_text(json.dumps(excursions, indent=2, sort_keys=True), encoding="utf-8")
    print(json.dumps({
        "errors": errors,
        "entries": len(excursions),
        "excursion_audit": excursion_report,
        "ranked": [
            {"policy": name, "full": block["full"], "positive_years": block["positive_years"], "worst_year_avg_r": block["worst_year_avg_r"]}
            for name, block in ranked
        ],
    }, indent=2, sort_keys=True), flush=True)
    return 0 if not errors else 2


if __name__ == "__main__":
    raise SystemExit(main())
