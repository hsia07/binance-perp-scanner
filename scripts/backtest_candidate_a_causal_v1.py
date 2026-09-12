#!/usr/bin/env python3
"""Fully causal Candidate A operational backtest.

Research only. No order placement.

Pre-specified variants, frozen before observing results:
- STRICT_ORIGINAL_WINDOW: after a completed 1h confirmation, a later retest/rejection
  must still occur before the original BOS+6h retest horizon expires.
- REARM_6H: after a completed 1h confirmation, allow a fresh 6h window for a later
  retest/rejection.

Both variants preserve the Candidate A core: SHORT only, >=15% pump, 15m BOS,
completed 1h close below neckline, 4h background veto, >=2 confluences among
Fib/neckline/FVG/double-top, bearish rejection, structural stop, entry-to-stop
1%-3%, structural target RR>=1.5, STATIC exit, adverse-first intrabar scoring.
"""
from __future__ import annotations

import json, statistics, time
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

import requests

from scripts.backtest_structure_confluence_v2 import (
    DAY_MS, Setup, atr14, bearish_fvgs, bearish_rejection, fetch_15m,
    four_hour_background_ok, index_by_time, overlaps, pivots, recent_index,
    rolling_sum, simulate,
)
from scripts.backtest_structure_confluence_v3_2 import current_universe_meta, metric_rows

OUTDIR = Path("backtest_results/candidate_a_causal_v1")
VARIANTS = ("STRICT_ORIGINAL_WINDOW", "REARM_6H")


def first_1h_confirm_idx(bars, start_i: int, end_i: int, level: float):
    for j in range(max(0, start_i), min(len(bars), end_i + 1)):
        dt = datetime.fromtimestamp(bars[j].t / 1000, tz=timezone.utc)
        if dt.minute == 45 and bars[j].c < level:
            return j
    return None


def detect_causal_short(symbol, bars, variant, pump_threshold=.15, min_event_qv=5_000_000.0):
    if variant not in VARIANTS:
        raise ValueError(variant)
    if len(bars) < 300:
        return []
    atr = atr14(bars)
    ph, pl = pivots(bars)
    qv24 = rolling_sum([b.qv for b in bars], 96)
    setups = []
    last_event = -10000

    for i in range(100, len(bars) - 150):
        if atr[i] is None or atr[i] <= 0 or i - last_event < 48:
            continue
        if not ph[i]:
            continue
        base = min(b.l for b in bars[i-96:i])
        event_ret = bars[i].h / base - 1 if base > 0 else 0
        if event_ret < pump_threshold or qv24[i] < min_event_qv:
            continue
        neck_i = recent_index(pl, max(5, i-32), i-3)
        if neck_i is None:
            continue
        neckline = bars[neck_i].l
        double = False
        for k in range(max(5, i-32), i-3):
            if ph[k] and abs(bars[k].h-bars[i].h) <= max(.015*bars[i].h, 1.25*atr[i]):
                double = True
                break

        bos_i = next((j for j in range(i+3, min(len(bars)-110, i+36)) if bars[j].c < neckline), None)
        if bos_i is None:
            continue
        breakdown = min(b.l for b in bars[i:bos_i+1])
        rng = bars[i].h - breakdown
        if rng <= 0:
            continue
        fib_lo = breakdown + .50*rng
        fib_hi = breakdown + .786*rng
        fvgs = bearish_fvgs(bars, max(i-2, bos_i-20), bos_i+1)
        if not four_hour_background_ok(bars, bos_i, "SHORT"):
            continue

        # Causal gate: confirmation must be a COMPLETED 1h close known before retest.
        confirm_i = first_1h_confirm_idx(bars, bos_i, min(len(bars)-101, bos_i+24), neckline)
        if confirm_i is None:
            continue
        start_j = confirm_i + 1
        if variant == "STRICT_ORIGINAL_WINDOW":
            stop_j = min(len(bars)-100, bos_i+25)
        else:
            stop_j = min(len(bars)-100, confirm_i+25)
        if start_j >= stop_j:
            continue

        entry_i = flags = retest = None
        invalidated = False
        for j in range(start_j, stop_j):
            a = atr[j]
            if not a:
                continue
            if bars[j].c > bars[i].h:
                invalidated = True
                break
            fs = {
                "fib": overlaps(bars[j].l, bars[j].h, fib_lo, fib_hi),
                "neckline": bars[j].h >= neckline-.30*a and bars[j].l <= neckline+.30*a,
                "fvg": any(overlaps(bars[j].l, bars[j].h, z0, z1) for z0, z1 in fvgs),
                "double": double,
            }
            if sum(bool(v) for v in fs.values()) >= 2 and bearish_rejection(bars[j]):
                entry_i = j + 1
                flags = fs
                # Preserve original structural-stop construction from BOS onward.
                retest = max(b.h for b in bars[bos_i+1:j+1])
                break
        if invalidated or entry_i is None:
            continue

        entry = bars[entry_i].o
        a = atr[entry_i] or atr[entry_i-1]
        buf = max(.15*a, .0015*entry)
        stop = retest + buf
        if stop <= entry:
            continue
        risk = stop-entry
        target = breakdown
        reward = entry-target
        if risk <= 0 or entry <= 0 or reward <= 0:
            continue
        rr = reward/risk
        risk_pct = risk/entry
        if not (0.01 <= risk_pct <= 0.03) or rr < 1.5:
            continue

        names = [k for k,v in flags.items() if v]
        setups.append(Setup(
            symbol, "SHORT", bars[i].t, bars[bos_i].t, bars[entry_i].t,
            entry, stop, target, risk_pct, rr, "+".join(names),
            bool(flags["double"]), bool(flags["fib"]), bool(flags["neckline"]), bool(flags["fvg"]),
            True, True, event_ret, qv24[i], bars[i].h, neckline, breakdown, retest,
        ))
        last_event = i
    return setups


def metrics_by_year(rows):
    years = sorted(set(datetime.fromtimestamp(r["entry_t"]/1000, tz=timezone.utc).year for r in rows))
    out = {}
    for y in years:
        xs = [r for r in rows if datetime.fromtimestamp(r["entry_t"]/1000, tz=timezone.utc).year == y]
        out[str(y)] = metric_rows(xs)
    return out


def cost_stress(rows, cost_rate):
    xs = []
    for r in rows:
        risk = abs(r["initial_stop"] - r["entry"])
        y = dict(r)
        y["net_r"] = r["gross_r"] - (cost_rate*r["entry"]/risk if risk > 0 else 0.0)
        xs.append(y)
    return metric_rows(xs)


def main():
    days = 1095
    top_symbols = 80
    min_current_qv = 10_000_000.0
    min_event_qv = 5_000_000.0
    pump_threshold = .15
    base_cost = .001

    sess = requests.Session()
    sess.headers.update({"User-Agent": "candidate-a-causal-v1"})
    end_ms = int(time.time()*1000)
    start_ms = end_ms - days*DAY_MS
    recent_cut = end_ms - 365*DAY_MS
    universe = current_universe_meta(sess, top_symbols, min_current_qv)

    by_variant = {v: [] for v in VARIANTS}
    errors = []
    for n, meta in enumerate(universe, 1):
        sym = meta["symbol"]
        try:
            bars = fetch_15m(sess, sym, max(start_ms, meta["onboard_date"] or start_ms), end_ms)
            for v in VARIANTS:
                setups = detect_causal_short(sym, bars, v, pump_threshold, min_event_qv)
                for s in setups:
                    result = simulate(s, bars, "STATIC", base_cost)
                    if result is None:
                        continue
                    row = asdict(result)
                    row.update({
                        "variant": v,
                        "risk_pct": s.risk_pct,
                        "event_t": s.event_t,
                        "bos_t": s.bos_t,
                        "year": datetime.fromtimestamp(s.entry_t/1000, tz=timezone.utc).year,
                        "segment": "recent_365d" if s.entry_t >= recent_cut else "older_history",
                    })
                    by_variant[v].append(row)
            print(f"[{n}/{len(universe)}] {sym}: " + " ".join(f"{v}={len(by_variant[v])}" for v in VARIANTS), flush=True)
        except Exception as exc:
            errors.append({"symbol": sym, "error": repr(exc)})
            print(f"ERROR {sym}: {exc!r}", flush=True)

    summary = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "research_only": True,
        "order_placement": False,
        "frozen_before_results": list(VARIANTS),
        "rule": {
            "side": "SHORT",
            "pump_threshold": pump_threshold,
            "completed_1h_confirmation_before_retest": True,
            "retest_strictly_after_confirmation_bar": True,
            "risk_pct": [0.01, 0.03],
            "min_rr": 1.5,
            "management": "STATIC",
            "base_cost_rate": base_cost,
        },
        "universe_n": len(universe),
        "errors": errors,
        "variants": {},
    }

    for v in VARIANTS:
        rows = sorted(by_variant[v], key=lambda r: r["entry_t"])
        summary["variants"][v] = {
            "full": metric_rows(rows),
            "by_year": metrics_by_year(rows),
            "older_history": metric_rows([r for r in rows if r["segment"] == "older_history"]),
            "recent_365d": metric_rows([r for r in rows if r["segment"] == "recent_365d"]),
            "cost_stress": {f"{c:.4f}": cost_stress(rows, c) for c in (.001, .0015, .002, .003)},
        }

    OUTDIR.mkdir(parents=True, exist_ok=True)
    (OUTDIR/"summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True), encoding="utf-8")
    for v, rows in by_variant.items():
        rows = sorted(rows, key=lambda r: r["entry_t"])
        (OUTDIR/f"{v.lower()}_trades.json").write_text(json.dumps(rows, indent=2, sort_keys=True), encoding="utf-8")

    compact = {
        "errors": errors,
        "variants": {
            v: {
                "full": summary["variants"][v]["full"],
                "by_year": summary["variants"][v]["by_year"],
                "recent_365d": summary["variants"][v]["recent_365d"],
                "cost_stress": summary["variants"][v]["cost_stress"],
            } for v in VARIANTS
        },
    }
    print(json.dumps(compact, indent=2, sort_keys=True), flush=True)
    return 0 if not errors else 2


if __name__ == "__main__":
    raise SystemExit(main())
