#!/usr/bin/env python3
"""Strategy 4: S/R rejection continuation research v1.

Research only. No exchange order placement.

Hypothesis
----------
In an established higher-timeframe trend, a pullback into a causally-known support or
resistance level can produce a short continuation trade after price rejects the level
and proves that it can hold on the trend side of that level.

Frozen causal design
--------------------
- 1h execution bars from Binance Vision USD-M archives.
- Daily trend and S/R use completed daily bars only.
- S/R comes from confirmed daily pivots (2 bars left / 2 bars right); a pivot is never
  usable before right-side confirmation.
- LONG only when daily close > EMA20 > EMA50 and EMA20 is rising versus 5 days ago.
- SHORT only when daily close < EMA20 < EMA50 and EMA20 is falling versus 5 days ago.
- A rejection bar must touch the causal S/R zone, close back on the trend side, and
  finish in the directional half of its own range.
- Three confirmation families are compared without hindsight:
    HOLD1: the next completed 1h bar still closes on the correct side of S/R.
    HOLD2: two consecutive completed 1h bars hold the correct side.
    BOS: within the next 4 completed 1h bars, a causal 3-bar BOS occurs.
- Entry is always the next 1h OPEN after confirmation.
- Stop is beyond the recent rejection/swing extreme plus a 0.10 ATR buffer, matching
  the user's idea that the previous high/low is the structural invalidation point.
- Same-bar ambiguity is adverse-first.

Pre-specified quality filters are small and interpretable: base, fresh S/R, strong
rejection candle, volume expansion, and a strict trend-separation filter. Results are
exploratory and any apparent winner requires frozen replication before execution.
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
    Bar, SYMBOLS, START, DISC_END, VAL_END, END, COST_RATE,
    load_1h, aggregate_days, ema, atr_days, atr_hours, pivots,
    day_index_before, confirmed_pivot_indices, latest_support,
    bullish_bos3, dt_to_ms,
)
from scripts.research_strategy2_liq_fib_sr_v2 import latest_resistance, bearish_bos3

OUTDIR = Path("backtest_results/strategy4_sr_rejection_continuation_v1")
SIDES = ("LONG", "SHORT")
CONFIRMS = ("HOLD1", "HOLD2", "BOS")
FILTERS = ("BASE", "FRESH_SR", "STRONG_REJECTION", "VOLUME", "STRICT_TREND")
EXIT_POLICIES = {
    "RR075_12H": (0.75, 12),
    "RR1_6H": (1.0, 6),
    "RR1_12H": (1.0, 12),
    "RR15_12H": (1.5, 12),
    "RR15_24H": (1.5, 24),
    "RR2_24H": (2.0, 24),
}


@dataclass
class Signal:
    symbol: str
    side: str
    confirmation: str
    reject_i: int
    confirm_i: int
    signal_t: int
    entry_i: int
    entry: float
    stop: float
    risk_pct: float
    sr_level: float
    sr_age_days: int
    prior_touch_episodes: int
    rejection_body_frac: float
    rejection_close_pos: float
    volume_ratio: float
    trend_sep_atr: float


def segment(t: int) -> str:
    if t < dt_to_ms(DISC_END):
        return "discovery"
    if t < dt_to_ms(VAL_END):
        return "validation"
    return "final_holdout"


def median(xs):
    return statistics.median(xs) if xs else None


def directional_rejection(b: Bar, side: str, sr: float, zone_half: float) -> Tuple[bool, float, float]:
    rng = max(1e-12, b.h - b.l)
    body_frac = abs(b.c - b.o) / rng
    close_pos = (b.c - b.l) / rng
    touched = b.l <= sr + zone_half and b.h >= sr - zone_half
    if side == "LONG":
        ok = touched and b.c > sr and close_pos >= 0.55
    else:
        ok = touched and b.c < sr and close_pos <= 0.45
    return ok, body_frac, close_pos


def prior_touch_episodes(bars: List[Bar], i: int, sr: float, zone_half: float, lookback: int = 24 * 30) -> int:
    """Count distinct prior 1h touch episodes; adjacent touching bars are one episode."""
    lo = max(0, i - lookback)
    episodes = 0
    active = False
    for k in range(lo, i):
        touch = bars[k].l <= sr + zone_half and bars[k].h >= sr - zone_half
        if touch and not active:
            episodes += 1
        active = touch
    return episodes


def vol_ratio(bars: List[Bar], i: int) -> float:
    if i < 24:
        return 0.0
    med = median([x.qv for x in bars[i-24:i]]) or 0.0
    return bars[i].qv / med if med > 0 else 0.0


def detect_signals(symbol: str, bars: List[Bar]) -> List[Signal]:
    if len(bars) < 24 * 120:
        return []
    days_ = aggregate_days(bars)
    if len(days_) < 100:
        return []
    closes = [x.c for x in days_]
    e20 = ema(closes, 20)
    e50 = ema(closes, 50)
    atrd = atr_days(days_)
    atrh = atr_hours(bars)
    ph, pl = pivots(days_)
    out: List[Signal] = []
    cooldown: Dict[Tuple[str, str], int] = {}

    for i in range(24 * 90, len(bars) - 40):
        if not (dt_to_ms(START) <= bars[i].t < dt_to_ms(END)):
            continue
        di = day_index_before(days_, bars[i].t)
        if di is None or di < 60 or atrd[di] is None or atrh[i] is None:
            continue
        if e20[di] is None or e50[di] is None or di < 5 or e20[di-5] is None:
            continue
        ah = float(atrh[i])
        ad = float(atrd[di])
        if ah <= 0 or ad <= 0:
            continue

        for side in SIDES:
            if side == "LONG":
                trend = days_[di].c > e20[di] > e50[di] and e20[di] > e20[di-5]
                pi = latest_support(days_, pl, di)
                if not trend or pi is None:
                    continue
                sr = days_[pi].l
                sr_age = di - pi
            else:
                trend = days_[di].c < e20[di] < e50[di] and e20[di] < e20[di-5]
                pi = latest_resistance(days_, ph, di)
                if not trend or pi is None:
                    continue
                sr = days_[pi].h
                sr_age = di - pi
            if not (2 <= sr_age <= 90) or sr <= 0:
                continue

            zone_half = max(0.35 * ah, 0.0015 * sr)
            ok, body_frac, close_pos = directional_rejection(bars[i], side, sr, zone_half)
            if not ok:
                continue
            # Reject absurdly deep breaks that are more likely true structure failure.
            if side == "LONG" and sr - bars[i].l > max(1.25 * ah, 0.015 * sr):
                continue
            if side == "SHORT" and bars[i].h - sr > max(1.25 * ah, 0.015 * sr):
                continue

            touches = prior_touch_episodes(bars, i, sr, zone_half)
            vr = vol_ratio(bars, i)
            trend_sep = abs(float(e20[di]) - float(e50[di])) / ad

            confirmations: Dict[str, int] = {}
            # HOLD1: one completed bar after rejection still holds the level.
            j = i + 1
            if j < len(bars) - 1:
                if side == "LONG" and bars[j].c > sr and bars[j].l > bars[i].l:
                    confirmations["HOLD1"] = j
                if side == "SHORT" and bars[j].c < sr and bars[j].h < bars[i].h:
                    confirmations["HOLD1"] = j
            # HOLD2: two consecutive completed bars hold the level.
            j2 = i + 2
            if j2 < len(bars) - 1:
                if side == "LONG" and all(bars[x].c > sr for x in (i+1, i+2)) and min(bars[i+1].l, bars[i+2].l) > bars[i].l:
                    confirmations["HOLD2"] = j2
                if side == "SHORT" and all(bars[x].c < sr for x in (i+1, i+2)) and max(bars[i+1].h, bars[i+2].h) < bars[i].h:
                    confirmations["HOLD2"] = j2
            # BOS: first causal 3-bar break in the next four completed bars.
            for j3 in range(i + 1, min(i + 5, len(bars) - 1)):
                if side == "LONG":
                    if bars[j3].c < sr:
                        break
                    if bullish_bos3(bars, j3):
                        confirmations["BOS"] = j3
                        break
                else:
                    if bars[j3].c > sr:
                        break
                    if bearish_bos3(bars, j3):
                        confirmations["BOS"] = j3
                        break

            for conf, ci in confirmations.items():
                key = (side, conf)
                if ci - cooldown.get(key, -999999) < 12:
                    continue
                ei = ci + 1
                entry = bars[ei].o
                aconf = float(atrh[ci] or ah)
                if side == "LONG":
                    swing = min(x.l for x in bars[max(0, i-3):ci+1])
                    stop = swing - 0.10 * aconf
                    risk = entry - stop
                else:
                    swing = max(x.h for x in bars[max(0, i-3):ci+1])
                    stop = swing + 0.10 * aconf
                    risk = stop - entry
                if entry <= 0 or risk <= 0:
                    continue
                rp = risk / entry
                if not (0.003 <= rp <= 0.04):
                    continue
                out.append(Signal(
                    symbol=symbol, side=side, confirmation=conf,
                    reject_i=i, confirm_i=ci, signal_t=bars[ci].t,
                    entry_i=ei, entry=entry, stop=stop, risk_pct=rp,
                    sr_level=sr, sr_age_days=sr_age, prior_touch_episodes=touches,
                    rejection_body_frac=body_frac, rejection_close_pos=close_pos,
                    volume_ratio=vr, trend_sep_atr=trend_sep,
                ))
                cooldown[key] = ci
    return out


def passes_filter(sig: Signal, name: str) -> bool:
    if name == "BASE":
        return True
    if name == "FRESH_SR":
        return sig.prior_touch_episodes <= 1
    if name == "STRONG_REJECTION":
        if sig.side == "LONG":
            return sig.rejection_body_frac >= 0.40 and sig.rejection_close_pos >= 0.70
        return sig.rejection_body_frac >= 0.40 and sig.rejection_close_pos <= 0.30
    if name == "VOLUME":
        return sig.volume_ratio >= 1.5
    if name == "STRICT_TREND":
        return sig.trend_sep_atr >= 0.50
    return False


def simulate(sig: Signal, bars: List[Bar], rr: float, hold_h: int) -> dict:
    risk = abs(sig.entry - sig.stop)
    target = sig.entry + rr * risk if sig.side == "LONG" else sig.entry - rr * risk
    gross = None
    outcome = "TIME"
    last = sig.entry
    for k in range(sig.entry_i, min(len(bars), sig.entry_i + hold_h)):
        b = bars[k]
        last = b.c
        hit_stop = b.l <= sig.stop if sig.side == "LONG" else b.h >= sig.stop
        if hit_stop:
            gross, outcome = -1.0, "SL"
            break
        hit_tp = b.h >= target if sig.side == "LONG" else b.l <= target
        if hit_tp:
            gross, outcome = rr, "TP"
            break
    if gross is None:
        gross = (last - sig.entry) / risk if sig.side == "LONG" else (sig.entry - last) / risk
        gross = max(-1.0, min(rr, gross))
    net = gross - COST_RATE * sig.entry / risk
    return {"gross_r": gross, "net_r": net, "outcome": outcome, "target": target}


def metrics(rows: List[dict]) -> dict:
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
        "trades": len(rs),
        "win_rate": sum(x > 0 for x in rs) / len(rs),
        "avg_r": sum(rs) / len(rs),
        "median_r": statistics.median(rs),
        "pf": gp / gl if gl > 0 else None,
        "sum_r": sum(rs),
        "max_dd_r": dd,
    }


def main() -> int:
    OUTDIR.mkdir(parents=True, exist_ok=True)
    rows: List[dict] = []
    coverage = {}
    errors = []
    for n, sym in enumerate(SYMBOLS, 1):
        try:
            print(f"[{n}/{len(SYMBOLS)}] {sym}", flush=True)
            bars = load_1h(sym)
            sigs = detect_signals(sym, bars)
            coverage[sym] = {"bars": len(bars), "signals": len(sigs)}
            for sig in sigs:
                base = asdict(sig)
                base["segment"] = segment(sig.signal_t)
                for filt in FILTERS:
                    if not passes_filter(sig, filt):
                        continue
                    for name, (rr, hold_h) in EXIT_POLICIES.items():
                        sim = simulate(sig, bars, rr, hold_h)
                        rows.append({**base, "filter": filt, "exit_policy": name, "rr": rr, "hold_h": hold_h, **sim})
            print(f"{sym}: bars={len(bars)} signals={len(sigs)}", flush=True)
        except Exception as exc:
            errors.append({"symbol": sym, "error": repr(exc)})
            print(f"ERROR {sym}: {exc!r}", flush=True)

    report = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "strategy": "Strategy 4 S/R Rejection Continuation v1",
        "research_only": True,
        "order_placement": False,
        "exploratory": True,
        "window": {"start": START.isoformat(), "discovery_end": DISC_END.isoformat(), "validation_end": VAL_END.isoformat(), "end": END.isoformat()},
        "filters": list(FILTERS),
        "exit_policies": {k: {"rr": v[0], "hold_h": v[1]} for k, v in EXIT_POLICIES.items()},
        "coverage": coverage,
        "errors": errors,
        "results": {},
        "robust_shortlist": [],
        "notes": [
            "All S/R pivots are causally confirmed before use.",
            "Entry is next 1h open after completed confirmation; no same-bar signal entry.",
            "Stop sits beyond the recent rejection/swing extreme plus 0.10 ATR.",
            "This is exploratory multi-variant research; any winner requires frozen replication before execution.",
        ],
    }

    for conf in CONFIRMS:
        report["results"][conf] = {}
        for filt in FILTERS:
            report["results"][conf][filt] = {}
            for policy in EXIT_POLICIES:
                report["results"][conf][filt][policy] = {}
                for side in SIDES:
                    report["results"][conf][filt][policy][side] = {}
                    blocks = []
                    for seg in ("discovery", "validation", "final_holdout"):
                        xs = [r for r in rows if r["confirmation"] == conf and r["filter"] == filt and r["exit_policy"] == policy and r["side"] == side and r["segment"] == seg]
                        m = metrics(xs)
                        report["results"][conf][filt][policy][side][seg] = m
                        blocks.append(m)
                    if (
                        blocks[0].get("trades", 0) >= 30 and blocks[1].get("trades", 0) >= 15 and blocks[2].get("trades", 0) >= 15
                        and all((b.get("avg_r") if b.get("avg_r") is not None else -999) > 0 for b in blocks)
                        and all((b.get("pf") or 0) > 1.05 for b in blocks)
                    ):
                        report["robust_shortlist"].append({"confirmation": conf, "filter": filt, "exit_policy": policy, "side": side})

    (OUTDIR / "summary.json").write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    with (OUTDIR / "rows.csv").open("w", newline="", encoding="utf-8") as f:
        if rows:
            keys = sorted({k for r in rows for k in r.keys()})
            w = csv.DictWriter(f, fieldnames=keys)
            w.writeheader()
            w.writerows(rows)
    print(json.dumps({"errors": errors, "rows": len(rows), "robust_shortlist": report["robust_shortlist"]}, indent=2), flush=True)
    return 0 if not errors else 2


if __name__ == "__main__":
    raise SystemExit(main())
