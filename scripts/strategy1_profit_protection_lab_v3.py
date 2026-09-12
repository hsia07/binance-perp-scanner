#!/usr/bin/env python3
"""Strategy 1 profit-protection lab v3.

RESEARCH ONLY. NO ORDER PLACEMENT.

Entry is frozen Strategy-1 Candidate A:
- SHORT / FAILED_RECLAIM
- pump >= 20%
- Fibonacci confluence required
- all other causal entry rules unchanged

This is EXPLORATORY exit research on the already-used 2023-09-13..2026-09-12
research window. The earlier 2021-09-12..2023-09-12 frozen OOS is NOT used for
selection here because it has already been viewed. Any winner from this lab must
be frozen and validated only on future forward data.

Five pre-specified management policies:
1) original structural exit control
2) +0.50R -> full position stop to BE, keep structural target
3) +0.50R -> take 25%, remainder stop to BE, keep structural target
4) +0.50R -> take 33%, remainder BE then trail behind confirmed 15m swing highs
5) +0.75R -> full position stop to BE, keep structural target

Stop changes become active from the NEXT bar only. Swing highs are confirmed
causally: bar j-1 must exceed j-2 and be >= j, so the new trail can only become
active on j+1. Same-bar ambiguity is adverse-first.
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

OUTDIR = Path("backtest_results/strategy1_profit_protection_lab_v3")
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
BASE_COST_RATE = 0.001
MAX_BARS = 96

POLICIES = {
    "CONTROL_STRUCTURAL": {"trigger_r": None, "partial": 0.0, "mode": "KEEP"},
    "PROTECT_050_BE_FULL": {"trigger_r": 0.50, "partial": 0.0, "mode": "BE"},
    "PART25_050_BE_STRUCT": {"trigger_r": 0.50, "partial": 0.25, "mode": "BE"},
    "PART33_050_SWING_STRUCT": {"trigger_r": 0.50, "partial": 0.33, "mode": "SWING"},
    "PROTECT_075_BE_FULL": {"trigger_r": 0.75, "partial": 0.0, "mode": "BE"},
}


def friction_r(setup, cost_rate=BASE_COST_RATE):
    risk = float(setup.stop) - float(setup.entry)
    return cost_rate * float(setup.entry) / risk if risk > 0 else 0.0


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

    end = min(len(bars) - 1, ei + MAX_BARS - 1)
    trigger_r = cfg["trigger_r"]
    trigger_px = None if trigger_r is None else entry - float(trigger_r) * risk
    partial = float(cfg["partial"])
    mode = cfg["mode"]

    active_stop = initial_stop
    pending_stop = None
    triggered = trigger_r is None
    partial_taken = False
    gross = None
    outcome = "TIME"
    trigger_bar = None
    trail_updates = 0

    for j in range(ei, end + 1):
        if pending_stop is not None:
            active_stop = min(active_stop, pending_stop)
            pending_stop = None

        b = bars[j]

        # adverse-first on every bar
        if b.h >= active_stop:
            rem_r = (entry - active_stop) / risk
            if partial_taken:
                gross = partial * float(trigger_r) + (1.0 - partial) * rem_r
                outcome = "TRAIL_STOP" if active_stop < entry else "BE_STOP"
            else:
                gross = rem_r
                outcome = "SL" if active_stop > entry else ("BE_STOP" if active_stop == entry else "TRAIL_STOP")
            break

        # structural target check; if trigger and target are both touched on a favorable-only bar,
        # partial policy earns its trigger slice and runner slice.
        if b.l <= target:
            if trigger_r is not None and not triggered and b.l <= trigger_px:
                triggered = True
                trigger_bar = j
                if partial > 0:
                    partial_taken = True
                    gross = partial * float(trigger_r) + (1.0 - partial) * target_r
                else:
                    gross = target_r
            elif partial_taken:
                gross = partial * float(trigger_r) + (1.0 - partial) * target_r
            else:
                gross = target_r
            outcome = "STRUCTURAL_TP"
            break

        if trigger_r is not None and not triggered and b.l <= trigger_px:
            triggered = True
            trigger_bar = j
            partial_taken = partial > 0
            if mode in ("BE", "SWING"):
                # active only from next bar
                pending_stop = entry
            continue

        if triggered and mode == "SWING" and j >= ei + 2:
            # causal 3-bar pivot high confirmed at j by observing j-1 versus j-2 and j.
            h0 = float(bars[j-2].h)
            h1 = float(bars[j-1].h)
            h2 = float(bars[j].h)
            if h1 > h0 and h1 >= h2:
                candidate = min(entry, h1 + 0.05 * risk)
                if candidate < active_stop and (pending_stop is None or candidate < pending_stop):
                    pending_stop = candidate
                    trail_updates += 1

    if gross is None:
        mark_r = max(-1.0, min(target_r, (entry - float(bars[end].c)) / risk))
        if partial_taken:
            gross = partial * float(trigger_r) + (1.0 - partial) * mark_r
            outcome = "TIME_AFTER_PARTIAL"
        else:
            gross = mark_r
            outcome = "TIME"

    return {
        "symbol": setup.symbol,
        "entry_t": setup.entry_t,
        "year": datetime.fromtimestamp(setup.entry_t / 1000, tz=timezone.utc).year,
        "policy": policy,
        "trigger_r": trigger_r,
        "partial_fraction": partial,
        "mode": mode,
        "triggered": bool(triggered if trigger_r is not None else False),
        "partial_taken": partial_taken,
        "trail_updates": trail_updates,
        "gross_r": gross,
        "base_friction_r": friction_r(setup),
        "net_r": gross - friction_r(setup),
        "outcome": outcome,
        "structural_rr": target_r,
        "risk_pct": float(setup.risk_pct),
    }


def metrics(rows, cost_rate=BASE_COST_RATE):
    if not rows:
        return {"trades": 0, "win_rate": None, "avg_r": None, "median_r": None,
                "pf": None, "sum_r": 0.0, "max_dd_r": 0.0, "max_losing_streak": 0,
                "trigger_rate": None}
    xs = sorted(rows, key=lambda r: r["entry_t"])
    scale = cost_rate / BASE_COST_RATE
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
            streak += 1; worst = max(worst, streak)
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


def by_year(rows, cost_rate=BASE_COST_RATE):
    return {str(y): metrics([r for r in rows if r["year"] == y], cost_rate)
            for y in sorted({r["year"] for r in rows})}


def main():
    sess = requests.Session()
    sess.headers.update({"User-Agent": "strategy1-profit-protection-lab-v3"})
    universe = current_universe_meta(sess, TOP_N, MIN_CURRENT_QV)
    results = {name: [] for name in POLICIES}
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
            idx = {b.t: i for i, b in enumerate(bars)}
            pairs = build_mode_setups(sym, bars, ENTRY_MODE, .15, MIN_EVENT_QV)
            frozen = [(s, c) for s, c in pairs
                      if START_MS <= s.entry_t < END_MS and s.event_return >= PUMP_MIN and bool(s.fib)]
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
        base = metrics(rows)
        yearly = by_year(rows)
        eligible_years = [v for v in yearly.values() if v["trades"] >= 8 and v["avg_r"] is not None]
        summary[name] = {
            "full": base,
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
        "do_not_use_prior_frozen_oos_for_selection": True,
        "window": {"start": START.isoformat(), "end_exclusive": END.isoformat()},
        "entry": {"mode": ENTRY_MODE, "pump_min": PUMP_MIN, "must_fib": True},
        "policies": POLICIES,
        "cost_model": "Inherited Strategy-1 friction model; total notional fee assumed roughly unchanged by splitting exits; cost stress represents worse effective fees/slippage.",
        "coverage": coverage,
        "errors": errors,
        "entry_count": max((len(v) for v in results.values()), default=0),
        "results": summary,
        "ranked": [name for name, _ in ranked],
        "selection_rule": "Exploratory only. Prefer positive avgR/PF improvement versus structural control without materially worse DD, stable across eligible years and cost stress. Any selected policy must be frozen for future forward validation; do not reuse 2021-2023 OOS for tuning.",
    }
    OUTDIR.mkdir(parents=True, exist_ok=True)
    (OUTDIR / "summary.json").write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    print(json.dumps({"errors": errors, "entry_count": report["entry_count"],
                      "ranked": report["ranked"],
                      "full": {k: v["full"] for k, v in summary.items()}}, indent=2), flush=True)
    return 0 if not errors else 2


if __name__ == "__main__":
    raise SystemExit(main())
