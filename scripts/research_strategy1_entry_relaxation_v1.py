#!/usr/bin/env python3
"""Strategy 1 entry-relaxation ablation v1.

Research only. No order placement.

Question: is Strategy 1 too selective?
Keep the SHORT-after-pump structure/risk/management model fixed and relax only
three interpretable entry gates:
  1) pump threshold: 20% -> 17.5% -> 15%;
  2) Fib: required vs optional (base setup still requires >=2 confluences);
  3) trigger: FAILED_RECLAIM vs earlier NEXT_OPEN after the same causal retest.

This is exploratory model selection on the same 2023-09-13..2026-09-12 research
window. Any winner must be frozen and replicated on disjoint history / forward data.
"""
from __future__ import annotations

import json
import statistics
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

from scripts.backtest_structure_confluence_v2 import fetch_15m, simulate
from scripts.backtest_structure_confluence_v3_2 import current_universe_meta, metric_rows
from scripts.causal_confluence_lab_v1 import build_mode_setups

OUTDIR = Path("backtest_results/strategy1_entry_relaxation_v1")
START = datetime(2023, 9, 13, tzinfo=timezone.utc)
END = datetime(2026, 9, 12, tzinfo=timezone.utc)
WARMUP = timedelta(days=14)
START_MS = int(START.timestamp() * 1000)
END_MS = int(END.timestamp() * 1000)
FETCH_START_MS = int((START - WARMUP).timestamp() * 1000)

TOP_N = 80
MIN_CURRENT_QV = 10_000_000.0
MIN_EVENT_QV = 5_000_000.0
BASE_COST = 0.001
BASE_BUILD_PUMP = 0.15

MODES = ("FAILED_RECLAIM", "NEXT_OPEN")
PUMPS = (0.20, 0.175, 0.15)
FIB_RULES = (True, False)


def vname(mode: str, pump: float, fib_required: bool) -> str:
    trig = "FR" if mode == "FAILED_RECLAIM" else "NEXT"
    p = {0.20: "20", 0.175: "175", 0.15: "15"}[pump]
    return f"{trig}_P{p}_{'FIB' if fib_required else 'ANY2'}"

VARIANTS = {
    vname(m, p, f): {"mode": m, "pump_min": p, "fib_required": f}
    for m in MODES for p in PUMPS for f in FIB_RULES
}
CONTROL = "FR_P20_FIB"


def metrics(rows):
    return metric_rows(rows) if rows else {
        "trades": 0, "avg_r": None, "pf": None, "sum_r": 0.0,
        "win_rate": None, "max_dd_r": 0.0,
    }


def by_year(rows):
    out = {}
    years = sorted({datetime.fromtimestamp(r["entry_t"] / 1000, tz=timezone.utc).year for r in rows})
    for y in years:
        xs = [r for r in rows if datetime.fromtimestamp(r["entry_t"] / 1000, tz=timezone.utc).year == y]
        out[str(y)] = metrics(xs)
    return out


def main() -> int:
    sess = requests.Session()
    sess.headers.update({"User-Agent": "strategy1-entry-relaxation-v1"})
    universe = current_universe_meta(sess, TOP_N, MIN_CURRENT_QV)
    rows = {name: [] for name in VARIANTS}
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
            mode_pairs = {
                mode: build_mode_setups(sym, bars, mode, BASE_BUILD_PUMP, MIN_EVENT_QV)
                for mode in MODES
            }
            counts = {}
            for name, cfg in VARIANTS.items():
                pairs = [
                    (s, ctx) for s, ctx in mode_pairs[cfg["mode"]]
                    if START_MS <= s.entry_t < END_MS
                    and s.event_return >= cfg["pump_min"]
                    and (bool(s.fib) if cfg["fib_required"] else True)
                ]
                counts[name] = len(pairs)
                for setup, ctx in pairs:
                    res = simulate(setup, bars, "STATIC", BASE_COST)
                    if res is None:
                        continue
                    r = asdict(res)
                    r.update(ctx)
                    r.update({
                        "symbol": sym,
                        "entry_t": setup.entry_t,
                        "event_return": setup.event_return,
                        "fib": bool(setup.fib),
                        "variant": name,
                    })
                    rows[name].append(r)
            coverage.append({"symbol": sym, "eligible": True, "bars": len(bars), "variant_counts": counts})
            print(f"[{n}/{len(universe)}] {sym}: control={counts[CONTROL]}", flush=True)
        except Exception as exc:
            errors.append({"symbol": sym, "error": repr(exc)})
            print(f"ERROR {sym}: {exc!r}", flush=True)

    results = {}
    for name, xs in rows.items():
        m = metrics(sorted(xs, key=lambda r: r["entry_t"]))
        yearly = by_year(xs)
        meaningful = [v for v in yearly.values() if v.get("trades", 0) >= 8 and v.get("avg_r") is not None]
        results[name] = {
            "config": VARIANTS[name],
            "full": m,
            "by_year": yearly,
            "positive_meaningful_years": sum(v["avg_r"] > 0 for v in meaningful),
            "meaningful_years": len(meaningful),
            "worst_meaningful_year_avg_r": min((v["avg_r"] for v in meaningful), default=None),
        }

    ctl = results[CONTROL]["full"]
    ctl_n = ctl.get("trades", 0) or 0
    ctl_avg = ctl.get("avg_r") or 0.0
    ctl_dd = ctl.get("max_dd_r") or 0.0
    promising = []
    for name, block in results.items():
        if name == CONTROL:
            continue
        m = block["full"]
        n = m.get("trades", 0) or 0
        avg = m.get("avg_r")
        pf = m.get("pf")
        dd = m.get("max_dd_r") or 0.0
        freq_gain = (n / ctl_n) if ctl_n else None
        edge_retention = (avg / ctl_avg) if (avg is not None and ctl_avg > 0) else None
        block["frequency_gain_vs_control"] = freq_gain
        block["avg_r_retention_vs_control"] = edge_retention
        passes = bool(
            ctl_n > 0 and n >= 1.5 * ctl_n
            and avg is not None and avg > 0
            and avg >= 0.70 * ctl_avg
            and (pf or 0) >= 1.10
            and block["positive_meaningful_years"] >= 2
            and (ctl_dd <= 0 or dd <= 1.75 * ctl_dd)
        )
        block["promising_gate"] = passes
        if passes:
            promising.append(name)

    report = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "research_only": True,
        "order_placement": False,
        "exploratory_relaxation_selection": True,
        "window": {"start": START.isoformat(), "end_exclusive": END.isoformat()},
        "control": CONTROL,
        "fixed_core": {
            "side": "SHORT",
            "base_setup": "same causal Strategy 1 pump/BOS/retest construction",
            "management": "STATIC structural target",
            "cost_rate": BASE_COST,
            "base_builder_pump": BASE_BUILD_PUMP,
        },
        "tested_relaxations": {
            "pump_min": list(PUMPS),
            "fib_required": list(FIB_RULES),
            "trigger_modes": list(MODES),
        },
        "promising_gate": {
            "trade_count": ">= 1.5x control",
            "avg_r": ">0 and >=70% of control",
            "pf": ">=1.10",
            "positive_years_with_n8": ">=2",
            "max_dd": "<=1.75x control",
        },
        "results": results,
        "promising": promising,
        "coverage": coverage,
        "errors": errors,
        "notes": [
            "This is an ablation/relaxation study, not validation.",
            "FAILED_RECLAIM remains the current Strategy 1 core; NEXT_OPEN is tested only as a bounded relaxation.",
            "Fib-optional still requires the base builder's >=2 causal confluences.",
            "Any promising variant must be frozen before testing on the earlier disjoint window or forward data.",
        ],
    }
    OUTDIR.mkdir(parents=True, exist_ok=True)
    (OUTDIR / "summary.json").write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    print(json.dumps({
        "control": results[CONTROL]["full"],
        "promising": promising,
        "errors": errors,
    }, indent=2), flush=True)
    return 0 if not errors else 2


if __name__ == "__main__":
    raise SystemExit(main())
