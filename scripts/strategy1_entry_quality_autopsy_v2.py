#!/usr/bin/env python3
"""Causal bar-level loser autopsy for the frozen Strategy-1 entry.

Research only; no order placement. The entry is unchanged:
SHORT / FAILED_RECLAIM / pump>=20% / Fib required. We use the original STATIC
structural exit so the question is entry quality, not exit optimization.

The feature/veto list is frozen in research_specs/strategy1_entry_quality_autopsy_v2.json.
All features are computed only from bars fully available before entry.
"""
from __future__ import annotations

import csv
import json
import math
import statistics
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

from scripts.backtest_structure_confluence_v2 import (
    INTERVAL_MS, atr14, fetch_15m, overlaps, simulate,
)
from scripts.backtest_structure_confluence_v3_2 import current_universe_meta
from scripts.causal_confluence_lab_v1 import build_mode_setups

OUT = Path("backtest_results/strategy1_entry_quality_autopsy_v2")
SPEC = Path("research_specs/strategy1_entry_quality_autopsy_v2.json")
REPL_START = datetime(2021, 9, 12, tzinfo=timezone.utc)
REPL_END = datetime(2023, 9, 12, tzinfo=timezone.utc)
DISC_START = datetime(2023, 9, 13, tzinfo=timezone.utc)
DISC_END = datetime(2026, 9, 12, tzinfo=timezone.utc)
WARMUP = timedelta(days=14)
FETCH_START_MS = int((REPL_START - WARMUP).timestamp() * 1000)
END_MS = int(DISC_END.timestamp() * 1000)
REPL_START_MS = int(REPL_START.timestamp() * 1000)
REPL_END_MS = int(REPL_END.timestamp() * 1000)
DISC_START_MS = int(DISC_START.timestamp() * 1000)
DISC_END_MS = int(DISC_END.timestamp() * 1000)
TOP_N = 80
MIN_CURRENT_QV = 10_000_000.0
MIN_EVENT_QV = 5_000_000.0
ENTRY_MODE = "FAILED_RECLAIM"
PUMP_MIN = .20
BASE_COST = .001
STRESS_COST = .002
FOUR_H_MS = 4 * 60 * 60 * 1000

FEATURE_NAMES = [
    "support_room_r", "liquidity_sweep_depth_atr", "bos_body_atr",
    "bos_close_below_neck_atr", "wick_body", "close_pos", "retrace_frac",
    "confirm_lag_bars", "retest_lag_bars", "fvg_width_atr",
    "fvg_displacement_atr", "fvg_age_bars", "fvg_fill_fraction",
]


def cost_r(setup, rate):
    risk = float(setup.stop) - float(setup.entry)
    return rate * float(setup.entry) / risk if risk > 0 else 0.0


def metrics(rows, key="net_r_0010"):
    xs = sorted(rows, key=lambda r: r["entry_t"])
    vals = [float(r[key]) for r in xs]
    if not vals:
        return {"trades": 0, "win_rate": None, "avg_r": None, "median_r": None,
                "pf": None, "sum_r": 0.0, "max_dd_r": 0.0, "max_losing_streak": 0}
    gp = sum(x for x in vals if x > 0)
    gl = -sum(x for x in vals if x <= 0)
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
        "win_rate": sum(x > 0 for x in vals) / len(vals),
        "avg_r": statistics.mean(vals),
        "median_r": statistics.median(vals),
        "pf": gp / gl if gl > 0 else None,
        "sum_r": sum(vals),
        "max_dd_r": dd,
        "max_losing_streak": best,
    }


def fvg_records(bars, atr, lo, hi):
    out = []
    for j in range(max(2, lo), min(len(bars)-1, hi) + 1):
        if bars[j].h < bars[j-2].l:
            lower, upper = bars[j].h, bars[j-2].l
            a = atr[j] or 0.0
            da = atr[j-1] or a or 0.0
            body = max(0.0, bars[j-1].o - bars[j-1].c)
            out.append({
                "i": j,
                "lower": lower,
                "upper": upper,
                "width_atr": (upper-lower)/a if a > 0 else None,
                "displacement_atr": body/da if da > 0 else None,
            })
    return out


def fvg_quality(bars, atr, event_i, bos_i, retest_i):
    recs = fvg_records(bars, atr, max(event_i-2, bos_i-20), bos_i+1)
    matches = [z for z in recs if overlaps(bars[retest_i].l, bars[retest_i].h, z["lower"], z["upper"])]
    if not matches:
        return {
            "fvg_width_atr": None, "fvg_displacement_atr": None,
            "fvg_age_bars": None, "fvg_first_touch": None,
            "fvg_fill_fraction": None,
        }
    z = max(matches, key=lambda x: x["i"])  # frozen rule: latest matching FVG
    touched_before = any(
        overlaps(bars[k].l, bars[k].h, z["lower"], z["upper"])
        for k in range(z["i"] + 1, retest_i)
    )
    width = z["upper"] - z["lower"]
    fill = None
    if width > 0:
        fill = max(0.0, min(1.0, (min(bars[retest_i].h, z["upper"]) - z["lower"]) / width))
    return {
        "fvg_width_atr": z["width_atr"],
        "fvg_displacement_atr": z["displacement_atr"],
        "fvg_age_bars": retest_i - z["i"],
        "fvg_first_touch": not touched_before,
        "fvg_fill_fraction": fill,
    }


def liquidity_sweep(bars, atr, signal_i):
    best = 0.0
    found = False
    lo = max(20, signal_i - 24)
    for k in range(lo, signal_i + 1):
        prior_high = max(x.h for x in bars[k-20:k])
        a = atr[k] or 0.0
        if bars[k].h > prior_high and bars[k].c < prior_high:
            found = True
            if a > 0:
                best = max(best, (bars[k].h - prior_high) / a)
    return found, best if found else None


def completed_4h_bars(bars, entry_i):
    groups = {}
    for x in bars[:entry_i]:
        key = (x.t // FOUR_H_MS) * FOUR_H_MS
        groups.setdefault(key, []).append(x)
    out = []
    for key in sorted(groups):
        xs = groups[key]
        if len(xs) != 16:
            continue
        if xs[-1].t - xs[0].t != 15 * INTERVAL_MS:
            continue
        out.append({"t": key, "h": max(x.h for x in xs), "l": min(x.l for x in xs), "c": xs[-1].c})
    return out


def support_room_r(bars, entry_i, entry, risk):
    hs = completed_4h_bars(bars, entry_i)
    if len(hs) < 7 or risk <= 0:
        return None
    lows = []
    # 2-left/2-right 4h pivot; right-side blocks are already fully closed before entry.
    for i in range(2, len(hs)-2):
        if hs[i]["l"] < min(hs[j]["l"] for j in range(i-2, i)) and hs[i]["l"] <= min(hs[j]["l"] for j in range(i+1, i+3)):
            lows.append(hs[i]["l"])
    lows = [x for x in lows[-360:] if x < entry]
    if not lows:
        return None
    nearest = max(lows)
    return (entry - nearest) / risk


def add_micro_features(setup, ctx, bars, idx, atr):
    entry_i = idx[setup.entry_t]
    risk = float(setup.stop) - float(setup.entry)
    bos_i = int(ctx["bos_i"])
    retest_i = int(ctx["retest_i"])
    signal_i = int(ctx["signal_i"])
    a = atr[bos_i] or 0.0
    bos_body = max(0.0, bars[bos_i].o - bars[bos_i].c)
    bos_depth = max(0.0, float(setup.neckline) - bars[bos_i].c)
    swept, sweep_depth = liquidity_sweep(bars, atr, signal_i)
    q = fvg_quality(bars, atr, int(ctx["event_i"]), bos_i, retest_i)
    return {
        "support_room_r": support_room_r(bars, entry_i, float(setup.entry), risk),
        "liquidity_sweep": swept,
        "liquidity_sweep_depth_atr": sweep_depth,
        "bos_body_atr": bos_body / a if a > 0 else None,
        "bos_close_below_neck_atr": bos_depth / a if a > 0 else None,
        **q,
    }


def veto_hit(name, r):
    if name == "VETO_BULLISH15": return bool(r.get("bullish15"))
    if name == "VETO_SUPPORT_BEFORE_TARGET":
        return r.get("support_room_r") is not None and r["support_room_r"] < r["target_rr"]
    if name == "VETO_SUPPORT_LT_1_5R":
        return r.get("support_room_r") is not None and r["support_room_r"] < 1.5
    if name == "VETO_NO_LIQUIDITY_SWEEP": return not bool(r.get("liquidity_sweep"))
    if name == "VETO_BOS_DISP_LT_0_5ATR": return (r.get("bos_body_atr") or 0.0) < .5
    if name == "VETO_WEAK_REJECTION": return float(r.get("wick_body") or 0.0) < 1.0 or float(r.get("close_pos") or 1.0) > .35
    if name == "VETO_SLOW_CONFIRM_GT8": return int(r.get("confirm_lag_bars") or 999) > 8
    if name == "VETO_SLOW_RETEST_GT8": return int(r.get("retest_lag_bars") or 999) > 8
    if name == "VETO_NO_FVG": return not bool(r.get("fvg"))
    if name == "VETO_WEAK_FVG":
        if not bool(r.get("fvg")):
            return False
        d = r.get("fvg_displacement_atr")
        ft = r.get("fvg_first_touch")
        return d is None or d < .75 or ft is not True
    if name == "VETO_FVG_OLD_GT24":
        return bool(r.get("fvg")) and r.get("fvg_age_bars") is not None and r["fvg_age_bars"] > 24
    raise KeyError(name)


def feature_autopsy(rows):
    losers = [r for r in rows if r["net_r_0010"] <= 0]
    winners = [r for r in rows if r["net_r_0010"] > 0]
    out = {}
    for feat in FEATURE_NAMES:
        lv = [float(r[feat]) for r in losers if r.get(feat) is not None]
        wv = [float(r[feat]) for r in winners if r.get(feat) is not None]
        out[feat] = {
            "loser_n": len(lv), "winner_n": len(wv),
            "loser_mean": statistics.mean(lv) if lv else None,
            "winner_mean": statistics.mean(wv) if wv else None,
            "loser_median": statistics.median(lv) if lv else None,
            "winner_median": statistics.median(wv) if wv else None,
            "loser_minus_winner_mean": (statistics.mean(lv)-statistics.mean(wv)) if lv and wv else None,
        }
    for feat in ("bullish15", "liquidity_sweep", "fvg", "fvg_first_touch", "volume_contract"):
        lr = [bool(r.get(feat)) for r in losers if r.get(feat) is not None]
        wr = [bool(r.get(feat)) for r in winners if r.get(feat) is not None]
        out[feat] = {
            "loser_true_rate": sum(lr)/len(lr) if lr else None,
            "winner_true_rate": sum(wr)/len(wr) if wr else None,
        }
    return out


def window_for(t):
    if REPL_START_MS <= t < REPL_END_MS:
        return "temporal_replication"
    if DISC_START_MS <= t < DISC_END_MS:
        return "exploratory_discovery"
    return None


def main():
    spec = json.loads(SPEC.read_text(encoding="utf-8"))
    sess = requests.Session()
    sess.headers.update({"User-Agent": "strategy1-entry-quality-autopsy-v2"})
    universe = current_universe_meta(sess, TOP_N, MIN_CURRENT_QV)
    rows = []
    errors = []
    coverage = []

    for n, meta in enumerate(universe, 1):
        sym = meta["symbol"]
        onboard = int(meta.get("onboard_date") or FETCH_START_MS)
        start = max(FETCH_START_MS, onboard)
        if start >= END_MS:
            continue
        try:
            bars = fetch_15m(sess, sym, start, END_MS - 1)
            idx = {x.t: i for i, x in enumerate(bars)}
            atr = atr14(bars)
            pairs = build_mode_setups(sym, bars, ENTRY_MODE, .15, MIN_EVENT_QV)
            frozen = [(s, c) for s, c in pairs if s.event_return >= PUMP_MIN and bool(s.fib) and window_for(s.entry_t)]
            for setup, ctx in frozen:
                res = simulate(setup, bars, "STATIC", BASE_COST)
                if res is None or setup.entry_t not in idx:
                    continue
                row = asdict(res)
                row.update(ctx)
                row.update(add_micro_features(setup, ctx, bars, idx, atr))
                row.update({
                    "window": window_for(setup.entry_t),
                    "entry_t": setup.entry_t,
                    "event_return": setup.event_return,
                    "risk_pct": setup.risk_pct,
                    "target_rr": setup.target_rr,
                    "net_r_0010": float(res.gross_r) - cost_r(setup, BASE_COST),
                    "net_r_0020": float(res.gross_r) - cost_r(setup, STRESS_COST),
                })
                rows.append(row)
            coverage.append({"symbol": sym, "bars": len(bars), "entries": len(frozen)})
            print(f"[{n}/{len(universe)}] {sym}: entries={len(frozen)}", flush=True)
        except Exception as exc:
            errors.append({"symbol": sym, "error": repr(exc)})
            print(f"ERROR {sym}: {exc!r}", flush=True)

    windows = {
        "temporal_replication": sorted([r for r in rows if r["window"] == "temporal_replication"], key=lambda r:r["entry_t"]),
        "exploratory_discovery": sorted([r for r in rows if r["window"] == "exploratory_discovery"], key=lambda r:r["entry_t"]),
    }
    report = {
        "research_only": True,
        "order_placement": False,
        "entry_frozen": spec["entry_frozen"],
        "errors": errors,
        "coverage": coverage,
        "base": {w: {"cost_0010": metrics(rs, "net_r_0010"), "cost_0020": metrics(rs, "net_r_0020")} for w, rs in windows.items()},
        "feature_autopsy": {w: feature_autopsy(rs) for w, rs in windows.items()},
        "vetoes": {},
        "candidate_vetoes": [],
    }
    screen = spec["candidate_screen"]
    for name in spec["prespecified_vetoes"]:
        block = {}
        for w, base_rows in windows.items():
            kept = [r for r in base_rows if not veto_hit(name, r)]
            bm = metrics(base_rows, "net_r_0010")
            km = metrics(kept, "net_r_0010")
            block[w] = {
                "vetoed": len(base_rows)-len(kept),
                "kept": len(kept),
                "base": bm,
                "kept_cost_0010": km,
                "kept_cost_0020": metrics(kept, "net_r_0020"),
                "delta_avg_r": (km["avg_r"]-bm["avg_r"]) if km["avg_r"] is not None and bm["avg_r"] is not None else None,
                "delta_pf": ((km["pf"] or 0)-(bm["pf"] or 0)) if km["pf"] is not None and bm["pf"] is not None else None,
            }
        report["vetoes"][name] = block
        d = block["exploratory_discovery"]
        r = block["temporal_replication"]
        passes = (
            d["kept"] >= screen["min_kept_discovery"] and
            r["kept"] >= screen["min_kept_replication"] and
            (d["delta_avg_r"] or -999) > 0 and (r["delta_avg_r"] or -999) > 0 and
            (d["delta_pf"] or -999) > 0 and (r["delta_pf"] or -999) > 0
        )
        if passes:
            report["candidate_vetoes"].append(name)

    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "summary.json").write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    if rows:
        keys = sorted({k for r in rows for k in r.keys()})
        with (OUT / "trades_with_microstructure.csv").open("w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=keys)
            w.writeheader(); w.writerows(rows)
    compact = {
        "errors": errors,
        "base": report["base"],
        "candidate_vetoes": report["candidate_vetoes"],
        "veto_deltas": {
            name: {
                "discovery_delta_avg_r": x["exploratory_discovery"]["delta_avg_r"],
                "replication_delta_avg_r": x["temporal_replication"]["delta_avg_r"],
                "discovery_delta_pf": x["exploratory_discovery"]["delta_pf"],
                "replication_delta_pf": x["temporal_replication"]["delta_pf"],
            } for name, x in report["vetoes"].items()
        }
    }
    print(json.dumps(compact, indent=2, sort_keys=True), flush=True)
    return 0 if not errors else 2


if __name__ == "__main__":
    raise SystemExit(main())
