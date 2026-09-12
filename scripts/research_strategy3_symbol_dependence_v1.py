#!/usr/bin/env python3
"""Strategy 3 symbol-dependence / regime diagnostic v1.

Research only. No order placement.

Question
--------
Why did the frozen Strategy 3 core replicate strongly on one disjoint basket but
collapse to ~0 expectancy on the third basket?

The entry/exit mechanics are NOT retuned here. We keep the already-frozen core:
SHORT + HOLD2 + STRICT_TREND, next 1h open, structural stop +0.10 ATR,
2R target, 24h max hold.

This lab pools three already-viewed, mutually disjoint 20-symbol baskets and performs
only diagnostics / small pre-specified filter probes. Results are exploratory and are
NOT an independent validation. Any filter that looks useful must be frozen and tested
on future/untouched symbols or forward data.
"""
from __future__ import annotations

import json
import math
import statistics
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List

from scripts.research_strategy4_sr_rejection_continuation_v1 import (
    load_1h, detect_signals, passes_filter, simulate
)

OUTDIR = Path("backtest_results/strategy3_symbol_dependence_v1")
SIDE = "SHORT"
CONFIRMATION = "HOLD2"
FILTER = "STRICT_TREND"
RR = 2.0
HOLD_H = 24
CUTOFF_MS = int(datetime(2024, 7, 1, tzinfo=timezone.utc).timestamp() * 1000)

BASKETS = {
    # Original 20-symbol development basket. Already viewed; diagnostic only.
    "DEV20": (
        "BTCUSDT","ETHUSDT","BNBUSDT","SOLUSDT","XRPUSDT","DOGEUSDT",
        "ADAUSDT","LINKUSDT","AVAXUSDT","LTCUSDT","DOTUSDT","BCHUSDT",
        "ATOMUSDT","UNIUSDT","FILUSDT","ETCUSDT","XLMUSDT","AAVEUSDT",
        "NEARUSDT","TRXUSDT",
    ),
    # First symbol-disjoint frozen basket, previously passed.
    "FROZEN20_A": (
        "ALGOUSDT","SANDUSDT","MANAUSDT","THETAUSDT","XTZUSDT","EOSUSDT",
        "RUNEUSDT","CRVUSDT","SUSHIUSDT","SNXUSDT","KAVAUSDT","CHZUSDT",
        "1INCHUSDT","ZECUSDT","DASHUSDT","COMPUSDT","MKRUSDT","YFIUSDT",
        "KSMUSDT","ENJUSDT",
    ),
    # Third symbol-disjoint basket, previously failed.
    "FROZEN20_B": (
        "IOTAUSDT","NEOUSDT","QTUMUSDT","IOSTUSDT","KNCUSDT","ZILUSDT",
        "BATUSDT","RSRUSDT","COTIUSDT","STORJUSDT","LRCUSDT","CELOUSDT",
        "EGLDUSDT","FLOWUSDT","ROSEUSDT","GALAUSDT","DYDXUSDT","ENSUSDT",
        "ICPUSDT","GRTUSDT",
    ),
}

# Small, pre-specified diagnostics. CONTROL is the frozen rule. These are not promoted
# merely because they look good in this already-viewed dataset.
PROBES = (
    "CONTROL",
    "TREND_GE_075",
    "TREND_GE_100",
    "TREND_GE_125",
    "FRESH_SR_LE1",
    "VOL_GE_125",
    "VOL_GE_150",
    "BODY_GE_040",
    "RISK_LE_015",
    "RISK_LE_020",
    "TREND100_FRESH",
    "TREND100_VOL125",
    "FRESH_VOL125",
    "TREND100_FRESH_VOL125",
)


def trade_metrics(rows: List[dict]) -> dict:
    xs = sorted(rows, key=lambda r: (r["signal_t"], r["symbol"]))
    rs = [float(r["net_r"]) for r in xs]
    if not rs:
        return {"trades": 0, "avg_r": None, "pf": None, "sum_r": 0.0,
                "max_dd_r": 0.0, "win_rate": None, "max_losing_streak": 0}
    gp = sum(x for x in rs if x > 0)
    gl = -sum(x for x in rs if x < 0)
    eq = peak = dd = 0.0
    streak = worst = 0
    for r in rs:
        eq += r
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
        if r <= 0:
            streak += 1
            worst = max(worst, streak)
        else:
            streak = 0
    return {
        "trades": len(rs),
        "avg_r": statistics.mean(rs),
        "median_r": statistics.median(rs),
        "pf": gp / gl if gl > 0 else None,
        "sum_r": sum(rs),
        "max_dd_r": dd,
        "win_rate": sum(r > 0 for r in rs) / len(rs),
        "max_losing_streak": worst,
    }


def median_or_none(xs):
    xs = [x for x in xs if x is not None and math.isfinite(x)]
    return statistics.median(xs) if xs else None


def symbol_market_features(bars) -> dict:
    # Entire historical window is used for diagnostic classification only; therefore
    # these features are NOT eligible for live filtering until independently frozen.
    qvs = [float(b.qv) for b in bars if b.qv and b.qv > 0]
    rng = [float((b.h - b.l) / b.c) for b in bars if b.c and b.c > 0 and b.h >= b.l]
    absret = []
    for i in range(1, len(bars)):
        if bars[i-1].c > 0 and bars[i].c > 0:
            absret.append(abs(math.log(bars[i].c / bars[i-1].c)))
    return {
        "median_quote_volume_1h": median_or_none(qvs),
        "median_range_pct_1h": median_or_none(rng),
        "median_abs_logret_1h": median_or_none(absret),
        "bars": len(bars),
    }


def passes_probe(r: dict, probe: str) -> bool:
    if probe == "CONTROL": return True
    if probe == "TREND_GE_075": return r["trend_sep_atr"] >= 0.75
    if probe == "TREND_GE_100": return r["trend_sep_atr"] >= 1.00
    if probe == "TREND_GE_125": return r["trend_sep_atr"] >= 1.25
    if probe == "FRESH_SR_LE1": return r["prior_touch_episodes"] <= 1
    if probe == "VOL_GE_125": return r["volume_ratio"] >= 1.25
    if probe == "VOL_GE_150": return r["volume_ratio"] >= 1.50
    if probe == "BODY_GE_040": return r["rejection_body_frac"] >= 0.40
    if probe == "RISK_LE_015": return r["risk_pct"] <= 0.015
    if probe == "RISK_LE_020": return r["risk_pct"] <= 0.020
    if probe == "TREND100_FRESH": return r["trend_sep_atr"] >= 1.00 and r["prior_touch_episodes"] <= 1
    if probe == "TREND100_VOL125": return r["trend_sep_atr"] >= 1.00 and r["volume_ratio"] >= 1.25
    if probe == "FRESH_VOL125": return r["prior_touch_episodes"] <= 1 and r["volume_ratio"] >= 1.25
    if probe == "TREND100_FRESH_VOL125": return r["trend_sep_atr"] >= 1.00 and r["prior_touch_episodes"] <= 1 and r["volume_ratio"] >= 1.25
    raise ValueError(probe)


def symbol_concentration(rows: List[dict]) -> dict:
    by = defaultdict(list)
    for r in rows:
        by[r["symbol"]].append(r)
    stats = []
    for sym, rs in by.items():
        m = trade_metrics(rs)
        stats.append({"symbol": sym, **m})
    stats.sort(key=lambda x: x["sum_r"], reverse=True)
    total = sum(x["sum_r"] for x in stats)
    pos_total = sum(max(0.0, x["sum_r"]) for x in stats)
    top5 = sum(x["sum_r"] for x in stats[:5])
    top5_pos = sum(max(0.0, x["sum_r"]) for x in stats[:5])
    return {
        "symbols": stats,
        "profitable_symbols": sum(x["avg_r"] is not None and x["avg_r"] > 0 for x in stats),
        "symbol_count": len(stats),
        "top5_sum_r": top5,
        "top5_share_of_positive_sum_r": (top5_pos / pos_total) if pos_total > 0 else None,
        "total_sum_r": total,
    }


def main() -> int:
    OUTDIR.mkdir(parents=True, exist_ok=True)
    rows = []
    errors = []
    coverage = {}
    market_features = {}

    for basket, symbols in BASKETS.items():
        for n, sym in enumerate(symbols, 1):
            try:
                bars = load_1h(sym)
                sigs = detect_signals(sym, bars)
                kept = [s for s in sigs if s.side == SIDE and s.confirmation == CONFIRMATION and passes_filter(s, FILTER)]
                market_features[sym] = {"basket": basket, **symbol_market_features(bars)}
                for s in kept:
                    sim = simulate(s, bars, RR, HOLD_H)
                    rows.append({
                        "basket": basket,
                        "symbol": sym,
                        "signal_t": s.signal_t,
                        "net_r": sim["net_r"],
                        "risk_pct": s.risk_pct,
                        "sr_age_days": s.sr_age_days,
                        "prior_touch_episodes": s.prior_touch_episodes,
                        "rejection_body_frac": s.rejection_body_frac,
                        "rejection_close_pos": s.rejection_close_pos,
                        "volume_ratio": s.volume_ratio,
                        "trend_sep_atr": s.trend_sep_atr,
                    })
                coverage[sym] = {"basket": basket, "bars": len(bars), "frozen_signals": len(kept)}
                print(f"{basket} [{n}/{len(symbols)}] {sym}: {len(kept)}", flush=True)
            except Exception as exc:
                errors.append({"basket": basket, "symbol": sym, "error": repr(exc)})
                print(f"ERROR {basket} {sym}: {exc!r}", flush=True)

    results = {}
    robust_candidates = []
    for probe in PROBES:
        pr = [r for r in rows if passes_probe(r, probe)]
        basket_metrics = {b: trade_metrics([r for r in pr if r["basket"] == b]) for b in BASKETS}
        pooled = trade_metrics(pr)
        pre = trade_metrics([r for r in pr if r["signal_t"] < CUTOFF_MS])
        post = trade_metrics([r for r in pr if r["signal_t"] >= CUTOFF_MS])
        results[probe] = {
            "pooled": pooled,
            "by_basket": basket_metrics,
            "pre_2024_07": pre,
            "post_2024_07": post,
        }
        # Research shortlist gate written before looking at this run. Because every
        # basket is already viewed, passing this only means "worth a new frozen test".
        enough = all((basket_metrics[b]["trades"] or 0) >= 50 for b in BASKETS)
        all_pos = all((basket_metrics[b]["avg_r"] or -999) > 0 for b in BASKETS)
        each_pf = all((basket_metrics[b]["pf"] or 0) > 1.02 for b in BASKETS)
        temporal = (pre["trades"] >= 60 and post["trades"] >= 60 and
                    (pre["avg_r"] or -999) > 0 and (post["avg_r"] or -999) > 0)
        if probe != "CONTROL" and enough and all_pos and each_pf and temporal and (pooled["pf"] or 0) >= 1.08:
            robust_candidates.append({"probe": probe, "metrics": results[probe]})

    basket_diag = {}
    for b in BASKETS:
        br = [r for r in rows if r["basket"] == b]
        basket_diag[b] = {
            "metrics": trade_metrics(br),
            "concentration": symbol_concentration(br),
            "feature_medians": {
                "trend_sep_atr": median_or_none([r["trend_sep_atr"] for r in br]),
                "volume_ratio": median_or_none([r["volume_ratio"] for r in br]),
                "prior_touch_episodes": median_or_none([float(r["prior_touch_episodes"]) for r in br]),
                "rejection_body_frac": median_or_none([r["rejection_body_frac"] for r in br]),
                "risk_pct": median_or_none([r["risk_pct"] for r in br]),
            },
        }

    report = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "strategy": "Strategy 3 Symbol Dependence Diagnostic v1",
        "research_only": True,
        "order_placement": False,
        "exploratory": True,
        "core_frozen_rule": "SHORT + HOLD2 + STRICT_TREND; next 1h open; structural stop +0.10 ATR; 2R; 24h",
        "baskets": {k: list(v) for k, v in BASKETS.items()},
        "coverage": coverage,
        "errors": errors,
        "market_features": market_features,
        "basket_diagnostics": basket_diag,
        "probe_results": results,
        "robust_candidate_gate": {
            "each_basket_trades_min": 50,
            "each_basket_avg_r_gt": 0,
            "each_basket_pf_gt": 1.02,
            "pre_and_post_trades_min": 60,
            "pre_and_post_avg_r_gt": 0,
            "pooled_pf_min": 1.08,
        },
        "robust_candidates": robust_candidates,
        "notes": [
            "All three baskets and historical dates were already viewed before this diagnostic; no result here is independent validation.",
            "The purpose is to identify whether symbol dependence is concentrated in trend strength, S/R freshness, volume expansion, stop width, or a few symbols.",
            "Any promising probe must be frozen and tested on future/untouched symbols or forward data before promotion.",
            "No exchange order placement is performed.",
        ],
    }
    (OUTDIR / "summary.json").write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    (OUTDIR / "trades.json").write_text(json.dumps(rows, separators=(",", ":")), encoding="utf-8")
    print(json.dumps({
        "errors": errors,
        "core_by_basket": {b: basket_diag[b]["metrics"] for b in BASKETS},
        "robust_candidates": [x["probe"] for x in robust_candidates],
    }, indent=2), flush=True)
    return 0 if not errors else 2

if __name__ == "__main__":
    raise SystemExit(main())
