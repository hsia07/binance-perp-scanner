#!/usr/bin/env python3
"""Structure Confluence v3.2 robustness + re-entry research.

Research-only. No exchange order path.

Frozen primary candidate (chosen before this run):
  SHORT-only frozen v2 setup -> baseline structural stop -> entry/stop distance 1%-3%
  -> STATIC structural target, RR >= 1.5.

This run is intended to test robustness, not to tune the primary rule. It reports:
- up to ~3 years of history with calendar-year slices;
- the older-history segment separately from the already-studied recent 365d;
- fee/slippage stress at 0.10/0.15/0.20/0.30% round-trip friction proxy;
- bootstrap CI for mean R;
- two PRE-SPECIFIED exploratory one-shot re-entry variants after an original SL.

Re-entry variants are exploratory and must NOT be promoted from this same run merely
because one looks best. They require a later frozen validation run.

Known universe limitation: symbols are selected from today's currently trading/liquid
Binance USD-M perpetual universe. onboardDate is respected, but delisted historical
contracts are unavailable from current exchangeInfo, so survivorship bias is reduced
only partially, not eliminated.
"""
from __future__ import annotations

import argparse
import csv
import json
import random
import statistics
import time
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import requests

from backtest_structure_confluence_v2 import (
    DAY_MS, Bar, Setup, atr14, bearish_rejection, detect_setups, fetch_15m,
    get_json, index_by_time, simulate,
)


def safe_div(a, b, default=0.0):
    return a / b if b else default


def iso(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).isoformat()


def current_universe_meta(session, top_n: int, min_qv: float) -> List[dict]:
    info = get_json(session, "/fapi/v1/exchangeInfo")
    tick = get_json(session, "/fapi/v1/ticker/24hr")
    qv = {x["symbol"]: float(x.get("quoteVolume") or 0.0) for x in tick}
    rows = []
    for s in info.get("symbols", []):
        if s.get("status") != "TRADING" or s.get("contractType") != "PERPETUAL" or s.get("quoteAsset") != "USDT":
            continue
        if s.get("underlyingType") and s.get("underlyingType") not in {"COIN", "CRYPTO", "OTHER"}:
            continue
        sym = s["symbol"]
        if qv.get(sym, 0.0) < min_qv:
            continue
        rows.append({
            "symbol": sym,
            "current_quote_volume": qv[sym],
            "onboard_date": int(s.get("onboardDate") or 0),
        })
    rows.sort(key=lambda x: x["current_quote_volume"], reverse=True)
    return rows[:top_n]


def metric_rows(rows: List[dict], key: str = "net_r") -> dict:
    if not rows:
        return {"trades": 0}
    rs = [float(x[key]) for x in rows]
    wins = [r for r in rs if r > 0]
    losses = [r for r in rs if r <= 0]
    eq = peak = dd = 0.0
    streak = max_streak = 0
    for r in rs:
        eq += r
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
        if r <= 0:
            streak += 1
            max_streak = max(max_streak, streak)
        else:
            streak = 0
    gp, gl = sum(wins), abs(sum(losses))
    return {
        "trades": len(rs),
        "win_rate": len(wins) / len(rs),
        "avg_r": statistics.mean(rs),
        "median_r": statistics.median(rs),
        "sum_r": sum(rs),
        "pf": gp / gl if gl else None,
        "max_dd_r": dd,
        "max_losing_streak": max_streak,
    }


def bootstrap_mean_ci(rs: List[float], iterations: int = 5000, seed: int = 32026) -> dict:
    if not rs:
        return {"n": 0}
    rng = random.Random(seed)
    n = len(rs)
    means = []
    for _ in range(iterations):
        means.append(sum(rs[rng.randrange(n)] for _ in range(n)) / n)
    means.sort()
    def q(p: float):
        i = min(len(means) - 1, max(0, int(round((len(means) - 1) * p))))
        return means[i]
    return {"n": n, "iterations": iterations, "mean": statistics.mean(rs), "p2_5": q(.025), "p50": q(.50), "p97_5": q(.975)}


def frozen_candidate(s: Setup) -> bool:
    return s.side == "SHORT" and 0.01 <= s.risk_pct <= 0.03 and s.target_rr >= 1.5


def first_stop_index(s: Setup, bars: List[Bar]) -> Optional[int]:
    idx = index_by_time(bars)
    ei = idx.get(s.entry_t)
    if ei is None:
        return None
    end = min(len(bars) - 1, ei + 96)
    for j in range(ei, end + 1):
        b = bars[j]
        if b.h >= s.stop:
            return j
        if b.l <= s.structural_target:
            return None
    return None


def make_reentry(s: Setup, bars: List[Bar], variant: str) -> Optional[dict]:
    """One-shot deterministic re-entry after original stop.

    Variant reclaim_bos:
      within 8h after stop, require close back below original stop AND below the prior
      3-bar low (bearish micro-BOS), with bearish candle/rejection. Enter next-bar open.

    Variant reclaim_bos_retest:
      after that BOS, require a later retest of the broken micro level within 2h and a
      bearish rejection; enter next-bar open.

    For both: stop = highest high since original stop through trigger + 0.15 ATR buffer;
    target remains the original structural target; new stop distance must be 1%-3%; RR>=1.5.
    """
    stop_i = first_stop_index(s, bars)
    if stop_i is None:
        return None
    atr = atr14(bars)
    watch_end = min(len(bars) - 2, stop_i + 32)
    bos_i = None
    bos_level = None
    for j in range(stop_i + 1, watch_end + 1):
        if j < 3:
            continue
        prior_low = min(x.l for x in bars[j-3:j])
        b = bars[j]
        bearish = b.c < b.o or bearish_rejection(b)
        if b.c < s.stop and b.c < prior_low and bearish:
            bos_i = j
            bos_level = prior_low
            break
    if bos_i is None:
        return None

    if variant == "reclaim_bos":
        trigger_i = bos_i
    elif variant == "reclaim_bos_retest":
        trigger_i = None
        for j in range(bos_i + 1, min(watch_end, bos_i + 8) + 1):
            a = atr[j] or atr[j - 1]
            if not a:
                continue
            b = bars[j]
            touched = b.h >= bos_level - .30 * a and b.l <= bos_level + .30 * a
            if touched and bearish_rejection(b) and b.c < bos_level:
                trigger_i = j
                break
        if trigger_i is None:
            return None
    else:
        raise ValueError(variant)

    entry_i = trigger_i + 1
    if entry_i >= len(bars):
        return None
    entry = bars[entry_i].o
    a = atr[entry_i] or atr[max(0, entry_i - 1)]
    if not a or entry <= 0:
        return None
    swing_high = max(x.h for x in bars[stop_i:trigger_i + 1])
    stop = swing_high + max(.15 * a, .0015 * entry)
    target = s.structural_target
    risk = stop - entry
    reward = entry - target
    if risk <= 0 or reward <= 0:
        return None
    risk_pct = risk / entry
    rr = reward / risk
    if not (0.01 <= risk_pct <= 0.03) or rr < 1.5:
        return None
    return {
        "symbol": s.symbol,
        "variant": variant,
        "original_entry_t": s.entry_t,
        "entry_i": entry_i,
        "entry_t": bars[entry_i].t,
        "entry": entry,
        "stop": stop,
        "target": target,
        "risk_pct": risk_pct,
        "target_rr": rr,
        "original_stop_i": stop_i,
        "trigger_i": trigger_i,
    }


def simulate_reentry(r: dict, bars: List[Bar], cost_rate: float) -> dict:
    ei = r["entry_i"]
    entry, stop, target = r["entry"], r["stop"], r["target"]
    risk = stop - entry
    end = min(len(bars) - 1, ei + 96)
    gross = None
    outcome = "TIME"
    for j in range(ei, end + 1):
        b = bars[j]
        if b.h >= stop:
            gross = -1.0
            outcome = "SL"
            break
        if b.l <= target:
            gross = r["target_rr"]
            outcome = "TP"
            break
    if gross is None:
        gross = (entry - bars[end].c) / risk
    net = gross - cost_rate * entry / risk
    out = dict(r)
    out.update({"gross_r": gross, "net_r": net, "outcome": outcome})
    return out


def year_of(ms: int) -> str:
    return str(datetime.fromtimestamp(ms / 1000, tz=timezone.utc).year)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=1095)
    ap.add_argument("--top-symbols", type=int, default=80)
    ap.add_argument("--min-current-quote-volume", type=float, default=10_000_000)
    ap.add_argument("--min-event-quote-volume", type=float, default=5_000_000)
    ap.add_argument("--pump-threshold", type=float, default=.15)
    ap.add_argument("--dump-threshold", type=float, default=.15)
    ap.add_argument("--cost-rate", type=float, default=.001)
    ap.add_argument("--output-dir", default="backtest_results/structure_v3_2")
    args = ap.parse_args()

    outdir = Path(args.output_dir)
    outdir.mkdir(parents=True, exist_ok=True)
    sess = requests.Session()
    sess.headers.update({"User-Agent": "structure-v3.2-frozen-robustness"})
    end_ms = int(time.time() * 1000)
    start_ms = end_ms - args.days * DAY_MS
    recent_cut = end_ms - 365 * DAY_MS

    universe = current_universe_meta(sess, args.top_symbols, args.min_current_quote_volume)
    candidate_rows: List[dict] = []
    reentry_rows: List[dict] = []
    errors = []
    total_bars = 0

    costs = [.001, .0015, .002, .003]

    for n, meta in enumerate(universe, 1):
        sym = meta["symbol"]
        try:
            bars = fetch_15m(sess, sym, max(start_ms, meta["onboard_date"] or start_ms), end_ms)
            total_bars += len(bars)
            setups = [s for s in detect_setups(sym, bars, args.pump_threshold, args.dump_threshold, args.min_event_quote_volume) if frozen_candidate(s)]
            for s in setups:
                base = simulate(s, bars, "STATIC", args.cost_rate)
                if base is None:
                    continue
                row = asdict(base)
                row.update({
                    "risk_pct": s.risk_pct,
                    "year": year_of(s.entry_t),
                    "segment": "recent_365d" if s.entry_t >= recent_cut else "older_history",
                })
                candidate_rows.append(row)

                if base.outcome == "SL":
                    for variant in ("reclaim_bos", "reclaim_bos_retest"):
                        rr = make_reentry(s, bars, variant)
                        if rr is not None:
                            reentry_rows.append(simulate_reentry(rr, bars, args.cost_rate))
            print(f"[{n}/{len(universe)}] {sym}: bars={len(bars)} frozen={len(setups)}", flush=True)
        except Exception as e:
            errors.append({"symbol": sym, "error": repr(e)})
            print(f"ERROR {sym}: {e!r}", flush=True)

    candidate_rows.sort(key=lambda x: x["entry_t"])
    reentry_rows.sort(key=lambda x: (x["original_entry_t"], x["variant"]))

    summary = {
        "meta": {
            **vars(args),
            "generated_at_utc": datetime.now(timezone.utc).isoformat(),
            "start_utc": iso(start_ms),
            "end_utc": iso(end_ms),
            "recent_cut_utc": iso(recent_cut),
            "symbols_selected": len(universe),
            "bars_seen": total_bars,
            "universe": universe,
            "errors": errors,
            "primary_rule_frozen_before_run": True,
            "reentry_variants_exploratory": True,
            "survivorship_warning": "Today's currently-trading/liquid universe; onboardDate respected, delisted historical contracts missing.",
        },
        "frozen_candidate": {},
        "cost_stress": {},
        "reentry": {},
    }

    summary["frozen_candidate"]["full"] = metric_rows(candidate_rows)
    summary["frozen_candidate"]["older_history"] = metric_rows([x for x in candidate_rows if x["segment"] == "older_history"])
    summary["frozen_candidate"]["recent_365d"] = metric_rows([x for x in candidate_rows if x["segment"] == "recent_365d"])
    years = sorted(set(x["year"] for x in candidate_rows))
    summary["frozen_candidate"]["by_year"] = {y: metric_rows([x for x in candidate_rows if x["year"] == y]) for y in years}
    summary["frozen_candidate"]["bootstrap_avg_r"] = bootstrap_mean_ci([x["net_r"] for x in candidate_rows])

    # Cost stress re-simulates only the frozen candidate, never changes entries/stops/targets.
    # We rebuild by adjusting net R from base gross R using each row's stored entry/stop.
    for c in costs:
        xs = []
        for x in candidate_rows:
            risk = abs(x["initial_stop"] - x["entry"])
            y = dict(x)
            y["net_r"] = x["gross_r"] - (c * x["entry"] / risk if risk > 0 else 0.0)
            xs.append(y)
        summary["cost_stress"][f"{c:.4f}"] = metric_rows(xs)

    base_by_key = {(x["symbol"], x["entry_t"]): x for x in candidate_rows}
    for variant in ("reclaim_bos", "reclaim_bos_retest"):
        rs = [x for x in reentry_rows if x["variant"] == variant]
        campaigns = []
        re_by_key = {(x["symbol"], x["original_entry_t"]): x for x in rs}
        for key, b in base_by_key.items():
            total = b["net_r"]
            used = False
            if b["outcome"] == "SL" and key in re_by_key:
                total += re_by_key[key]["net_r"]
                used = True
            campaigns.append({"entry_t": b["entry_t"], "campaign_r": total, "reentry_used": used})
        summary["reentry"][variant] = {
            "reentry_trades": metric_rows(rs),
            "triggered_reentries": len(rs),
            "campaigns": metric_rows(campaigns, key="campaign_r"),
            "campaign_bootstrap_avg_r": bootstrap_mean_ci([x["campaign_r"] for x in campaigns]),
            "note": "Exploratory only; do not select the better variant from this run and call it validated.",
        }

    if candidate_rows:
        with (outdir / "candidate_trades.csv").open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(candidate_rows[0].keys()))
            w.writeheader(); w.writerows(candidate_rows)
    if reentry_rows:
        keys = sorted(set().union(*(x.keys() for x in reentry_rows)))
        with (outdir / "reentry_trades.csv").open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=keys, extrasaction="ignore")
            w.writeheader(); w.writerows(reentry_rows)

    (outdir / "summary_v32.json").write_text(json.dumps(summary, indent=2, sort_keys=True), encoding="utf-8")

    lines = [
        "# Structure Confluence v3.2 — Frozen Robustness + Re-entry Research",
        "",
        "## Frozen primary rule",
        "",
        "SHORT only; frozen v2 structure setup; baseline structural SL; entry-to-SL distance 1%-3%; STATIC structural target; RR >= 1.5.",
        "",
        "This run is a robustness test. The primary rule must not be changed based on these results.",
        "",
        "## Important interpretation",
        "",
        "- `older_history` is backward robustness evidence, not future forward validation.",
        "- `recent_365d` overlaps the period used to discover the 1%-3% clue and is not independent evidence.",
        "- Re-entry variants are exploratory and require a later frozen validation run.",
        "- Current exchangeInfo omits delisted historical contracts, so survivorship bias remains.",
        "- Research only; no order placement path exists in this script.",
        "",
        "## Summary JSON",
        "",
        "```json",
        json.dumps(summary, indent=2, sort_keys=True),
        "```",
    ]
    (outdir / "REPORT_v32.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2, sort_keys=True), flush=True)
    return 0 if candidate_rows else 2


if __name__ == "__main__":
    raise SystemExit(main())
