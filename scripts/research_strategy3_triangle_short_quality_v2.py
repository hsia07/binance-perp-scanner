#!/usr/bin/env python3
"""Strategy 3 Triangle Compression SHORT quality lab v2.

Research only. No order placement.

Strategy 3 is the renumbered descendant of the old Strategy-4 triangle lab.
The v1 result said plain triangle breakouts were weak, while volume-confirmed
SHORT breakouts were the only promising direction. This lab therefore freezes
SHORT direct-breakout execution and tests a small pre-specified set of quality
filters rather than mining a broad grid.

Quality questions:
- volume expansion threshold (1.3x / 1.5x / 2.0x prior-24h median)
- symmetric vs descending triangle
- breakout candle body/displacement strength
- breakout close distance beyond the boundary
- compression degree
- bearish 24h/72h regime
- avoid very-late apex breakouts
- one compact combined-quality filter

Exit questions are limited to a few horizons/RR choices, including 6h/12h
time stops, because v1 suggested the breakout edge may be short-lived.
"""
from __future__ import annotations

import json
import statistics
from datetime import datetime, timezone
from pathlib import Path
from typing import List

from scripts.research_strategy4_triangle_breakout_v1 import (
    SYMBOLS, COST_RATE, load_1h, atr, pivots, classify_triangle, detect_signals, segment,
)

OUTDIR = Path("backtest_results/strategy3_triangle_short_quality_v2")
FILTERS = (
    "BASE_SHORT","VOL13","VOL15","VOL20","SYM_VOL15","DESC_VOL15",
    "VOL15_BODY06","VOL15_BREAK015","VOL15_COMP50","VOL15_HTF_BEAR","VOL15_NOT_LATE",
    "SYM_VOL15_HTF","QUALITY_COMBO",
)
EXIT_POLICIES = {
    "RR1_12H": (1.0, 12), "RR1_48H": (1.0, 48),
    "RR15_6H": (1.5, 6), "RR15_12H": (1.5, 12), "RR15_48H": (1.5, 48),
    "RR2_24H": (2.0, 24), "RR2_48H": (2.0, 48),
}


def ema(values,n):
    out=[None]*len(values)
    if not values: return out
    a=2.0/(n+1.0); cur=values[0]
    for i,x in enumerate(values):
        cur=x if i==0 else a*x+(1-a)*cur
        if i>=n-1: out[i]=cur
    return out


def apex_remaining_ratio(tri,bars,i):
    h1,h2,l1,l2=tri.high1_i,tri.high2_i,tri.low1_i,tri.low2_i
    us=(bars[h2].h-bars[h1].h)/(h2-h1) if h2!=h1 else 0.0
    ls=(bars[l2].l-bars[l1].l)/(l2-l1) if l2!=l1 else 0.0
    if abs(us-ls)<1e-12: return None
    ub=bars[h1].h-us*h1; lb=bars[l1].l-ls*l1
    apex=(lb-ub)/(us-ls); age=max(1.0,i-tri.start_i)
    return (apex-i)/age


def feature_row(sig,bars,a,ph,pl,ema72):
    i=sig.detect_i; tri=classify_triangle(bars,ph,pl,i,sig.symbol)
    if tri is None: return None
    ai=float(a[i] or 0.0)
    body_atr=abs(bars[i].c-bars[i].o)/ai if ai>0 else 0.0
    breakout_dist_atr=(sig.boundary-bars[i].c)/ai if ai>0 else 0.0
    compression=1.0-tri.width_detect/tri.width_start if tri.width_start>0 else None
    ret24=bars[i].c/bars[i-24].c-1.0 if i>=24 and bars[i-24].c>0 else None
    bear_regime=ret24 is not None and ret24<0 and ema72[i] is not None and bars[i].c<ema72[i]
    apex_ratio=apex_remaining_ratio(tri,bars,i)
    return {"kind":sig.kind,"volume_ratio":sig.volume_ratio,"body_atr":body_atr,
            "breakout_dist_atr":breakout_dist_atr,"compression":compression,
            "ret24":ret24,"bear_regime":bear_regime,"apex_remaining_ratio":apex_ratio}


def passes(name,f):
    v=f["volume_ratio"]
    if name=="BASE_SHORT": return True
    if name=="VOL13": return v>=1.3
    if name=="VOL15": return v>=1.5
    if name=="VOL20": return v>=2.0
    if name=="SYM_VOL15": return f["kind"]=="SYMMETRIC" and v>=1.5
    if name=="DESC_VOL15": return f["kind"]=="DESCENDING" and v>=1.5
    if name=="VOL15_BODY06": return v>=1.5 and f["body_atr"]>=0.60
    if name=="VOL15_BREAK015": return v>=1.5 and f["breakout_dist_atr"]>=0.15
    if name=="VOL15_COMP50": return v>=1.5 and f["compression"] is not None and f["compression"]>=0.50
    if name=="VOL15_HTF_BEAR": return v>=1.5 and bool(f["bear_regime"])
    if name=="VOL15_NOT_LATE": return v>=1.5 and f["apex_remaining_ratio"] is not None and f["apex_remaining_ratio"]>=0.20
    if name=="SYM_VOL15_HTF": return f["kind"]=="SYMMETRIC" and v>=1.5 and bool(f["bear_regime"])
    if name=="QUALITY_COMBO":
        return (v>=1.5 and f["body_atr"]>=0.50 and f["breakout_dist_atr"]>=0.10
                and f["compression"] is not None and f["compression"]>=0.50
                and bool(f["bear_regime"]) and f["apex_remaining_ratio"] is not None
                and f["apex_remaining_ratio"]>=0.20)
    raise KeyError(name)


def simulate(sig,bars,rr,hold_h):
    ei=sig.breakout_i+1; entry=sig.planned_entry; stop=sig.stop; risk=stop-entry
    if risk<=0: return None
    target=entry-rr*risk; last=entry; gross=None; outcome="TIME"
    for k in range(ei,min(len(bars),ei+hold_h)):
        b=bars[k]; last=b.c
        if b.h>=stop: gross=-1.0; outcome="SL"; break
        if b.l<=target: gross=rr; outcome="TP"; break
    if gross is None: gross=max(-1.0,min(rr,(entry-last)/risk))
    return {"net_r":gross-COST_RATE*entry/risk,"gross_r":gross,"outcome":outcome}


def metrics(rows:List[dict]):
    if not rows: return {"trades":0,"win_rate":None,"avg_r":None,"pf":None,"sum_r":0.0,"max_dd_r":0.0,"max_losing_streak":0}
    xs=sorted(rows,key=lambda r:r["signal_t"]); vals=[float(r["net_r"]) for r in xs]
    gp=sum(x for x in vals if x>0); gl=-sum(x for x in vals if x<0); eq=peak=dd=0.0; streak=best=0
    for x in vals:
        eq+=x; peak=max(peak,eq); dd=max(dd,peak-eq)
        if x<=0: streak+=1; best=max(best,streak)
        else: streak=0
    return {"trades":len(vals),"win_rate":sum(x>0 for x in vals)/len(vals),
            "avg_r":sum(vals)/len(vals),"median_r":statistics.median(vals),
            "pf":gp/gl if gl>0 else None,"sum_r":sum(vals),"max_dd_r":dd,"max_losing_streak":best}


def main():
    OUTDIR.mkdir(parents=True,exist_ok=True)
    raw=[]; coverage={}; errors=[]
    for n,sym in enumerate(SYMBOLS,1):
        try:
            bars=load_1h(sym); a=atr(bars); ph,pl=pivots(bars); e72=ema([b.c for b in bars],72)
            sigs=[s for s in detect_signals(sym,bars) if s.variant=="4A_DIRECT" and s.side=="SHORT"]
            coverage[sym]={"bars":len(bars),"short_direct_signals":len(sigs)}
            print(f"[{n}/{len(SYMBOLS)}] {sym}: short={len(sigs)}",flush=True)
            for sig in sigs:
                f=feature_row(sig,bars,a,ph,pl,e72)
                if f is None: continue
                for flt in FILTERS:
                    if not passes(flt,f): continue
                    for policy,(rr,hold_h) in EXIT_POLICIES.items():
                        sim=simulate(sig,bars,rr,hold_h)
                        if sim is None: continue
                        raw.append({"symbol":sym,"signal_t":sig.signal_t,"segment":segment(sig.signal_t),
                                    "filter":flt,"exit_policy":policy,**f,**sim})
        except Exception as exc:
            errors.append({"symbol":sym,"error":repr(exc)}); print(f"ERROR {sym}: {exc!r}",flush=True)
    results={}; robust=[]
    for flt in FILTERS:
        results[flt]={}
        for policy in EXIT_POLICIES:
            results[flt][policy]={}
            for seg in ("discovery","validation","final_holdout"):
                xs=[r for r in raw if r["filter"]==flt and r["exit_policy"]==policy and r["segment"]==seg]
                results[flt][policy][seg]=metrics(xs)
            bs=[results[flt][policy][s] for s in ("discovery","validation","final_holdout")]
            if min(b["trades"] for b in bs)>=20 and all(b.get("avg_r") is not None and b["avg_r"]>0 for b in bs) and all((b.get("pf") or 0)>1.05 for b in bs):
                robust.append({"filter":flt,"exit_policy":policy})
    report={"generated_at_utc":datetime.now(timezone.utc).isoformat(),"research_only":True,"order_placement":False,
            "exploratory":True,"strategy":"Strategy 3 Triangle SHORT quality lab v2",
            "lineage":"renumbered from old Strategy 4 Triangle Breakout v1",
            "filters":list(FILTERS),"exit_policies":{k:{"rr":v[0],"hold_h":v[1]} for k,v in EXIT_POLICIES.items()},
            "coverage":coverage,"errors":errors,"results":results,"robust_shortlist":robust,
            "notes":["Only direct SHORT breakouts are studied; retest and LONG variants are excluded based on v1 directionality.",
                     "The filter list is pre-specified and intentionally small.",
                     "Any winner still reuses the same historical window and requires a frozen replication before promotion."]}
    (OUTDIR/"summary.json").write_text(json.dumps(report,indent=2,sort_keys=True),encoding="utf-8")
    print(json.dumps({"errors":errors,"rows":len(raw),"robust_shortlist":robust},indent=2),flush=True)
    return 0 if not errors else 2

if __name__=="__main__": raise SystemExit(main())
