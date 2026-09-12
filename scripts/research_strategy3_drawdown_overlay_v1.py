#!/usr/bin/env python3
"""Strategy 3 drawdown-control overlay lab v1.

Research only. No order placement.

IMPORTANT:
- The frozen Strategy 3 signal is NOT changed.
- Same symbol-disjoint validation universe as the passed frozen replication.
- This is post-validation exploratory management research on already-viewed outcomes.
- Any apparent winner must be frozen and tested on future/untouched data before promotion.

Frozen signal:
SHORT + HOLD2 + STRICT_TREND, next-1h-open entry,
structural stop above rejection/swing high + 0.10 ATR,
2R objective, 24h maximum hold.

We only test a small set of drawdown-management overlays:
1) exit overlays: partial at +1R, break-even after +1R, shorter time stop;
2) portfolio risk brakes on the unchanged control outcomes.
"""
from __future__ import annotations

import json
import statistics
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List

from scripts.research_strategy4_sr_rejection_continuation_v1 import (
    COST_RATE,
    load_1h,
    detect_signals,
    passes_filter,
)
from scripts.validate_strategy3_sr_rejection_frozen_v1 import SYMBOLS

OUTDIR = Path("backtest_results/strategy3_drawdown_overlay_v1")
SIDE = "SHORT"
CONFIRMATION = "HOLD2"
FILTER = "STRICT_TREND"
RR = 2.0
HOLD_H = 24

EXIT_POLICIES = (
    "CONTROL_2R_24H",
    "HALF_1R_RUN2R_KEEP",
    "HALF_1R_RUN2R_BE",
    "FULL_BE_AFTER_1R",
    "CONTROL_2R_12H",
    "CONTROL_2R_8H",
)
RISK_OVERLAYS = (
    "FIXED_1R",
    "LOSS3_HALF_UNTIL_WIN",
    "DD6_HALF",
    "DD6_HALF_DD10_QUARTER",
)


def exit_sim(sig, bars, policy: str) -> dict:
    risk = abs(sig.entry - sig.stop)
    if risk <= 0:
        return {"net_r": 0.0, "outcome": "INVALID"}
    target1 = sig.entry - 1.0 * risk
    target2 = sig.entry - 2.0 * risk
    max_h = 24
    if policy == "CONTROL_2R_12H":
        max_h = 12
    elif policy == "CONTROL_2R_8H":
        max_h = 8

    partial = policy in ("HALF_1R_RUN2R_KEEP", "HALF_1R_RUN2R_BE")
    be_full = policy == "FULL_BE_AFTER_1R"
    be_runner = policy == "HALF_1R_RUN2R_BE"
    tp1_done = False
    be_armed = False
    realized_gross = 0.0
    open_frac = 1.0
    last = sig.entry
    outcome = "TIME"

    for k in range(sig.entry_i, min(len(bars), sig.entry_i + max_h)):
        b = bars[k]
        last = b.c
        active_stop = sig.entry if be_armed else sig.stop
        # adverse-first on every bar
        if b.h >= active_stop:
            stop_r = 0.0 if be_armed else -1.0
            realized_gross += open_frac * stop_r
            open_frac = 0.0
            outcome = "BE" if be_armed else "SL"
            break

        if partial and not tp1_done and b.l <= target1:
            realized_gross += 0.5 * 1.0
            open_frac = 0.5
            tp1_done = True
            outcome = "TP1"
            # BE only becomes active from the next bar.
            if be_runner:
                be_armed = True
            if b.l <= target2:
                realized_gross += open_frac * 2.0
                open_frac = 0.0
                outcome = "TP2"
                break
            continue

        if be_full and not be_armed and b.l <= target1:
            be_armed = True
            if b.l <= target2:
                realized_gross += 2.0
                open_frac = 0.0
                outcome = "TP2"
                break
            continue

        if b.l <= target2:
            realized_gross += open_frac * 2.0
            open_frac = 0.0
            outcome = "TP2"
            break

    if open_frac > 0:
        mtm = (sig.entry - last) / risk
        mtm = max(-1.0, min(2.0, mtm))
        realized_gross += open_frac * mtm
        outcome = outcome if outcome != "TIME" else "TIME"

    # Same cost model as frozen Strategy 3: one full round-trip R-cost equivalent.
    net = realized_gross - COST_RATE * sig.entry / risk
    return {
        "net_r": net,
        "gross_r": realized_gross,
        "outcome": outcome,
        "tp1_done": tp1_done,
        "be_armed": be_armed,
    }


def metrics(rows: List[dict], rkey: str = "net_r") -> dict:
    xs = sorted(rows, key=lambda x: (x["signal_t"], x["symbol"]))
    vals = [float(x[rkey]) for x in xs]
    if not vals:
        return {"trades": 0, "avg_r": None, "pf": None, "sum_r": 0.0, "max_dd_r": 0.0, "win_rate": None, "max_losing_streak": 0}
    gp = sum(x for x in vals if x > 0)
    gl = -sum(x for x in vals if x < 0)
    eq = peak = dd = 0.0
    streak = worst_streak = 0
    for x in vals:
        eq += x
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
        if x <= 0:
            streak += 1
            worst_streak = max(worst_streak, streak)
        else:
            streak = 0
    return {
        "trades": len(vals),
        "win_rate": sum(x > 0 for x in vals) / len(vals),
        "avg_r": statistics.mean(vals),
        "median_r": statistics.median(vals),
        "pf": gp / gl if gl > 0 else None,
        "sum_r": sum(vals),
        "max_dd_r": dd,
        "max_losing_streak": worst_streak,
    }


def apply_risk_overlay(rows: List[dict], mode: str) -> List[dict]:
    xs = sorted(rows, key=lambda x: (x["signal_t"], x["symbol"]))
    out = []
    eq = 0.0
    peak = 0.0
    loss_streak = 0
    for r in xs:
        raw = float(r["net_r"])
        dd_before = peak - eq
        weight = 1.0
        if mode == "LOSS3_HALF_UNTIL_WIN" and loss_streak >= 3:
            weight = 0.5
        elif mode == "DD6_HALF":
            if dd_before >= 6.0:
                weight = 0.5
        elif mode == "DD6_HALF_DD10_QUARTER":
            if dd_before >= 10.0:
                weight = 0.25
            elif dd_before >= 6.0:
                weight = 0.5
        weighted = raw * weight
        eq += weighted
        peak = max(peak, eq)
        if raw <= 0:
            loss_streak += 1
        else:
            loss_streak = 0
        out.append({**r, "risk_overlay": mode, "risk_weight": weight, "weighted_r": weighted})
    return out


def main() -> int:
    OUTDIR.mkdir(parents=True, exist_ok=True)
    by_policy: Dict[str, List[dict]] = {p: [] for p in EXIT_POLICIES}
    coverage = {}
    errors = []

    for n, sym in enumerate(SYMBOLS, 1):
        try:
            bars = load_1h(sym)
            sigs = detect_signals(sym, bars)
            kept = [
                s for s in sigs
                if s.side == SIDE
                and s.confirmation == CONFIRMATION
                and passes_filter(s, FILTER)
            ]
            for sig in kept:
                for p in EXIT_POLICIES:
                    out = exit_sim(sig, bars, p)
                    by_policy[p].append({
                        "symbol": sym,
                        "signal_t": sig.signal_t,
                        "entry": sig.entry,
                        "stop": sig.stop,
                        "risk_pct": sig.risk_pct,
                        "policy": p,
                        **out,
                    })
            coverage[sym] = {"bars": len(bars), "frozen_signals": len(kept)}
            print(f"[{n}/{len(SYMBOLS)}] {sym}: frozen={len(kept)}", flush=True)
        except Exception as exc:
            errors.append({"symbol": sym, "error": repr(exc)})
            print(f"ERROR {sym}: {exc!r}", flush=True)

    exit_summary = {p: metrics(rows) for p, rows in by_policy.items()}
    control_rows = by_policy["CONTROL_2R_24H"]
    risk_summary = {}
    for mode in RISK_OVERLAYS:
        weighted = apply_risk_overlay(control_rows, mode)
        risk_summary[mode] = metrics(weighted, "weighted_r")
        risk_summary[mode]["avg_risk_weight"] = statistics.mean(x["risk_weight"] for x in weighted) if weighted else None
        risk_summary[mode]["full_r_equiv_exposure"] = sum(x["risk_weight"] for x in weighted)

    control = exit_summary["CONTROL_2R_24H"]
    promising = []
    for p, m in exit_summary.items():
        if p == "CONTROL_2R_24H" or not m["trades"]:
            continue
        if (
            m["avg_r"] is not None and control["avg_r"] is not None
            and m["avg_r"] >= 0.80 * control["avg_r"]
            and m["max_dd_r"] <= 0.75 * control["max_dd_r"]
            and (m["pf"] or 0) >= 1.05
        ):
            promising.append({"type": "exit", "name": p, "metrics": m})
    for mode, m in risk_summary.items():
        if mode == "FIXED_1R":
            continue
        if (
            m["avg_r"] is not None and control["avg_r"] is not None
            and m["avg_r"] >= 0.70 * control["avg_r"]
            and m["max_dd_r"] <= 0.70 * control["max_dd_r"]
        ):
            promising.append({"type": "risk", "name": mode, "metrics": m})

    report = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "strategy": "Strategy 3 S/R Rejection Continuation Drawdown Overlay v1",
        "research_only": True,
        "order_placement": False,
        "exploratory_post_validation": True,
        "frozen_signal_unchanged": {
            "side": SIDE,
            "confirmation": CONFIRMATION,
            "filter": FILTER,
            "entry": "next 1h open",
            "stop": "recent rejection/swing high + 0.10 ATR",
            "base_rr": 2.0,
            "base_hold_h": 24,
        },
        "coverage": coverage,
        "errors": errors,
        "exit_policies": exit_summary,
        "risk_overlays_on_control": risk_summary,
        "pre_registered_promising_gate": {
            "exit": "retain >=80% control AvgR, reduce MaxDD >=25%, PF >=1.05",
            "risk": "retain >=70% control AvgR, reduce MaxDD >=30%",
        },
        "promising": promising,
        "notes": [
            "The already-passed frozen Strategy 3 signal is not re-tuned here.",
            "This lab reuses the viewed symbol-disjoint validation sample, so any winner is exploratory only.",
            "A management overlay selected here must be frozen and tested on future/untouched data before execution.",
        ],
    }
    (OUTDIR / "summary.json").write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    print(json.dumps({"errors": errors, "control": control, "exit_policies": exit_summary, "risk_overlays": risk_summary, "promising": promising}, indent=2), flush=True)
    return 0 if not errors else 2


if __name__ == "__main__":
    raise SystemExit(main())
