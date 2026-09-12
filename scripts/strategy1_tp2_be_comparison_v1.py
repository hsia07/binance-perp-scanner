#!/usr/bin/env python3
"""Strategy 1 TP2 break-even comparison v1.

RESEARCH ONLY. NO ORDER PLACEMENT.

Purpose: compare the frozen Strategy-1 structural exit against later break-even
protection that activates only after a TP2-like milestone. The repository has no
single canonical TP2 label for this research family, so two pre-specified,
non-overlapping TP2 interpretations are evaluated instead of guessing one:

A) fixed 2.0R milestone;
B) two-thirds of the frozen structural target distance.

For each interpretation we test full-position BE and 25% partial + BE. Entry,
setup generation, costs, adverse-first same-bar handling, structural target and
research window are inherited unchanged from strategy1_profit_protection_lab_v3.
Stop changes become active from the NEXT 15m bar only.

This is exploratory on the already-viewed 2023-09-13..2026-09-12 research
window. Any apparent winner must be frozen and validated only on future data.
"""
from __future__ import annotations

import json
import statistics
from datetime import datetime, timezone
from pathlib import Path

import requests

import scripts.strategy1_profit_protection_lab_v3 as base

OUTDIR = Path("backtest_results/strategy1_tp2_be_comparison_v1")

POLICIES = {
    "CONTROL_STRUCTURAL": {"kind": "control", "partial": 0.0},
    "TP2_2R_BE_FULL": {"kind": "fixed_r", "value": 2.0, "partial": 0.0},
    "TP2_2R_PART25_BE": {"kind": "fixed_r", "value": 2.0, "partial": 0.25},
    "TP2_STRUCT_2_3_BE_FULL": {"kind": "structural_fraction", "value": 2.0/3.0, "partial": 0.0},
    "TP2_STRUCT_2_3_PART25_BE": {"kind": "structural_fraction", "value": 2.0/3.0, "partial": 0.25},
}


def trigger_r_for(setup, cfg):
    kind = cfg["kind"]
    if kind == "control":
        return None
    if kind == "fixed_r":
        return float(cfg["value"])
    if kind == "structural_fraction":
        return float(setup.target_rr) * float(cfg["value"])
    raise ValueError(kind)


def simulate(setup, bars, idx, policy, cfg):
    ei = idx.get(setup.entry_t)
    if ei is None:
        return None
    entry = float(setup.entry)
    initial_stop = float(setup.stop)
    target = float(setup.structural_target)
    target_r = float(setup.target_rr)
    risk = initial_stop - entry
    if risk <= 0 or target_r <= 0:
        return None

    end = min(len(bars) - 1, ei + base.MAX_BARS - 1)
    trigger_r = trigger_r_for(setup, cfg)
    trigger_px = None if trigger_r is None else entry - trigger_r * risk
    partial = float(cfg.get("partial", 0.0))

    active_stop = initial_stop
    pending_stop = None
    triggered = False
    partial_taken = False
    gross = None
    outcome = "TIME"
    trigger_bar = None

    for j in range(ei, end + 1):
        if pending_stop is not None:
            active_stop = min(active_stop, pending_stop)
            pending_stop = None

        b = bars[j]

        # Adverse-first on every bar, matching the parent lab.
        if b.h >= active_stop:
            rem_r = (entry - active_stop) / risk
            if partial_taken:
                gross = partial * trigger_r + (1.0 - partial) * rem_r
                outcome = "BE_STOP" if active_stop == entry else "TRAIL_STOP"
            else:
                gross = rem_r
                outcome = "SL" if active_stop > entry else "BE_STOP"
            break

        # Structural target remains authoritative. If both target and trigger are
        # touched on a favorable-only bar, the target closes the trade; for a
        # partial policy the trigger slice is credited first, exactly as in v3.
        if b.l <= target:
            if trigger_r is not None and not triggered and b.l <= trigger_px:
                triggered = True
                trigger_bar = j
                if partial > 0:
                    partial_taken = True
                    gross = partial * trigger_r + (1.0 - partial) * target_r
                else:
                    gross = target_r
            elif partial_taken:
                gross = partial * trigger_r + (1.0 - partial) * target_r
            else:
                gross = target_r
            outcome = "STRUCTURAL_TP"
            break

        if trigger_r is not None and not triggered and b.l <= trigger_px:
            triggered = True
            trigger_bar = j
            partial_taken = partial > 0
            # BE becomes active from the NEXT bar only.
            pending_stop = entry
            continue

    if gross is None:
        mark_r = max(-1.0, min(target_r, (entry - float(bars[end].c)) / risk))
        if partial_taken:
            gross = partial * trigger_r + (1.0 - partial) * mark_r
            outcome = "TIME_AFTER_PARTIAL"
        else:
            gross = mark_r
            outcome = "TIME"

    return {
        "symbol": setup.symbol,
        "entry_t": setup.entry_t,
        "year": datetime.fromtimestamp(setup.entry_t / 1000, tz=timezone.utc).year,
        "policy": policy,
        "tp2_kind": cfg["kind"],
        "trigger_r": trigger_r,
        "partial_fraction": partial,
        "triggered": triggered,
        "partial_taken": partial_taken,
        "trigger_bar": trigger_bar,
        "gross_r": gross,
        "base_friction_r": base.friction_r(setup),
        "net_r": gross - base.friction_r(setup),
        "outcome": outcome,
        "structural_rr": target_r,
        "risk_pct": float(setup.risk_pct),
    }


def metrics(rows, cost_rate=base.BASE_COST_RATE):
    if not rows:
        return {"trades": 0, "win_rate": None, "avg_r": None, "median_r": None,
                "pf": None, "sum_r": 0.0, "max_dd_r": 0.0,
                "max_losing_streak": 0, "trigger_rate": None}
    xs = sorted(rows, key=lambda r: r["entry_t"])
    scale = cost_rate / base.BASE_COST_RATE
    rs = [float(r["gross_r"]) - float(r["base_friction_r"]) * scale for r in xs]
    gp = sum(x for x in rs if x > 0)
    gl = -sum(x for x in rs if x <= 0)
    eq = peak = dd = 0.0
    streak = worst = 0
    for x in rs:
        eq += x
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
        if x <= 0:
            streak += 1
            worst = max(worst, streak)
        else:
            streak = 0
    triggable = [r for r in xs if r["trigger_r"] is not None]
    return {
        "trades": len(xs),
        "win_rate": sum(x > 0 for x in rs) / len(rs),
        "avg_r": statistics.mean(rs),
        "median_r": statistics.median(rs),
        "pf": gp / gl if gl > 0 else None,
        "sum_r": sum(rs),
        "max_dd_r": dd,
        "max_losing_streak": worst,
        "trigger_rate": (sum(bool(r["triggered"]) for r in triggable) / len(triggable)) if triggable else None,
    }


def by_year(rows, cost_rate=base.BASE_COST_RATE):
    return {str(y): metrics([r for r in rows if r["year"] == y], cost_rate)
            for y in sorted({r["year"] for r in rows})}


def main():
    sess = requests.Session()
    sess.headers.update({"User-Agent": "strategy1-tp2-be-comparison-v1"})
    universe = base.current_universe_meta(sess, base.TOP_N, base.MIN_CURRENT_QV)
    results = {name: [] for name in POLICIES}
    coverage, errors = [], []

    for n, meta in enumerate(universe, 1):
        sym = meta["symbol"]
        onboard = int(meta.get("onboard_date") or base.FETCH_START_MS)
        sym_start = max(base.FETCH_START_MS, onboard)
        if sym_start >= base.END_MS:
            coverage.append({"symbol": sym, "eligible": False, "reason": "onboard_after_window"})
            continue
        try:
            bars = base.fetch_15m(sess, sym, sym_start, base.END_MS - 1)
            idx = {b.t: i for i, b in enumerate(bars)}
            pairs = base.build_mode_setups(sym, bars, base.ENTRY_MODE, .15, base.MIN_EVENT_QV)
            frozen = [(s, c) for s, c in pairs
                      if base.START_MS <= s.entry_t < base.END_MS
                      and s.event_return >= base.PUMP_MIN and bool(s.fib)]
            for setup, _ctx in frozen:
                for name, cfg in POLICIES.items():
                    r = simulate(setup, bars, idx, name, cfg)
                    if r is not None:
                        results[name].append(r)
            coverage.append({"symbol": sym, "eligible": True, "bars": len(bars), "entries": len(frozen)})
            print(f"[{n}/{len(universe)}] {sym}: entries={len(frozen)}", flush=True)
        except Exception as exc:
            errors.append({"symbol": sym, "error": repr(exc)})
            print(f"ERROR {sym}: {exc!r}", flush=True)

    summary = {}
    for name, rows in results.items():
        yearly = by_year(rows)
        eligible_years = [v for v in yearly.values() if v["trades"] >= 8 and v["avg_r"] is not None]
        summary[name] = {
            "full": metrics(rows),
            "by_year": yearly,
            "positive_years": sum(v["avg_r"] > 0 for v in eligible_years),
            "year_count_with_n8": len(eligible_years),
            "worst_year_avg_r": min((v["avg_r"] for v in eligible_years), default=None),
            "cost_stress": {str(c): metrics(rows, c) for c in (0.0010, 0.0015, 0.0020, 0.0030)},
            "outcomes": {o: sum(r["outcome"] == o for r in rows) for o in sorted({r["outcome"] for r in rows})},
        }

    control = summary["CONTROL_STRUCTURAL"]["full"]
    for name, block in summary.items():
        m = block["full"]
        block["vs_control"] = {
            "avg_r_delta": None if m["avg_r"] is None or control["avg_r"] is None else m["avg_r"] - control["avg_r"],
            "pf_delta": None if m["pf"] is None or control["pf"] is None else m["pf"] - control["pf"],
            "sum_r_delta": m["sum_r"] - control["sum_r"],
            "max_dd_delta_r": m["max_dd_r"] - control["max_dd_r"],
        }

    ranked = sorted(summary.items(), key=lambda kv: (
        kv[1]["positive_years"],
        kv[1]["worst_year_avg_r"] if kv[1]["worst_year_avg_r"] is not None else -999,
        kv[1]["full"]["avg_r"] if kv[1]["full"]["avg_r"] is not None else -999,
        kv[1]["full"]["pf"] if kv[1]["full"]["pf"] is not None else 0,
        -kv[1]["full"]["max_dd_r"],
    ), reverse=True)

    report = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "research_only": True,
        "order_placement": False,
        "exploratory_exit_selection": True,
        "parent_lab": "strategy1_profit_protection_lab_v3",
        "window": {"start": base.START.isoformat(), "end_exclusive": base.END.isoformat()},
        "entry": {"mode": base.ENTRY_MODE, "pump_min": base.PUMP_MIN, "must_fib": True},
        "tp2_definition_note": "No canonical TP2 label exists in the frozen Strategy-1 research code; v1 therefore pre-specifies fixed 2.0R and 2/3-of-structural-target interpretations and reports them separately.",
        "policies": POLICIES,
        "coverage": coverage,
        "errors": errors,
        "entry_count": max((len(v) for v in results.values()), default=0),
        "results": summary,
        "ranked": [name for name, _ in ranked],
        "selection_rule": "Exploratory only. Compare against structural control on avgR, PF, sumR, maxDD, yearly stability and cost stress. Any chosen rule must be frozen for future forward validation; do not reuse prior OOS for tuning.",
    }

    OUTDIR.mkdir(parents=True, exist_ok=True)
    (OUTDIR / "summary.json").write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    print(json.dumps({"errors": errors, "entry_count": report["entry_count"],
                      "ranked": report["ranked"],
                      "full": {k: v["full"] for k, v in summary.items()}}, indent=2), flush=True)
    return 0 if not errors else 2


if __name__ == "__main__":
    raise SystemExit(main())
