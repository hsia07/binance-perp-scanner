#!/usr/bin/env python3
"""Causal forward shadow scanner for frozen Candidate A + v3.7 Regime Score v1.

NO ORDER PLACEMENT. Uses only fully closed Binance 15m/1h bars for signal/context
features. The live operational rule requires completed-1h confirmation to be known
by the retest candle; this is intentionally stricter/causal than the historical
helper that searched the full 24-bar post-BOS window before evaluating retests.
"""
from __future__ import annotations

import csv
import json
import math
import statistics
import time
from dataclasses import asdict
from pathlib import Path
from typing import Optional

import requests

from scripts.backtest_structure_confluence_v2 import (
    INTERVAL_MS, DAY_MS, Bar, Setup, atr14, pivots, recent_index, rolling_sum,
    overlaps, bearish_fvgs, bearish_rejection, completed_1h_confirm,
    four_hour_background_ok, current_universe, fetch_15m,
)
from scripts.analyze_regime_autopsy_v3_6 import (
    HOUR_MS, Series, fetch_1h, detect_pumps, event_concentration,
    cross_section_context,
)
from scripts.evaluate_regime_score_v3_7 import percentile_midrank, moderate_transform, risk_tier

TOP_N = 80
MIN_CURRENT_QV = 10_000_000.0
MIN_EVENT_QV = 5_000_000.0
PUMP_THRESHOLD = 0.15
LOOKBACK_15M_DAYS = 7
REGIME_LOOKBACK_DAYS = 32
REGIME_HISTORY_DAYS = 180
MIN_SCORE_HISTORY = 20
V37_HISTORY = Path("backtest_results/structure_v3_7/candidate_trades_v37.csv")
OUT = Path("artifacts/forward_candidate_a_shadow.json")


def _is_closed_15m(b: Bar, now_ms: int) -> bool:
    return b.t + INTERVAL_MS <= now_ms


def causal_latest_short(symbol: str, all_bars: list[Bar], now_ms: int) -> Optional[Setup]:
    closed = [b for b in all_bars if _is_closed_15m(b, now_ms)]
    futureish = [b for b in all_bars if not _is_closed_15m(b, now_ms)]
    if len(closed) < 300 or not futureish:
        return None
    current = min(futureish, key=lambda b: b.t)
    if current.t != closed[-1].t + INTERVAL_MS:
        return None

    atr = atr14(closed)
    ph, pl = pivots(closed)
    qv24 = rolling_sum([b.qv for b in closed], 96)
    last_j = len(closed) - 1

    # A valid new signal must have its first causally-actionable retest on the most
    # recently closed bar, because the historical entry convention is next-bar open.
    for i in range(max(100, last_j - 80), max(100, last_j - 2) + 1):
        if i >= len(closed) or atr[i] is None or atr[i] <= 0 or not ph[i]:
            continue
        base = min(b.l for b in closed[i - 96:i])
        event_ret = closed[i].h / base - 1 if base > 0 else 0.0
        if event_ret < PUMP_THRESHOLD or qv24[i] < MIN_EVENT_QV:
            continue
        neck_i = recent_index(pl, max(5, i - 32), i - 3)
        if neck_i is None:
            continue
        neckline = closed[neck_i].l
        double = any(
            ph[k] and abs(closed[k].h - closed[i].h) <= max(.015 * closed[i].h, 1.25 * atr[i])
            for k in range(max(5, i - 32), i - 3)
        )
        bos_i = next(
            (j for j in range(i + 3, min(last_j, i + 35) + 1) if closed[j].c < neckline),
            None,
        )
        if bos_i is None:
            continue
        if not four_hour_background_ok(closed, bos_i, "SHORT"):
            continue
        breakdown = min(b.l for b in closed[i:bos_i + 1])
        rng = closed[i].h - breakdown
        if rng <= 0:
            continue
        fib_lo, fib_hi = breakdown + .50 * rng, breakdown + .786 * rng
        fvgs = bearish_fvgs(closed, max(i - 2, bos_i - 20), min(last_j, bos_i + 1))

        first_actionable = None
        first_flags = None
        first_retest = None
        for j in range(bos_i + 1, min(last_j, bos_i + 24) + 1):
            a = atr[j]
            if not a or closed[j].c > closed[i].h:
                break
            flags = {
                "fib": overlaps(closed[j].l, closed[j].h, fib_lo, fib_hi),
                "neckline": closed[j].h >= neckline - .30 * a and closed[j].l <= neckline + .30 * a,
                "fvg": any(overlaps(closed[j].l, closed[j].h, z0, z1) for z0, z1 in fvgs),
                "double": double,
            }
            # CRITICAL live-causality fix: the 1h confirmation must already have
            # closed by this retest candle. No future bars can validate this entry.
            oneh_known = completed_1h_confirm(closed, bos_i, j, neckline, "SHORT")
            if oneh_known and sum(bool(v) for v in flags.values()) >= 2 and bearish_rejection(closed[j]):
                first_actionable = j
                first_flags = flags
                first_retest = max(b.h for b in closed[bos_i + 1:j + 1])
                break
        if first_actionable != last_j or first_flags is None or first_retest is None:
            continue

        entry = current.o
        a = atr[last_j] or atr[max(0, last_j - 1)]
        if not a or entry <= 0:
            continue
        stop = first_retest + max(.15 * a, .0015 * entry)
        if stop <= entry:
            continue
        risk = stop - entry
        target = breakdown
        reward = entry - target
        if risk <= 0 or reward <= 0:
            continue
        rr = reward / risk
        risk_pct = risk / entry
        if not (0.01 <= risk_pct <= 0.03) or rr < 1.5:
            continue
        names = [k for k, v in first_flags.items() if v]
        return Setup(
            symbol, "SHORT", closed[i].t, closed[bos_i].t, current.t,
            entry, stop, target, risk_pct, rr, "+".join(names),
            bool(first_flags["double"]), bool(first_flags["fib"]),
            bool(first_flags["neckline"]), bool(first_flags["fvg"]),
            True, True, event_ret, qv24[i], closed[i].h, neckline,
            breakdown, first_retest,
        )
    return None


def load_v37_history() -> list[dict]:
    if not V37_HISTORY.exists():
        raise RuntimeError(f"missing frozen v3.7 history: {V37_HISTORY}")
    with V37_HISTORY.open(newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def regime_context(session: requests.Session, symbols: list[str], entry_t: int) -> dict:
    # 32 days supplies 30d liquidity normalization and all 14d resolved pump events.
    start_ms = entry_t - REGIME_LOOKBACK_DAYS * DAY_MS
    wanted = list(dict.fromkeys(symbols + ["BTCUSDT", "ETHUSDT"]))
    series_by_symbol = {}
    pump_events = []
    errors = []
    for sym in wanted:
        try:
            bars = fetch_1h(session, sym, start_ms, entry_t)
            if len(bars) < 24:
                continue
            series_by_symbol[sym] = Series(bars)
            pump_events.extend(detect_pumps(sym, bars))
        except Exception as exc:
            errors.append({"symbol": sym, "error": type(exc).__name__})
    if len(series_by_symbol) < max(20, int(.70 * len(wanted))):
        raise RuntimeError(f"insufficient regime market coverage: {len(series_by_symbol)}/{len(wanted)}")
    context = cross_section_context(series_by_symbol, entry_t)
    resolved = [
        e for e in pump_events
        if entry_t - 14 * DAY_MS < int(e["resolution_t"]) < entry_t
    ]
    context.update(event_concentration(resolved))
    context["regime_symbol_coverage_n"] = len(series_by_symbol)
    context["regime_symbol_requested_n"] = len(wanted)
    context["regime_fetch_error_n"] = len(errors)
    return context


def score_v37(context: dict, entry_t: int, history_rows: list[dict]) -> dict:
    feature_defs = {
        "pump_reversal_rate_14d": "high",
        "median_pump_return_14d": "high",
        "dispersion_24h": "high",
        "dispersion_7d": "high",
        "breadth_24h_pos": "high",
        "breadth_24h_gt3": "high",
        "median_quotevol_ratio_24h_to_30d": "moderate",
    }
    cutoff = entry_t - REGIME_HISTORY_DAYS * DAY_MS
    prior = []
    for r in history_rows:
        try:
            t = int(float(r.get("entry_t", 0)))
        except (TypeError, ValueError):
            continue
        if cutoff <= t < entry_t:
            prior.append(r)
    norms = {}
    ready = len(prior) >= MIN_SCORE_HISTORY
    for field, direction in feature_defs.items():
        try:
            value = float(context[field])
        except (KeyError, TypeError, ValueError):
            ready = False
            norms[field] = None
            continue
        hist = []
        for r in prior:
            try:
                v = float(r.get(field, ""))
            except (TypeError, ValueError):
                continue
            if math.isfinite(v):
                hist.append(v)
        if len(hist) < MIN_SCORE_HISTORY or not math.isfinite(value):
            ready = False
            norms[field] = None
            continue
        p = percentile_midrank(value, hist)
        norms[field] = moderate_transform(p) if direction == "moderate" else p

    score = None
    components = {}
    if ready:
        components["pump_quality"] = .60 * norms["pump_reversal_rate_14d"] + .40 * norms["median_pump_return_14d"]
        components["dispersion"] = .50 * norms["dispersion_24h"] + .50 * norms["dispersion_7d"]
        components["breadth"] = .60 * norms["breadth_24h_pos"] + .40 * norms["breadth_24h_gt3"]
        components["volume"] = norms["median_quotevol_ratio_24h_to_30d"]
        score = .40 * components["pump_quality"] + .30 * components["dispersion"] + .20 * components["breadth"] + .10 * components["volume"]
    weight, tier = risk_tier(score, ready)
    return {
        "history_n": len(prior), "ready": ready, "score": score,
        "tier": tier, "risk_weight_r": weight, "components": components,
        "normalized": norms,
    }


def main() -> int:
    now_ms = int(time.time() * 1000)
    sess = requests.Session()
    sess.headers.update({"User-Agent": "candidate-a-forward-shadow-v1"})
    symbols = current_universe(sess, TOP_N, MIN_CURRENT_QV)
    history = load_v37_history()
    candidates = []
    errors = []
    start_ms = now_ms - LOOKBACK_15M_DAYS * DAY_MS

    for n, sym in enumerate(symbols, 1):
        try:
            bars = fetch_15m(sess, sym, start_ms, now_ms)
            setup = causal_latest_short(sym, bars, now_ms)
            if setup is not None:
                candidates.append(setup)
        except Exception as exc:
            errors.append({"symbol": sym, "error": type(exc).__name__})
        if n % 10 == 0:
            print(f"shadow_scan {n}/{len(symbols)} candidates={len(candidates)} errors={len(errors)}", flush=True)

    output_candidates = []
    for setup in candidates:
        context = regime_context(sess, symbols, setup.entry_t)
        score = score_v37(context, setup.entry_t, history)
        output_candidates.append({
            "setup": asdict(setup),
            "regime_context": context,
            "v37": score,
        })

    report = {
        "mode": "SHADOW_NO_ORDER_PLACEMENT",
        "generated_at_ms": int(time.time() * 1000),
        "scan_reference_ms": now_ms,
        "universe_n": len(symbols),
        "candidate_n": len(output_candidates),
        "candidates": output_candidates,
        "symbol_errors": errors,
        "frozen_candidate_filters": {
            "side": "SHORT", "pump_threshold": PUMP_THRESHOLD,
            "min_current_quote_volume": MIN_CURRENT_QV,
            "min_event_quote_volume": MIN_EVENT_QV,
            "risk_pct_min": .01, "risk_pct_max": .03, "rr_min": 1.5,
        },
        "causal_integrity": {
            "only_closed_15m_used_for_confirmation": True,
            "entry_is_current_15m_open_after_latest_closed_retest": True,
            "one_hour_confirmation_must_exist_by_retest": True,
            "historical_rule_delta_requires_audit": True,
        },
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    print(json.dumps({k: report[k] for k in ("mode", "universe_n", "candidate_n", "causal_integrity")}, indent=2), flush=True)
    if output_candidates:
        print(json.dumps(output_candidates, indent=2, sort_keys=True), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
