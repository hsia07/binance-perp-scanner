#!/usr/bin/env python3
"""Strategy 2 setup-quality lab v2.2.

Research only. No order placement.

Keeps the currently best Strategy-2 mechanism frozen:
  HTF S/R + liquidity sweep/reclaim + Fib confluence, SHORT only,
  original midpoint limit entry, 8h TTL, stale fills forbidden.

This lab does NOT loosen entry geometry. It asks whether pre-specified quality
features improve the candidate and whether partial profit-taking helps:
- liquidity pool quality (>=3 clustered highs)
- moderate sweep depth in ATR units
- entry close to Fib 0.618 within the already-required 0.50-0.786 zone
- tighter three-way overlap
- confirmation displacement/body strength
- confirmation volume expansion
- bearish local/BTC regime
- one compact quality combo (not a grid search)

Exit controls are deliberately small: original 2R, and 30%/50% at +1R with
remainder to +2R, either keeping the original stop or moving remainder to BE.
Same-bar ambiguity is adverse-first. TP is never credited on the fill bar.
"""
from __future__ import annotations

import json
import statistics
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List

from scripts.research_strategy2_htf_fib_v1 import SYMBOLS, COST_RATE, load_1h, atr_hours
from scripts.research_strategy2_liq_fib_sr_v2 import detect_signals, fill_status, segment

OUTDIR = Path("backtest_results/strategy2_setup_quality_v22")
PRIMARY_TTL_H = 8
BASE_SETUP = "2C_SR_LIQ_FIB"
SIDE = "SHORT"
FILTERS = (
    "BASE","LIQ3","SWEEP_MODERATE","FIB_NEAR_0618","TIGHT_OVERLAP",
    "CONF_DISPLACEMENT","CONF_VOLUME","BEAR_REGIME","QUALITY_COMBO",
)
EXIT_POLICIES = {
    "FULL_2R": {"tp1_frac": 0.0, "be": False},
    "P30_1R_2R_KEEP": {"tp1_frac": 0.30, "be": False},
    "P50_1R_2R_KEEP": {"tp1_frac": 0.50, "be": False},
    "P30_1R_2R_BE": {"tp1_frac": 0.30, "be": True},
    "P50_1R_2R_BE": {"tp1_frac": 0.50, "be": True},
}
HOUR_MS = 60 * 60 * 1000


def median(xs): return statistics.median(xs) if xs else None


def volume_ratio(bars, i):
    if i < 24: return 0.0
    med = median([float(b.qv) for b in bars[i-24:i]]) or 0.0
    return float(bars[i].qv) / med if med > 0 else 0.0


def feature_row(sig, bars, atrh, btc_close_by_t: Dict[int, float]):
    i, j = sig.sweep_i, sig.signal_i
    ah_sweep = float(atrh[i] or 0.0); ah_conf = float(atrh[j] or 0.0)
    sweep_depth_atr = ((sig.sweep_extreme - sig.liq_level) / ah_sweep) if ah_sweep > 0 else None
    fib_width = (sig.fib_hi - sig.fib_lo) if sig.fib_hi is not None and sig.fib_lo is not None else 0.0
    if fib_width > 0:
        fib_0618 = sig.fib_lo + ((0.618 - 0.50) / (0.786 - 0.50)) * fib_width
        fib_dist_0618_frac = abs(sig.entry - fib_0618) / fib_width
        overlap_frac_fib = (sig.overlap_hi - sig.overlap_lo) / fib_width
    else:
        fib_0618 = fib_dist_0618_frac = overlap_frac_fib = None
    body_atr = abs(bars[j].c - bars[j].o) / ah_conf if ah_conf > 0 else 0.0
    conf_vol_ratio = volume_ratio(bars, j)
    own_ret24 = bars[j].c / bars[j-24].c - 1.0 if j >= 24 and bars[j-24].c > 0 else None
    btc_now = btc_close_by_t.get(bars[j].t); btc_prev = btc_close_by_t.get(bars[j].t - 24 * HOUR_MS)
    btc_ret24 = btc_now / btc_prev - 1.0 if btc_now and btc_prev and btc_prev > 0 else None
    return {
        "liq_count": sig.liq_count, "sweep_depth_atr": sweep_depth_atr,
        "fib_0618": fib_0618, "fib_dist_0618_frac": fib_dist_0618_frac,
        "overlap_frac_fib": overlap_frac_fib, "confirm_body_atr": body_atr,
        "confirm_volume_ratio": conf_vol_ratio, "own_ret24": own_ret24,
        "btc_ret24": btc_ret24,
        "bear_regime": own_ret24 is not None and own_ret24 < 0 and btc_ret24 is not None and btc_ret24 < 0,
    }


def passes(name, f):
    if name == "BASE": return True
    if name == "LIQ3": return f["liq_count"] >= 3
    if name == "SWEEP_MODERATE":
        x=f["sweep_depth_atr"]; return x is not None and 0.20 <= x <= 0.80
    if name == "FIB_NEAR_0618":
        x=f["fib_dist_0618_frac"]; return x is not None and x <= 0.20
    if name == "TIGHT_OVERLAP":
        x=f["overlap_frac_fib"]; return x is not None and 0 < x <= 0.40
    if name == "CONF_DISPLACEMENT": return f["confirm_body_atr"] >= 0.60
    if name == "CONF_VOLUME": return f["confirm_volume_ratio"] >= 1.50
    if name == "BEAR_REGIME": return bool(f["bear_regime"])
    if name == "QUALITY_COMBO":
        x=f["sweep_depth_atr"]
        return f["liq_count"] >= 3 and x is not None and 0.20 <= x <= 0.80 and f["confirm_body_atr"] >= 0.50 and bool(f["bear_regime"])
    raise KeyError(name)


def simulate_exit(sig, bars, fill_i, cfg):
    entry, stop = sig.entry, sig.stop; risk = stop-entry
    if risk <= 0: return {"net_r":None,"gross_r":None,"outcome":"BAD_RISK","tp1_hit":False}
    frac=float(cfg["tp1_frac"]); use_be=bool(cfg["be"])
    tp1=entry-risk; tp2=entry-2*risk
    remaining=1.0; realized=0.0; tp1_hit=False; be_active=False; outcome="TIME"; last=entry
    for k in range(fill_i, min(len(bars), fill_i+72)):
        b=bars[k]; last=b.c; active_stop=entry if be_active else stop
        if b.h >= active_stop:
            realized += remaining * (0.0 if be_active else -1.0); remaining=0.0
            outcome="BE_STOP" if be_active else "SL"; break
        if k == fill_i: continue
        if frac <= 0:
            if b.l <= tp2:
                realized=2.0; remaining=0.0; outcome="TP2"; break
            continue
        if not tp1_hit and b.l <= tp1:
            realized += frac; remaining -= frac; tp1_hit=True; outcome="TP1_OPEN"
            if use_be: be_active=True
            continue
        if tp1_hit and b.l <= tp2:
            realized += remaining*2.0; remaining=0.0; outcome="TP2"; break
    if remaining > 0:
        close_r=max(-1.0,min(2.0,(entry-last)/risk)); realized += remaining*close_r
        outcome="TIME_AFTER_TP1" if tp1_hit else "TIME"
    return {"gross_r":realized,"net_r":realized-COST_RATE*entry/risk,"outcome":outcome,"tp1_hit":tp1_hit}


def perf(rows: List[dict]):
    if not rows: return {"signals":0,"filled":0,"fill_rate":None,"avg_r_filled":None,"avg_r_per_signal":None,"pf":None,"sum_r":0.0,"max_dd_r":0.0}
    filled=[r for r in rows if r["filled"]]; vals=[float(r["net_r"]) for r in filled if r.get("net_r") is not None]
    gp=sum(x for x in vals if x>0); gl=-sum(x for x in vals if x<0); eq=peak=dd=0.0
    for r in sorted(filled,key=lambda x:x["signal_t"]):
        x=float(r["net_r"]); eq+=x; peak=max(peak,eq); dd=max(dd,peak-eq)
    return {"signals":len(rows),"filled":len(filled),"fill_rate":len(filled)/len(rows),
            "win_rate_filled":sum(x>0 for x in vals)/len(vals) if vals else None,
            "avg_r_filled":sum(vals)/len(vals) if vals else None,
            "avg_r_per_signal":sum(vals)/len(rows),"pf":gp/gl if gl>0 else None,
            "sum_r":sum(vals),"max_dd_r":dd,
            "tp1_hit_rate_filled":sum(bool(r.get("tp1_hit")) for r in filled)/len(filled) if filled else None,
            "stale_touch_rate":sum(bool(r.get("stale_touch_next24h")) for r in rows)/len(rows)}


def main():
    OUTDIR.mkdir(parents=True,exist_ok=True)
    btc_bars=load_1h("BTCUSDT"); btc_close_by_t={b.t:b.c for b in btc_bars}
    raw=[]; coverage={}; errors=[]
    for n,sym in enumerate(SYMBOLS,1):
        try:
            bars=load_1h(sym); atrh=atr_hours(bars)
            sigs=[s for s in detect_signals(sym,bars) if s.setup==BASE_SETUP and s.side==SIDE]
            coverage[sym]={"bars":len(bars),"candidate_signals":len(sigs)}
            print(f"[{n}/{len(SYMBOLS)}] {sym}: signals={len(sigs)}",flush=True)
            for sig in sigs:
                features=feature_row(sig,bars,atrh,btc_close_by_t); fs=fill_status(sig,bars,PRIMARY_TTL_H)
                base={**asdict(sig),**features,**fs,"segment":segment(sig.signal_t)}
                for flt in FILTERS:
                    if not passes(flt,features): continue
                    for policy,cfg in EXIT_POLICIES.items():
                        row={**base,"filter":flt,"exit_policy":policy,"filled":fs["status"]=="FILLED"}
                        if row["filled"]: row.update(simulate_exit(sig,bars,int(fs["fill_i"]),cfg))
                        else: row.update({"gross_r":0.0,"net_r":0.0,"outcome":"NO_FILL","tp1_hit":False})
                        raw.append(row)
        except Exception as exc:
            errors.append({"symbol":sym,"error":repr(exc)}); print(f"ERROR {sym}: {exc!r}",flush=True)
    results={}; robust=[]
    for flt in FILTERS:
        results[flt]={}
        for policy in EXIT_POLICIES:
            results[flt][policy]={}
            for seg in ("discovery","validation","final_holdout"):
                xs=[r for r in raw if r["filter"]==flt and r["exit_policy"]==policy and r["segment"]==seg]
                results[flt][policy][seg]=perf(xs)
            blocks=[results[flt][policy][s] for s in ("discovery","validation","final_holdout")]
            if min(b["signals"] for b in blocks)>=20 and all(b.get("avg_r_per_signal") is not None and b["avg_r_per_signal"]>0 for b in blocks) and all((b.get("pf") or 0)>1.05 for b in blocks):
                robust.append({"filter":flt,"exit_policy":policy})
    report={"generated_at_utc":datetime.now(timezone.utc).isoformat(),"research_only":True,"order_placement":False,
            "exploratory":True,"strategy":"Strategy 2 v2.2 setup quality + exit lab",
            "frozen_core":"2C_SR_LIQ_FIB SHORT, original midpoint limit, 8h TTL",
            "filters":list(FILTERS),"exit_policies":EXIT_POLICIES,"coverage":coverage,"errors":errors,
            "results":results,"robust_shortlist":robust,
            "notes":["Filters are pre-specified incremental tests, not a Cartesian parameter sweep.",
                     "Unfilled valid orders contribute zero to AvgR per signal.",
                     "Stale touches after expiry/invalidation are never fills.",
                     "Any winner still reuses the candidate history and requires frozen replication/forward paper testing."]}
    (OUTDIR/"summary.json").write_text(json.dumps(report,indent=2,sort_keys=True),encoding="utf-8")
    print(json.dumps({"errors":errors,"rows":len(raw),"robust_shortlist":robust},indent=2),flush=True)
    return 0 if not errors else 2

if __name__=="__main__": raise SystemExit(main())
