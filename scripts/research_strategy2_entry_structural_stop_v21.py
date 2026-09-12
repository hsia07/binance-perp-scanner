#!/usr/bin/env python3
"""Strategy 2.1 execution-tuning lab for the frozen Strategy-2 candidate.

Research only; no order placement.

The signal hypothesis is NOT loosened: only 2C_SR_LIQ_FIB SHORT signals from v2 are used.
This lab asks whether execution is too picky and whether a close-based structural stop helps.
Because the candidate was selected using overlapping historical data, every result here is
EXPLORATORY and any winner requires later frozen replication / forward paper evidence.

Entry variants:
- MID_ORIGINAL: exact v2 midpoint entry + original wick stop (control).
- MID_STRUCT: midpoint entry; 1h close beyond key confluence invalidates, with a hard emergency SL.
- NEAR25_STRUCT: entry 25% into the overlap from the near/current-price edge.
- EDGE_STRUCT: entry at the near/current-price edge.
- LADDER_STRUCT: 50% at EDGE + 50% at MID; each leg has its own causal fill lifecycle.

For SHORT signals, the near edge is the lower edge of the overlap zone because confirmation
closes below the planned sell-limit zone. Orders expire after 8h. If +1R runs without a fill,
the stale order is cancelled exactly as in v2. Structural invalidation is a completed 1h close
above the confluence invalidation level; exit is the NEXT 1h open. A farther hard stop remains
for emergency protection. Hard-stop risk is restricted to 0.4%-2.0% to test the user's
"small stop" hypothesis without letting costs dominate absurdly tiny risk distances.
"""
from __future__ import annotations

import csv, json, statistics
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from scripts.research_strategy2_htf_fib_v1 import SYMBOLS, START, DISC_END, VAL_END, END, COST_RATE, load_1h, atr_hours
from scripts.research_strategy2_liq_fib_sr_v2 import (
    Signal, detect_signals, segment, fill_status as original_fill_status,
    simulate_filled as original_simulate_filled,
)

OUTDIR = Path("backtest_results/strategy2_entry_structural_stop_v21")
TTL_H = 8
HOLD_H = 72
RRS = (1.5, 2.0)
VARIANTS = ("MID_ORIGINAL", "MID_STRUCT", "NEAR25_STRUCT", "EDGE_STRUCT", "LADDER_STRUCT")
SEGMENTS = ("discovery", "validation", "final_holdout")


def structural_level(sig: Signal) -> float:
    # Key confluence ceiling. We deliberately do NOT require a wick through the old sweep high
    # to invalidate; the hypothesis is that an hourly CLOSE back above the reclaimed zone means
    # the short thesis has failed/reversed.
    vals = [sig.overlap_hi, sig.sr_level, sig.liq_level]
    if sig.fib_hi is not None:
        vals.append(sig.fib_hi)
    return max(vals)


def entry_for(sig: Signal, mode: str) -> float:
    lo, hi = sig.overlap_lo, sig.overlap_hi
    if mode == "MID":
        return (lo + hi) / 2.0
    if mode == "NEAR25":
        return lo + 0.25 * (hi - lo)
    if mode == "EDGE":
        return lo
    raise ValueError(mode)


def make_plan(sig: Signal, bars, mode: str) -> Optional[dict]:
    entry = entry_for(sig, mode)
    a = atr_hours(bars)[sig.signal_i]
    if a is None or a <= 0 or entry <= 0:
        return None
    invalid = structural_level(sig)
    # Emergency stop outside the close-invalid level: enough room for a wick, but still small.
    hard = invalid + max(0.35 * float(a), 0.0020 * entry)
    risk = hard - entry
    if risk <= 0:
        return None
    risk_pct = risk / entry
    if not (0.004 <= risk_pct <= 0.020):
        return None
    return {"entry": entry, "hard_stop": hard, "invalid_level": invalid, "risk": risk, "risk_pct": risk_pct}


def lifecycle_short(sig: Signal, bars, plan: dict, ttl_h: int = TTL_H) -> dict:
    start = sig.signal_i + 1
    entry, risk, invalid = plan["entry"], plan["risk"], plan["invalid_level"]
    missed = entry - risk
    status, fill_i, cancel_i = "EXPIRED", None, None
    for k in range(start, min(len(bars), start + ttl_h)):
        b = bars[k]
        touched = b.l <= entry <= b.h
        if touched:
            status, fill_i = "FILLED", k
            break
        # A completed close above the structural invalidation level kills the thesis/order.
        if b.c > invalid:
            status, cancel_i = "INVALIDATED_CLOSE", k
            break
        if b.l <= missed and b.h < entry:
            status, cancel_i = "MOVED_WITHOUT_FILL", k
            break
    end_i = fill_i if fill_i is not None else cancel_i if cancel_i is not None else min(len(bars)-1, start + ttl_h - 1)
    stale = False
    if fill_i is None:
        for k in range(end_i + 1, min(len(bars), end_i + 25)):
            if bars[k].l <= entry <= bars[k].h:
                stale = True
                break
    return {
        "status": status, "fill_i": fill_i,
        "fill_delay_h": (fill_i - start + 1) if fill_i is not None else None,
        "stale_touch_next24h": stale,
    }


def simulate_struct_short(sig: Signal, bars, plan: dict, fill_i: int, rr: float) -> dict:
    entry, hard, invalid, risk = plan["entry"], plan["hard_stop"], plan["invalid_level"], plan["risk"]
    target = entry - rr * risk
    gross, outcome, exit_i, last = None, "TIME", None, entry
    for k in range(fill_i, min(len(bars), fill_i + HOLD_H)):
        b = bars[k]
        last = b.c
        # Emergency hard stop is intrabar and adverse-first.
        if b.h >= hard:
            gross, outcome, exit_i = -1.0, "HARD_SL", k
            break
        # Structural failure is known only at this completed 1h close; exit next open.
        # Check it before TP on the same bar to avoid optimistic intrabar ordering.
        if b.c > invalid:
            nx = k + 1
            exit_px = bars[nx].o if nx < len(bars) else b.c
            gross = (entry - exit_px) / risk
            gross = max(-1.0, min(rr, gross))
            outcome, exit_i = "STRUCT_CLOSE", nx if nx < len(bars) else k
            break
        # Do not credit a target on the fill bar (same conservative rule as v2).
        if k > fill_i and b.l <= target:
            gross, outcome, exit_i = rr, "TP", k
            break
    if gross is None:
        gross = max(-1.0, min(rr, (entry - last) / risk))
    net = gross - COST_RATE * entry / risk
    return {"gross_r": gross, "net_r": net, "outcome": outcome, "target": target, "exit_i": exit_i}


def simple_metrics(vals: List[Tuple[int, float]]) -> dict:
    if not vals:
        return {"signals": 0, "win_rate": None, "avg_r_per_signal": None, "pf": None, "sum_r": 0.0, "max_dd_r": 0.0}
    xs = [v for _, v in sorted(vals)]
    gp = sum(x for x in xs if x > 0); gl = -sum(x for x in xs if x < 0)
    eq = peak = dd = 0.0
    for x in xs:
        eq += x; peak = max(peak, eq); dd = max(dd, peak - eq)
    return {
        "signals": len(xs), "win_rate": sum(x > 0 for x in xs) / len(xs),
        "avg_r_per_signal": sum(xs) / len(xs), "median_r": statistics.median(xs),
        "pf": gp / gl if gl else None, "sum_r": sum(xs), "max_dd_r": dd,
    }


def main() -> int:
    OUTDIR.mkdir(parents=True, exist_ok=True)
    rows: List[dict] = []
    coverage = {}; errors = []

    for n, sym in enumerate(SYMBOLS, 1):
        try:
            print(f"[{n}/{len(SYMBOLS)}] {sym}", flush=True)
            bars = load_1h(sym)
            signals = [s for s in detect_signals(sym, bars) if s.setup == "2C_SR_LIQ_FIB" and s.side == "SHORT"]
            coverage[sym] = {"bars_1h": len(bars), "candidate_short_signals": len(signals)}
            for sig in signals:
                base = {"symbol": sig.symbol, "signal_t": sig.signal_t, "signal_i": sig.signal_i,
                        "segment": segment(sig.signal_t), "overlap_lo": sig.overlap_lo,
                        "overlap_hi": sig.overlap_hi, "sr_level": sig.sr_level,
                        "liq_level": sig.liq_level, "fib_hi": sig.fib_hi}

                # Exact original control.
                ofs = original_fill_status(sig, bars, TTL_H)
                for rr in RRS:
                    net = 0.0; outcome = "NO_FILL"
                    if ofs["status"] == "FILLED":
                        sim = original_simulate_filled(sig, bars, int(ofs["fill_i"]), rr)
                        net, outcome = sim["net_r"], sim["outcome"]
                    rows.append({**base, "variant": "MID_ORIGINAL", "rr": rr,
                                 "entry": sig.entry, "risk_pct": sig.risk_pct,
                                 "fill_fraction": 1.0 if ofs["status"] == "FILLED" else 0.0,
                                 "status": ofs["status"], "stale_touch_next24h": ofs["stale_touch_next24h"],
                                 "net_r": net, "outcome": outcome})

                plans = {m: make_plan(sig, bars, m) for m in ("MID", "NEAR25", "EDGE")}
                for mode, variant in (("MID", "MID_STRUCT"), ("NEAR25", "NEAR25_STRUCT"), ("EDGE", "EDGE_STRUCT")):
                    p = plans[mode]
                    if p is None:
                        for rr in RRS:
                            rows.append({**base, "variant": variant, "rr": rr, "entry": None, "risk_pct": None,
                                         "fill_fraction": 0.0, "status": "RISK_FILTER", "stale_touch_next24h": False,
                                         "net_r": 0.0, "outcome": "NO_TRADE"})
                        continue
                    fs = lifecycle_short(sig, bars, p)
                    for rr in RRS:
                        net = 0.0; outcome = "NO_FILL"
                        if fs["status"] == "FILLED":
                            sim = simulate_struct_short(sig, bars, p, int(fs["fill_i"]), rr)
                            net, outcome = sim["net_r"], sim["outcome"]
                        rows.append({**base, "variant": variant, "rr": rr, "entry": p["entry"],
                                     "risk_pct": p["risk_pct"], "fill_fraction": 1.0 if fs["status"] == "FILLED" else 0.0,
                                     "status": fs["status"], "stale_touch_next24h": fs["stale_touch_next24h"],
                                     "net_r": net, "outcome": outcome})

                # 50/50 ladder. Each leg is independently causal; an unfilled leg contributes 0R.
                edge, mid = plans["EDGE"], plans["MID"]
                for rr in RRS:
                    leg_rows = []
                    stale_any = False
                    for lname, p in (("EDGE", edge), ("MID", mid)):
                        if p is None:
                            leg_rows.append((lname, "RISK_FILTER", 0.0, 0.0)); continue
                        fs = lifecycle_short(sig, bars, p); stale_any = stale_any or fs["stale_touch_next24h"]
                        if fs["status"] == "FILLED":
                            sim = simulate_struct_short(sig, bars, p, int(fs["fill_i"]), rr)
                            leg_rows.append((lname, fs["status"], 0.5, 0.5 * sim["net_r"]))
                        else:
                            leg_rows.append((lname, fs["status"], 0.0, 0.0))
                    fill_frac = sum(x[2] for x in leg_rows); net = sum(x[3] for x in leg_rows)
                    rows.append({**base, "variant": "LADDER_STRUCT", "rr": rr,
                                 "entry": None, "risk_pct": None, "fill_fraction": fill_frac,
                                 "status": "+".join(f"{a}:{b}" for a,b,_,_ in leg_rows),
                                 "stale_touch_next24h": stale_any, "net_r": net,
                                 "outcome": "MIXED" if fill_frac else "NO_FILL"})
        except Exception as exc:
            errors.append({"symbol": sym, "error": repr(exc)})
            print(f"ERROR {sym}: {exc!r}", flush=True)

    if rows:
        fields = sorted({k for r in rows for k in r})
        with (OUTDIR / "rows.csv").open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=fields); w.writeheader(); w.writerows(rows)

    report = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(), "research_only": True,
        "order_placement": False, "exploratory": True,
        "contamination_warning": "Same broad historical era used to identify Strategy-2 candidate; winners require frozen replication/forward paper.",
        "candidate_frozen": "2C_SR_LIQ_FIB SHORT", "ttl_h": TTL_H, "rrs": list(RRS),
        "risk_filter": {"min_hard_stop_pct": 0.004, "max_hard_stop_pct": 0.020},
        "coverage": coverage, "errors": errors, "results": {}, "shortlist": []
    }
    for v in VARIANTS:
        report["results"][v] = {}
        for rr in RRS:
            report["results"][v][str(rr)] = {}
            for seg in SEGMENTS:
                xs = [r for r in rows if r["variant"] == v and r["rr"] == rr and r["segment"] == seg]
                vals = [(r["signal_t"], float(r["net_r"])) for r in xs]
                m = simple_metrics(vals)
                m["any_fill_rate"] = (sum(r["fill_fraction"] > 0 for r in xs) / len(xs)) if xs else None
                m["avg_fill_fraction"] = (sum(float(r["fill_fraction"]) for r in xs) / len(xs)) if xs else None
                m["stale_touch_rate"] = (sum(bool(r["stale_touch_next24h"]) for r in xs) / len(xs)) if xs else None
                m["risk_filter_rate"] = (sum(r["status"] == "RISK_FILTER" for r in xs) / len(xs)) if xs else None
                m["struct_close_exits"] = sum(r["outcome"] == "STRUCT_CLOSE" for r in xs)
                m["hard_sl_exits"] = sum(r["outcome"] == "HARD_SL" for r in xs)
                report["results"][v][str(rr)][seg] = m
            segs = report["results"][v][str(rr)]
            avgs = [segs[s].get("avg_r_per_signal") for s in SEGMENTS]
            ns = [segs[s].get("signals", 0) for s in SEGMENTS]
            if all(x is not None and x > 0 for x in avgs) and min(ns) >= 20:
                report["shortlist"].append({"variant": v, "rr": rr, "avg_r_per_signal": avgs, "signals": ns})

    (OUTDIR / "summary.json").write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    print(json.dumps({"errors": errors, "rows": len(rows), "shortlist": report["shortlist"]}, indent=2), flush=True)
    return 0 if not errors else 2


if __name__ == "__main__":
    raise SystemExit(main())
