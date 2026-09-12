#!/usr/bin/env python3
"""Strategy 2 v2: HTF S/R + liquidity sweep + Fibonacci confluence.

Research only. No exchange order placement.

Primary question:
Does a causal HTF support/resistance zone + nearby 1h liquidity pool + sweep/reclaim
produce a repeatable edge, and does requiring Fib 0.50-0.786 overlap add incremental
value?

Execution realism is explicit. A setup creates a LIMIT order only after the completed
1h confirmation bar. The order has a fixed TTL and is cancelled if the original move
has already played out, the setup invalidates, or TTL expires. A later stale touch is
never counted as a fill. This prevents the classic error where a level such as 82150
is missed by a few dollars, price runs away, then the old order is incorrectly counted
as filled hours later under a different market context.

Data: Binance Vision USD-M 1h archives inherited from Strategy 2 v1.
"""
from __future__ import annotations

import csv
import json
import statistics
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from scripts.research_strategy2_htf_fib_v1 import (
    Bar, DayBar, SYMBOLS, START, DISC_END, VAL_END, END, COST_RATE,
    load_1h, aggregate_days, atr_days, atr_hours, pivots, day_index_before,
    confirmed_pivot_indices, latest_impulse, latest_support, bullish_bos3, dt_to_ms,
)

OUTDIR = Path("backtest_results/strategy2_liq_fib_sr_v2")
PRIMARY_TTL_H = 8
AUDIT_TTLS = (4, 8, 12)
RRS = (1.0, 1.5, 2.0)
SETUPS = ("2C_SR_LIQ", "2C_SR_LIQ_FIB")
SIDES = ("LONG", "SHORT")


@dataclass
class Signal:
    symbol: str
    setup: str
    side: str
    sweep_i: int
    signal_i: int
    signal_t: int
    entry: float
    stop: float
    risk_pct: float
    sr_level: float
    sr_lo: float
    sr_hi: float
    liq_level: float
    liq_count: int
    fib_lo: Optional[float]
    fib_hi: Optional[float]
    overlap_lo: float
    overlap_hi: float
    sweep_extreme: float


def bearish_bos3(bars: List[Bar], i: int) -> bool:
    return i >= 3 and bars[i].c < min(x.l for x in bars[i - 3:i])


def latest_resistance(days_: List[DayBar], ph: List[bool], known_i: int) -> Optional[int]:
    highs = confirmed_pivot_indices(ph, known_i)
    highs = [x for x in highs if known_i - x <= 120]
    return highs[-1] if highs else None


def latest_down_impulse(days_: List[DayBar], ph: List[bool], pl: List[bool], known_i: int,
                        atrd: List[Optional[float]]) -> Optional[Tuple[int, int]]:
    lows = confirmed_pivot_indices(pl, known_i)
    highs = confirmed_pivot_indices(ph, known_i)
    for l in reversed(lows):
        prior = [x for x in highs if x < l]
        if not prior:
            continue
        h = prior[-1]
        a = atrd[l]
        if a and days_[h].h - days_[l].l >= 2.0 * a and l - h <= 90:
            return h, l
    return None


def local_extrema(bars: List[Bar], i: int, side: str, lookback: int = 168) -> List[Tuple[int, float]]:
    out = []
    lo = max(2, i - lookback)
    hi = max(lo, i - 2)  # pivot at k needs k+2 completed before event i
    for k in range(lo, hi + 1):
        if side == "LONG":
            if bars[k].l < bars[k-1].l and bars[k].l <= bars[k-2].l and bars[k].l <= bars[k+1].l and bars[k].l <= bars[k+2].l:
                out.append((k, bars[k].l))
        else:
            if bars[k].h > bars[k-1].h and bars[k].h >= bars[k-2].h and bars[k].h >= bars[k+1].h and bars[k].h >= bars[k+2].h:
                out.append((k, bars[k].h))
    return out


def liquidity_pool(bars: List[Bar], i: int, side: str, a: float, sr_level: float,
                   sr_half: float) -> Optional[Tuple[float, int]]:
    xs = local_extrema(bars, i, side)
    if not xs:
        return None
    tol = max(0.35 * a, 0.0025 * sr_level)
    near_sr = [(k, p) for k, p in xs if abs(p - sr_level) <= max(sr_half, 1.0 * a)]
    for k, p in reversed(near_sr):
        grp = [(kk, pp) for kk, pp in near_sr if abs(pp - p) <= tol]
        if len(grp) >= 2:
            vals = sorted(pp for _, pp in grp)
            med = vals[len(vals) // 2]
            return med, len(grp)
    return None


def intersect(zones: List[Tuple[float, float]]) -> Optional[Tuple[float, float]]:
    lo = max(z[0] for z in zones)
    hi = min(z[1] for z in zones)
    return (lo, hi) if lo <= hi else None


def segment(t: int) -> str:
    if t < dt_to_ms(DISC_END):
        return "discovery"
    if t < dt_to_ms(VAL_END):
        return "validation"
    return "final_holdout"


def detect_signals(symbol: str, bars: List[Bar]) -> List[Signal]:
    days_ = aggregate_days(bars)
    if len(days_) < 120:
        return []
    atrd = atr_days(days_)
    atrh = atr_hours(bars)
    ph, pl = pivots(days_)
    out: List[Signal] = []
    last_key: Dict[Tuple[str, str], int] = {}

    for i in range(24 * 90, len(bars) - 150):
        di = day_index_before(days_, bars[i].t)
        if di is None or di < 60 or atrd[di] is None or atrh[i] is None:
            continue
        ah = float(atrh[i])
        ad = float(atrd[di])
        if ah <= 0 or ad <= 0:
            continue

        for side in SIDES:
            if side == "LONG":
                si = latest_support(days_, pl, di)
                if si is None:
                    continue
                sr = days_[si].l
                sr_half = max(0.25 * ad, 0.004 * sr)
                sr_zone = (sr - sr_half, sr + sr_half)
                imp = latest_impulse(days_, ph, pl, di, atrd)
                fib_zone = None
                if imp:
                    li, hi = imp
                    low, high = days_[li].l, days_[hi].h
                    rng = high - low
                    if rng > 0:
                        fib_zone = (high - 0.786 * rng, high - 0.50 * rng)
                pool = liquidity_pool(bars, i, side, ah, sr, sr_half)
                if not pool:
                    continue
                liq, liq_n = pool
                liq_half = max(0.25 * ah, 0.0015 * liq)
                liq_zone = (liq - liq_half, liq + liq_half)
                base_overlap = intersect([sr_zone, liq_zone])
                if not base_overlap:
                    continue
                # sweep below pooled lows, but reclaim them on completed 1h close
                if not (bars[i].l < liq and bars[i].c > liq):
                    continue
                if (liq - bars[i].l) > max(1.5 * ah, 0.02 * liq):
                    continue
                sweep_extreme = bars[i].l
                confirm = None
                for j in range(i, min(i + 9, len(bars) - 130)):
                    if bars[j].c < sweep_extreme:
                        break
                    if bullish_bos3(bars, j):
                        confirm = j
                        break
            else:
                ri = latest_resistance(days_, ph, di)
                if ri is None:
                    continue
                sr = days_[ri].h
                sr_half = max(0.25 * ad, 0.004 * sr)
                sr_zone = (sr - sr_half, sr + sr_half)
                imp = latest_down_impulse(days_, ph, pl, di, atrd)
                fib_zone = None
                if imp:
                    hi, li = imp
                    high, low = days_[hi].h, days_[li].l
                    rng = high - low
                    if rng > 0:
                        fib_zone = (low + 0.50 * rng, low + 0.786 * rng)
                pool = liquidity_pool(bars, i, side, ah, sr, sr_half)
                if not pool:
                    continue
                liq, liq_n = pool
                liq_half = max(0.25 * ah, 0.0015 * liq)
                liq_zone = (liq - liq_half, liq + liq_half)
                base_overlap = intersect([sr_zone, liq_zone])
                if not base_overlap:
                    continue
                if not (bars[i].h > liq and bars[i].c < liq):
                    continue
                if (bars[i].h - liq) > max(1.5 * ah, 0.02 * liq):
                    continue
                sweep_extreme = bars[i].h
                confirm = None
                for j in range(i, min(i + 9, len(bars) - 130)):
                    if bars[j].c > sweep_extreme:
                        break
                    if bearish_bos3(bars, j):
                        confirm = j
                        break

            if confirm is None:
                continue

            variants = [("2C_SR_LIQ", base_overlap, None)]
            if fib_zone is not None:
                tri = intersect([sr_zone, liq_zone, fib_zone])
                if tri:
                    variants.append(("2C_SR_LIQ_FIB", tri, fib_zone))

            for setup, ov, fz in variants:
                key = (setup, side)
                if confirm - last_key.get(key, -999999) < 24:
                    continue
                entry = (ov[0] + ov[1]) / 2.0
                aconf = float(atrh[confirm] or ah)
                if side == "LONG":
                    if bars[confirm].c <= entry:
                        continue
                    stop = sweep_extreme - max(0.25 * aconf, 0.0015 * entry)
                    risk = entry - stop
                else:
                    if bars[confirm].c >= entry:
                        continue
                    stop = sweep_extreme + max(0.25 * aconf, 0.0015 * entry)
                    risk = stop - entry
                if risk <= 0 or entry <= 0:
                    continue
                rp = risk / entry
                if not (0.003 <= rp <= 0.08):
                    continue
                out.append(Signal(
                    symbol=symbol, setup=setup, side=side, sweep_i=i, signal_i=confirm,
                    signal_t=bars[confirm].t, entry=entry, stop=stop, risk_pct=rp,
                    sr_level=sr, sr_lo=sr_zone[0], sr_hi=sr_zone[1], liq_level=liq,
                    liq_count=liq_n, fib_lo=fz[0] if fz else None, fib_hi=fz[1] if fz else None,
                    overlap_lo=ov[0], overlap_hi=ov[1], sweep_extreme=sweep_extreme,
                ))
                last_key[key] = confirm
    return out


def fill_status(sig: Signal, bars: List[Bar], ttl_h: int) -> dict:
    start = sig.signal_i + 1
    risk = abs(sig.entry - sig.stop)
    missed_level = sig.entry + risk if sig.side == "LONG" else sig.entry - risk
    status = "EXPIRED"
    fill_i = None
    cancel_i = None

    for k in range(start, min(len(bars), start + ttl_h)):
        b = bars[k]
        touched = b.l <= sig.entry <= b.h
        if touched:
            status, fill_i = "FILLED", k
            break
        # If the intended move already delivered +1R without touching our limit,
        # the original order is cancelled rather than allowed to fill stale later.
        if sig.side == "LONG" and b.h >= missed_level and b.l > sig.entry:
            status, cancel_i = "MOVED_WITHOUT_FILL", k
            break
        if sig.side == "SHORT" and b.l <= missed_level and b.h < sig.entry:
            status, cancel_i = "MOVED_WITHOUT_FILL", k
            break
        # Opposite structural invalidation before fill also cancels the order.
        if sig.side == "LONG" and bearish_bos3(bars, k) and b.c < sig.liq_level:
            status, cancel_i = "INVALIDATED", k
            break
        if sig.side == "SHORT" and bullish_bos3(bars, k) and b.c > sig.liq_level:
            status, cancel_i = "INVALIDATED", k
            break

    end_i = (fill_i if fill_i is not None else cancel_i if cancel_i is not None else min(len(bars)-1, start + ttl_h - 1))
    stale_touch = False
    if status != "FILLED":
        for k in range(end_i + 1, min(len(bars), end_i + 25)):
            if bars[k].l <= sig.entry <= bars[k].h:
                stale_touch = True
                break
    return {
        "status": status,
        "fill_i": fill_i,
        "fill_delay_h": (fill_i - start + 1) if fill_i is not None else None,
        "stale_touch_next24h": stale_touch,
    }


def simulate_filled(sig: Signal, bars: List[Bar], fill_i: int, rr: float) -> dict:
    risk = abs(sig.entry - sig.stop)
    target = sig.entry + rr * risk if sig.side == "LONG" else sig.entry - rr * risk
    gross = None
    outcome = "TIME"
    last = sig.entry
    for k in range(fill_i, min(len(bars), fill_i + 72)):
        b = bars[k]
        last = b.c
        hit_stop = b.l <= sig.stop if sig.side == "LONG" else b.h >= sig.stop
        if hit_stop:
            gross, outcome = -1.0, "SL"
            break
        # Do not credit a target on the fill bar: OHLC cannot prove target came after fill.
        if k == fill_i:
            continue
        hit_tp = b.h >= target if sig.side == "LONG" else b.l <= target
        if hit_tp:
            gross, outcome = rr, "TP"
            break
    if gross is None:
        gross = ((last - sig.entry) / risk) if sig.side == "LONG" else ((sig.entry - last) / risk)
        gross = max(-1.0, min(rr, gross))
    net = gross - COST_RATE * sig.entry / risk
    return {"rr": rr, "gross_r": gross, "net_r": net, "outcome": outcome, "target": target}


def metric(rows: List[dict]) -> dict:
    if not rows:
        return {"trades": 0, "win_rate": None, "avg_r": None, "pf": None, "sum_r": 0.0, "max_dd_r": 0.0}
    xs = sorted(rows, key=lambda x: x["signal_t"])
    rs = [float(x["net_r"]) for x in xs]
    gp = sum(x for x in rs if x > 0)
    gl = -sum(x for x in rs if x < 0)
    eq = peak = dd = 0.0
    for r in rs:
        eq += r
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
    return {
        "trades": len(rs), "win_rate": sum(x > 0 for x in rs) / len(rs),
        "avg_r": sum(rs) / len(rs), "median_r": statistics.median(rs),
        "pf": gp / gl if gl else None, "sum_r": sum(rs), "max_dd_r": dd,
    }


def order_audit(rows: List[dict]) -> dict:
    n = len(rows)
    counts = {s: sum(r["status"] == s for r in rows) for s in ("FILLED", "MOVED_WITHOUT_FILL", "INVALIDATED", "EXPIRED")}
    delays = [r["fill_delay_h"] for r in rows if r["fill_delay_h"] is not None]
    return {
        "orders": n,
        "filled": counts["FILLED"],
        "fill_rate": counts["FILLED"] / n if n else None,
        "moved_without_fill": counts["MOVED_WITHOUT_FILL"],
        "invalidated": counts["INVALIDATED"],
        "expired": counts["EXPIRED"],
        "stale_touch_next24h": sum(bool(r["stale_touch_next24h"]) for r in rows),
        "median_fill_delay_h": statistics.median(delays) if delays else None,
    }


def main() -> int:
    OUTDIR.mkdir(parents=True, exist_ok=True)
    order_rows: List[dict] = []
    trade_rows: List[dict] = []
    coverage = {}
    errors = []

    for n, sym in enumerate(SYMBOLS, 1):
        try:
            print(f"[{n}/{len(SYMBOLS)}] {sym}", flush=True)
            bars = load_1h(sym)
            signals = detect_signals(sym, bars)
            coverage[sym] = {"bars_1h": len(bars), "signals": len(signals)}
            print(f"{sym}: bars={len(bars)} signals={len(signals)}", flush=True)
            for sig in signals:
                base = asdict(sig)
                base["segment"] = segment(sig.signal_t)
                # primary order lifecycle
                fs = fill_status(sig, bars, PRIMARY_TTL_H)
                row = {**base, **fs, "ttl_h": PRIMARY_TTL_H}
                # TTL sensitivity only changes whether/when an order fills; no stale fill is ever counted.
                row["ttl_audit"] = {str(t): fill_status(sig, bars, t)["status"] for t in AUDIT_TTLS}
                order_rows.append(row)
                if fs["status"] == "FILLED":
                    for rr in RRS:
                        sim = simulate_filled(sig, bars, int(fs["fill_i"]), rr)
                        trade_rows.append({**base, **fs, **sim})
        except Exception as exc:
            errors.append({"symbol": sym, "error": repr(exc)})
            print(f"ERROR {sym}: {exc!r}", flush=True)

    # CSV outputs
    with (OUTDIR / "orders.csv").open("w", newline="", encoding="utf-8") as f:
        if order_rows:
            keys = [k for k in order_rows[0] if k != "ttl_audit"] + ["ttl_audit"]
            w = csv.DictWriter(f, fieldnames=keys); w.writeheader()
            for r in order_rows:
                x = dict(r); x["ttl_audit"] = json.dumps(x["ttl_audit"], sort_keys=True); w.writerow(x)
    with (OUTDIR / "trades.csv").open("w", newline="", encoding="utf-8") as f:
        if trade_rows:
            w = csv.DictWriter(f, fieldnames=list(trade_rows[0])); w.writeheader(); w.writerows(trade_rows)

    report = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "research_only": True, "order_placement": False,
        "strategy": "Strategy 2 v2 HTF S/R + liquidity + Fib",
        "execution_model": {
            "order_type": "LIMIT", "primary_ttl_h": PRIMARY_TTL_H,
            "ttl_audit_h": list(AUDIT_TTLS),
            "earliest_fill": "next completed 1h bar after signal",
            "cancel_if_move_runs_without_fill": "+1R equivalent move",
            "cancel_if_opposite_structure_invalidates": True,
            "stale_touch_after_cancel_counts_as_fill": False,
            "fill_bar_tp_credit": False,
        },
        "window": {"start": START.isoformat(), "discovery_end": DISC_END.isoformat(),
                   "validation_end": VAL_END.isoformat(), "end": END.isoformat()},
        "symbols": list(SYMBOLS), "coverage": coverage, "errors": errors,
        "total_signals": len(order_rows), "total_filled_primary": sum(r["status"] == "FILLED" for r in order_rows),
        "orders": {}, "performance": {}, "ttl_sensitivity": {}, "robust_shortlist": [],
    }

    for setup in SETUPS:
        report["orders"][setup] = {}
        for side in SIDES:
            report["orders"][setup][side] = {}
            for seg in ("discovery", "validation", "final_holdout"):
                xs = [r for r in order_rows if r["setup"] == setup and r["side"] == side and r["segment"] == seg]
                report["orders"][setup][side][seg] = order_audit(xs)

    for setup in SETUPS:
        report["performance"][setup] = {}
        for side in SIDES:
            report["performance"][setup][side] = {}
            for rr in RRS:
                key = str(rr)
                report["performance"][setup][side][key] = {}
                for seg in ("discovery", "validation", "final_holdout"):
                    xs = [r for r in trade_rows if r["setup"] == setup and r["side"] == side and r["rr"] == rr and r["segment"] == seg]
                    m = metric(xs)
                    orders_n = sum(1 for r in order_rows if r["setup"] == setup and r["side"] == side and r["segment"] == seg)
                    m["avg_r_per_signal"] = m["sum_r"] / orders_n if orders_n else None
                    report["performance"][setup][side][key][seg] = m
                d = report["performance"][setup][side][key]["discovery"]
                v = report["performance"][setup][side][key]["validation"]
                h = report["performance"][setup][side][key]["final_holdout"]
                oa = report["orders"][setup][side]
                if (
                    d.get("trades", 0) >= 25 and v.get("trades", 0) >= 12 and h.get("trades", 0) >= 12
                    and all((x.get("avg_r") or -999) > 0 for x in (d, v, h))
                    and all((x.get("pf") or 0) > 1.05 for x in (d, v, h))
                    and all((oa[s].get("fill_rate") or 0) >= 0.15 for s in ("discovery", "validation", "final_holdout"))
                ):
                    report["robust_shortlist"].append({"setup": setup, "side": side, "rr": rr})

    for setup in SETUPS:
        report["ttl_sensitivity"][setup] = {}
        for side in SIDES:
            xs = [r for r in order_rows if r["setup"] == setup and r["side"] == side]
            report["ttl_sensitivity"][setup][side] = {
                str(t): {
                    "orders": len(xs),
                    "filled": sum(r["ttl_audit"][str(t)] == "FILLED" for r in xs),
                    "fill_rate": (sum(r["ttl_audit"][str(t)] == "FILLED" for r in xs) / len(xs)) if xs else None,
                } for t in AUDIT_TTLS
            }

    (OUTDIR / "summary.json").write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    print(json.dumps(report, indent=2, sort_keys=True), flush=True)
    return 0 if not errors else 2


if __name__ == "__main__":
    raise SystemExit(main())
