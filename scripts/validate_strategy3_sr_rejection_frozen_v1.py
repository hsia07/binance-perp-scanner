#!/usr/bin/env python3
"""Frozen symbol-disjoint validation for the renumbered Strategy 3.

NO TUNING / RESEARCH ONLY / NO ORDER PLACEMENT.

Frozen candidate selected BEFORE this validation run:
- S/R rejection continuation, SHORT only
- HOLD2 confirmation: two consecutive completed 1h closes remain below resistance
- STRICT_TREND filter: daily bearish trend plus EMA20/EMA50 separation >= 0.50 daily ATR
- entry at next 1h open after confirmation
- structural stop above the recent rejection/swing high + 0.10 ATR buffer
- fixed 2R target
- 24h maximum hold
- original transaction-cost model and adverse-first intrabar ordering

The validation universe below is disjoint from the original 20-symbol discovery basket.
It is frozen before any results are viewed. Historical dates were visible in other
research, so this is a one-shot symbol-disjoint replication, not fully time-untouched
validation. No parameter changes are allowed after seeing this run.
"""
from __future__ import annotations

import json
import statistics
from datetime import datetime, timezone
from pathlib import Path

from scripts.research_strategy4_sr_rejection_continuation_v1 import (
    load_1h,
    detect_signals,
    passes_filter,
    simulate,
)

OUTDIR = Path("backtest_results/strategy3_sr_rejection_frozen_v1")
SIDE = "SHORT"
CONFIRMATION = "HOLD2"
FILTER = "STRICT_TREND"
RR = 2.0
HOLD_H = 24
CUTOFF_MS = int(datetime(2024, 7, 1, tzinfo=timezone.utc).timestamp() * 1000)

# Fixed before results; disjoint from the 20-symbol discovery basket.
SYMBOLS = (
    "ALGOUSDT", "SANDUSDT", "MANAUSDT", "THETAUSDT", "XTZUSDT",
    "EOSUSDT", "RUNEUSDT", "CRVUSDT", "SUSHIUSDT", "SNXUSDT",
    "KAVAUSDT", "CHZUSDT", "1INCHUSDT", "ZECUSDT", "DASHUSDT",
    "COMPUSDT", "MKRUSDT", "YFIUSDT", "KSMUSDT", "ENJUSDT",
)


def metrics(rows):
    vals = [float(r["net_r"]) for r in sorted(rows, key=lambda x: x["signal_t"])]
    gp = sum(x for x in vals if x > 0)
    gl = -sum(x for x in vals if x < 0)
    eq = peak = dd = 0.0
    streak = best = 0
    for x in vals:
        eq += x
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
        if x <= 0:
            streak += 1
            best = max(best, streak)
        else:
            streak = 0
    return {
        "trades": len(vals),
        "win_rate": sum(x > 0 for x in vals) / len(vals) if vals else None,
        "avg_r": statistics.mean(vals) if vals else None,
        "median_r": statistics.median(vals) if vals else None,
        "pf": gp / gl if gl > 0 else None,
        "sum_r": sum(vals),
        "max_dd_r": dd,
        "max_losing_streak": best,
    }


def main():
    OUTDIR.mkdir(parents=True, exist_ok=True)
    rows = []
    coverage = {}
    errors = []

    for n, sym in enumerate(SYMBOLS, 1):
        try:
            bars = load_1h(sym)
            sigs = detect_signals(sym, bars)
            raw_short = [s for s in sigs if s.side == SIDE]
            hold2 = [s for s in raw_short if s.confirmation == CONFIRMATION]
            kept = [s for s in hold2 if passes_filter(s, FILTER)]
            for sig in kept:
                out = simulate(sig, bars, RR, HOLD_H)
                rows.append({
                    "symbol": sym,
                    "signal_t": sig.signal_t,
                    "entry": sig.entry,
                    "stop": sig.stop,
                    "risk_pct": sig.risk_pct,
                    "sr_level": sig.sr_level,
                    "trend_sep_atr": sig.trend_sep_atr,
                    "prior_touch_episodes": sig.prior_touch_episodes,
                    **out,
                })
            coverage[sym] = {
                "bars": len(bars),
                "all_signals": len(sigs),
                "raw_short": len(raw_short),
                "hold2_short": len(hold2),
                "frozen_kept": len(kept),
            }
            print(
                f"[{n}/{len(SYMBOLS)}] {sym}: short={len(raw_short)} hold2={len(hold2)} kept={len(kept)}",
                flush=True,
            )
        except Exception as exc:
            errors.append({"symbol": sym, "error": repr(exc)})
            print(f"ERROR {sym}: {exc!r}", flush=True)

    pre = [r for r in rows if r["signal_t"] < CUTOFF_MS]
    post = [r for r in rows if r["signal_t"] >= CUTOFF_MS]
    full = metrics(rows)
    mpre = metrics(pre)
    mpost = metrics(post)

    # Pre-registered before results. Do not edit after observing this run.
    passed = (
        not errors
        and full["trades"] >= 100
        and (full["pf"] or 0) > 1.10
        and (full["avg_r"] if full["avg_r"] is not None else -999) > 0
        and mpre["trades"] >= 30
        and mpost["trades"] >= 30
        and (mpre["avg_r"] if mpre["avg_r"] is not None else -999) > 0
        and (mpost["avg_r"] if mpost["avg_r"] is not None else -999) > 0
        and (mpre["pf"] or 0) > 1.05
        and (mpost["pf"] or 0) > 1.05
    )

    report = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "strategy": "Strategy 3 S/R Rejection Continuation Frozen v1",
        "research_only": True,
        "order_placement": False,
        "frozen": True,
        "validation_type": "symbol_disjoint_one_shot_replication",
        "candidate": {
            "side": SIDE,
            "confirmation": CONFIRMATION,
            "filter": FILTER,
            "trend_sep_atr_min": 0.50,
            "entry": "next 1h open after HOLD2 confirmation",
            "stop": "recent rejection/swing high + 0.10 ATR buffer",
            "rr": RR,
            "hold_h": HOLD_H,
        },
        "symbols": list(SYMBOLS),
        "coverage": coverage,
        "errors": errors,
        "metrics": {
            "full": full,
            "pre_2024_07": mpre,
            "post_2024_07": mpost,
        },
        "pass_rule": {
            "trades_full_min": 100,
            "pf_full_gt": 1.10,
            "avg_r_full_gt": 0,
            "trades_each_half_min": 30,
            "pf_each_half_gt": 1.05,
            "avg_r_each_half_gt": 0,
        },
        "passed": passed,
        "notes": [
            "Universe is disjoint from the original Strategy 4/renumbered Strategy 3 discovery basket and frozen before results.",
            "Historical dates were visible in other research, so this is not fully time-untouched validation.",
            "A failure is a failure: no parameter, filter, RR, hold-time, or pass-rule changes are permitted after viewing this run.",
            "No exchange order placement is performed.",
        ],
    }
    (OUTDIR / "summary.json").write_text(
        json.dumps(report, indent=2, sort_keys=True), encoding="utf-8"
    )
    print(
        json.dumps(
            {"errors": errors, "trades": len(rows), "passed": passed, "metrics": report["metrics"]},
            indent=2,
        ),
        flush=True,
    )
    return 0 if not errors else 2


if __name__ == "__main__":
    raise SystemExit(main())
