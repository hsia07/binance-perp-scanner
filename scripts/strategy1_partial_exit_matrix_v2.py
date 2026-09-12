#!/usr/bin/env python3
"""Strategy 1 partial-exit matrix v2.

Research only. No order placement.

Keep the frozen Strategy-1 Candidate-A entry unchanged and test the specific
partial-profit idea suggested after the short-exit lab:
- take 30% or 50% at +0.50R;
- run the remainder to +1.25R, +1.50R, or the original structural target;
- compare keeping the original stop versus moving the remainder to break-even
  after TP1 (break-even becomes active on subsequent bars only).

Four single-exit controls are included. Same-bar ambiguity is adverse-first.
This reuses the discovery-era history, so all selection is exploratory and any
winner needs separately frozen replication / forward paper testing.
"""
from __future__ import annotations

import json
import statistics
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

from scripts.backtest_structure_confluence_v2 import fetch_15m
from scripts.backtest_structure_confluence_v3_2 import current_universe_meta
from scripts.causal_confluence_lab_v1 import build_mode_setups

OUTDIR = Path("backtest_results/strategy1_partial_exit_matrix_v2")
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
TP1_R = 0.50
MAX_BARS = 96  # 24h on 15m bars

# The matrix is deliberately small and pre-specified rather than a broad optimizer.
POLICIES = {
    "CONTROL_TP_0_50R": {"kind": "single", "runner": 0.50},
    "CONTROL_TP_1_25R": {"kind": "single", "runner": 1.25},
    "CONTROL_TP_1_50R": {"kind": "single", "runner": 1.50},
    "CONTROL_STRUCTURAL": {"kind": "single", "runner": "STRUCTURAL"},
}
for frac in (0.30, 0.50):
    for runner in (1.25, 1.50, "STRUCTURAL"):
        tag = "STRUCT" if runner == "STRUCTURAL" else f"{runner:.2f}R".replace(".", "_")
        for stop_mode in ("KEEP", "BE"):
            POLICIES[f"PART{int(frac*100)}_TP050_RUN_{tag}_{stop_mode}"] = {
                "kind": "partial", "fraction": frac, "runner": runner, "stop_mode": stop_mode,
            }


def bar_index(bars):
    return {b.t: i for i, b in enumerate(bars)}


def friction_r(setup):
    risk = setup.stop - setup.entry
    return COST_RATE * setup.entry / risk if risk > 0 else 0.0


def runner_target(setup, risk, runner):
    if runner == "STRUCTURAL":
        return setup.structural_target, float(setup.target_rr)
    rr = float(runner)
    return setup.entry - rr * risk, rr


def simulate(setup, bars, idx, policy, cfg):
    ei = idx.get(setup.entry_t)
    if ei is None:
        return None
    entry = float(setup.entry)
    initial_stop = float(setup.stop)
    risk = initial_stop - entry
    if risk <= 0:
        return None
    end = min(len(bars) - 1, ei + MAX_BARS - 1)

    if cfg["kind"] == "single":
        target, target_r = runner_target(setup, risk, cfg["runner"])
        gross = None
        outcome = "TIME"
        for j in range(ei, end + 1):
            b = bars[j]
            if b.h >= initial_stop:  # adverse-first
                gross, outcome = -1.0, "SL"
                break
            if b.l <= target:
                gross, outcome = target_r, "TP"
                break
        if gross is None:
            gross = max(-1.0, min(target_r, (entry - bars[end].c) / risk))
        return {
            "symbol": setup.symbol, "entry_t": setup.entry_t,
            "year": datetime.fromtimestamp(setup.entry_t / 1000, tz=timezone.utc).year,
            "policy": policy, "kind": "single", "partial_fraction": 0.0,
            "runner_rr": target_r, "stop_mode": "KEEP", "tp1_hit": False,
            "gross_r": gross, "net_r": gross - friction_r(setup), "outcome": outcome,
            "structural_rr": float(setup.target_rr), "risk_pct": float(setup.risk_pct),
        }

    frac = float(cfg["fraction"])
    target2, runner_r = runner_target(setup, risk, cfg["runner"])
    tp1 = entry - TP1_R * risk
    active_stop = initial_stop
    tp1_hit = False
    be_active = False
    gross = None
    outcome = "TIME"

    for j in range(ei, end + 1):
        b = bars[j]
        # Conservative: if a bar touches the active stop and favorable levels,
        # assume the adverse stop happened first.
        if b.h >= active_stop:
            if not tp1_hit:
                gross = -1.0
                outcome = "SL_PRE_TP1"
            else:
                rem_r = (entry - active_stop) / risk  # -1 at original stop, 0 at BE
                gross = frac * TP1_R + (1.0 - frac) * rem_r
                outcome = "RUNNER_BE" if be_active else "RUNNER_SL"
            break

        if not tp1_hit and b.l <= tp1:
            tp1_hit = True
            # A lower runner target necessarily requires crossing TP1 first, so
            # if the same favorable candle reaches target2 it can fill both.
            if b.l <= target2:
                gross = frac * TP1_R + (1.0 - frac) * runner_r
                outcome = "TP1_AND_RUNNER"
                break
            # Break-even protection is armed only for subsequent bars.
            if cfg["stop_mode"] == "BE":
                active_stop = entry
                be_active = True
            continue

        if tp1_hit and b.l <= target2:
            gross = frac * TP1_R + (1.0 - frac) * runner_r
            outcome = "RUNNER_TP"
            break

    if gross is None:
        mark_r = max(-1.0, min(runner_r, (entry - bars[end].c) / risk))
        gross = (frac * TP1_R + (1.0 - frac) * mark_r) if tp1_hit else mark_r
        outcome = "TIME_AFTER_TP1" if tp1_hit else "TIME_PRE_TP1"

    return {
        "symbol": setup.symbol, "entry_t": setup.entry_t,
        "year": datetime.fromtimestamp(setup.entry_t / 1000, tz=timezone.utc).year,
        "policy": policy, "kind": "partial", "partial_fraction": frac,
        "runner_rr": runner_r, "stop_mode": cfg["stop_mode"], "tp1_hit": tp1_hit,
        "gross_r": gross, "net_r": gross - friction_r(setup), "outcome": outcome,
        "structural_rr": float(setup.target_rr), "risk_pct": float(setup.risk_pct),
    }


def metrics(rows):
    if not rows:
        return {"trades": 0, "win_rate": None, "avg_r": None, "median_r": None,
                "pf": None, "sum_r": 0.0, "max_dd_r": 0.0, "max_losing_streak": 0,
                "tp1_hit_rate": None}
    xs = sorted(rows, key=lambda r: r["entry_t"])
    rs = [float(r["net_r"]) for r in xs]
    gp = sum(x for x in rs if x > 0)
    gl = -sum(x for x in rs if x <= 0)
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
    partials = [r for r in xs if r["kind"] == "partial"]
    return {
        "trades": len(xs), "win_rate": sum(x > 0 for x in rs) / len(rs),
        "avg_r": statistics.mean(rs), "median_r": statistics.median(rs),
        "pf": gp / gl if gl > 0 else None, "sum_r": sum(rs), "max_dd_r": dd,
        "max_losing_streak": best,
        "tp1_hit_rate": (sum(bool(r["tp1_hit"]) for r in partials) / len(partials)) if partials else None,
    }


def by_year(rows):
    return {str(y): metrics([r for r in rows if r["year"] == y]) for y in sorted({r["year"] for r in rows})}


def main():
    sess = requests.Session()
    sess.headers.update({"User-Agent": "strategy1-partial-exit-matrix-v2"})
    universe = current_universe_meta(sess, TOP_N, MIN_CURRENT_QV)
    all_results = {name: [] for name in POLICIES}
    coverage, errors = [], []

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
            frozen = [(s, c) for s, c in pairs if START_MS <= s.entry_t < END_MS and s.event_return >= PUMP_MIN and bool(s.fib)]
            coverage.append({"symbol": sym, "eligible": True, "bars": len(bars), "frozen_entries": len(frozen)})
            for setup, _ctx in frozen:
                for name, cfg in POLICIES.items():
                    r = simulate(setup, bars, idx, name, cfg)
                    if r is not None:
                        all_results[name].append(r)
            print(f"[{n}/{len(universe)}] {sym}: frozen={len(frozen)}", flush=True)
        except Exception as exc:
            errors.append({"symbol": sym, "error": repr(exc)})
            print(f"ERROR {sym}: {exc!r}", flush=True)

    results = {}
    for name, rows in all_results.items():
        yearly = by_year(rows)
        eligible_years = [v for v in yearly.values() if v.get("trades", 0) >= 8 and v.get("avg_r") is not None]
        results[name] = {
            "full": metrics(rows), "by_year": yearly,
            "positive_years": sum(v["avg_r"] > 0 for v in eligible_years),
            "year_count_with_n8": len(eligible_years),
            "worst_year_avg_r": min((v["avg_r"] for v in eligible_years), default=None),
            "outcomes": {o: sum(r["outcome"] == o for r in rows) for o in sorted({r["outcome"] for r in rows})},
        }

    def rank_key(item):
        b = item[1]
        m = b["full"]
        return (b["positive_years"], b["worst_year_avg_r"] if b["worst_year_avg_r"] is not None else -999,
                m["avg_r"] if m["avg_r"] is not None else -999, m["pf"] if m["pf"] is not None else 0,
                -(m["max_dd_r"] or 0))

    ranked = sorted(results.items(), key=rank_key, reverse=True)
    report = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "research_only": True, "order_placement": False, "exploratory_exit_selection": True,
        "entry_frozen": {"entry_mode": ENTRY_MODE, "pump_min": PUMP_MIN, "must_fib": True,
                         "other_rules": "unchanged from Strategy 1 Candidate-A frozen entry"},
        "window": {"start": START.isoformat(), "end_exclusive": END.isoformat()},
        "cost_rate": COST_RATE, "tp1_r": TP1_R, "max_horizon_h": 24,
        "policies": POLICIES, "coverage": coverage, "errors": errors,
        "frozen_entry_count": max((len(v) for v in all_results.values()), default=0),
        "results": results,
        "stability_ranked": [{"policy": n, **b} for n, b in ranked],
        "notes": [
            "30% and 50% partial at +0.50R are crossed with 1.25R, 1.50R and structural runners.",
            "KEEP and BE remainder-stop modes are both tested; BE activates only from the next bar after TP1.",
            "Same-bar stop/target ambiguity is adverse-first.",
            "This is an exploratory matrix on the discovery-era history, not independent validation.",
        ],
    }
    OUTDIR.mkdir(parents=True, exist_ok=True)
    (OUTDIR / "summary.json").write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    print(json.dumps({"errors": errors, "frozen_entries": report["frozen_entry_count"],
                      "top5": [x[0] for x in ranked[:5]]}, indent=2), flush=True)
    return 0 if not errors else 2


if __name__ == "__main__":
    raise SystemExit(main())
