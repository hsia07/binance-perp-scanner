#!/usr/bin/env python3
"""Strategy 4: Triangle Compression Breakout research v1.

Research only. No order placement.

Hypothesis:
- Causally confirmed contracting swing structure (triangle) can precede volatility expansion.
- Volume expansion may improve direct breakout quality.
- Breakout-retest entries may improve expectancy but suffer real fill risk; stale fills are forbidden.

Variants:
- 4A_DIRECT: confirmed breakout, next 1h open market entry.
- 4A_DIRECT_VOL: same, breakout bar quote volume >= 1.5x prior-24h median.
- 4B_RETEST: breakout confirmed, limit at broken triangle boundary; 8h TTL.
- 4B_RETEST_VOL: same with breakout-volume filter.

Triangle types:
- SYMMETRIC: descending highs + ascending lows.
- ASCENDING: approximately flat highs + ascending lows, only bullish breakout.
- DESCENDING: descending highs + approximately flat lows, only bearish breakout.

All pivots are only usable after right-side confirmation. Breakout must be a completed 1h close.
For retest orders, fills after TTL are stale and never counted. If price moves +1R from the
planned entry in the intended direction before touching the limit, the order is cancelled as
MOVED_WITHOUT_FILL and later touches cannot become fills for that signal.
"""
from __future__ import annotations

import csv, io, json, statistics, time, zipfile
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

import requests

BASE = "https://data.binance.vision/data/futures/um/monthly/klines"
CACHE = Path(".research_cache/strategy4_triangle_breakout_v1")
OUTDIR = Path("backtest_results/strategy4_triangle_breakout_v1")
HOUR_MS = 60 * 60 * 1000
COST_RATE = 0.001
START = datetime(2022, 1, 1, tzinfo=timezone.utc)
DISC_END = datetime(2024, 7, 1, tzinfo=timezone.utc)
VAL_END = datetime(2025, 7, 1, tzinfo=timezone.utc)
END = datetime(2026, 9, 1, tzinfo=timezone.utc)

SYMBOLS = (
    "BTCUSDT","ETHUSDT","BNBUSDT","SOLUSDT","XRPUSDT","DOGEUSDT","ADAUSDT","LINKUSDT",
    "AVAXUSDT","LTCUSDT","DOTUSDT","BCHUSDT","ATOMUSDT","UNIUSDT","FILUSDT","ETCUSDT",
    "XLMUSDT","AAVEUSDT","NEARUSDT","TRXUSDT",
)
RRS = (1.0, 1.5, 2.0)
HOLD_HOURS = 48
PIVOT_L = 2
PIVOT_R = 2
MIN_FORMATION_H = 12
MAX_FORMATION_H = 168
RETEST_TTL_H = 8
STALE_AUDIT_H = 24
VOLUME_MULT = 1.5

@dataclass
class Bar:
    t:int; o:float; h:float; l:float; c:float; qv:float

@dataclass
class Triangle:
    symbol:str; kind:str; detect_i:int; start_i:int
    high1_i:int; high2_i:int; low1_i:int; low2_i:int
    upper_at_detect:float; lower_at_detect:float; width_start:float; width_detect:float

@dataclass
class Signal:
    symbol:str; kind:str; variant:str; side:str; detect_i:int; breakout_i:int
    planned_entry:float; stop:float; signal_t:int; boundary:float; volume_ratio:float


def ms(dt): return int(dt.timestamp()*1000)

def months(a,b):
    y,m=a.year,a.month
    while (y,m)<(b.year,b.month):
        yield y,m
        y,m=(y+1,1) if m==12 else (y,m+1)

def get_bytes(url,retries=5):
    p=CACHE/url.replace("https://data.binance.vision/","")
    miss=p.with_suffix(p.suffix+".missing")
    if p.exists(): return p.read_bytes()
    if miss.exists(): return None
    p.parent.mkdir(parents=True,exist_ok=True)
    for k in range(retries):
        try:
            r=requests.get(url,timeout=30,headers={"User-Agent":"strategy4-triangle-v1"})
            if r.status_code==200:
                p.write_bytes(r.content); return r.content
            if r.status_code==404:
                miss.write_text("404\n"); return None
            if r.status_code in (418,429) or r.status_code>=500:
                time.sleep(min(10,1.5*(2**k))); continue
            miss.write_text(f"HTTP {r.status_code}\n"); return None
        except requests.RequestException:
            if k==retries-1: return None
            time.sleep(min(10,1.5*(2**k)))
    return None

def unzip_rows(data):
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names=[n for n in z.namelist() if n.lower().endswith('.csv')]
        if not names:return []
        return list(csv.reader(io.StringIO(z.read(names[0]).decode('utf-8-sig',errors='replace'))))

def load_1h(sym):
    jobs=[]
    for y,m in months(START,END):
        stamp=f"{y:04d}-{m:02d}"
        jobs.append((stamp,f"{BASE}/{sym}/1h/{sym}-1h-{stamp}.zip"))
    out={}
    with ThreadPoolExecutor(max_workers=10) as ex:
        futs={ex.submit(get_bytes,u):s for s,u in jobs}
        for f in as_completed(futs):
            data=f.result()
            if not data:continue
            for row in unzip_rows(data):
                if len(row)<8:continue
                try:
                    t=int(float(row[0])); b=Bar(t,float(row[1]),float(row[2]),float(row[3]),float(row[4]),float(row[7]))
                except Exception:continue
                if ms(START)<=t<ms(END):out[t]=b
    return [out[t] for t in sorted(out)]

def atr(bars,n=14):
    trs=[]; out=[None]*len(bars)
    for i,b in enumerate(bars):
        prev=bars[i-1].c if i else b.c
        trs.append(max(b.h-b.l,abs(b.h-prev),abs(b.l-prev)))
        if i>=n-1: out[i]=sum(trs[i-n+1:i+1])/n
    return out

def pivots(bars,l=PIVOT_L,r=PIVOT_R):
    ph=[False]*len(bars); pl=[False]*len(bars)
    for i in range(l,len(bars)-r):
        ph[i]=all(bars[i].h>bars[j].h for j in range(i-l,i)) and all(bars[i].h>=bars[j].h for j in range(i+1,i+r+1))
        pl[i]=all(bars[i].l<bars[j].l for j in range(i-l,i)) and all(bars[i].l<=bars[j].l for j in range(i+1,i+r+1))
    return ph,pl

def line_y(i1,y1,i2,y2,x):
    if i2==i1:return y2
    return y1+(y2-y1)*(x-i1)/(i2-i1)

def median(xs): return statistics.median(xs) if xs else None

def recent_confirmed(flags, known_i, lookback=168):
    # pivot p is known only after p+PIVOT_R <= known_i
    return [p for p in range(max(PIVOT_L,known_i-lookback), min(len(flags)-PIVOT_R, known_i-PIVOT_R+1)) if flags[p]]

def classify_triangle(bars, ph, pl, i, sym):
    highs=recent_confirmed(ph,i,MAX_FORMATION_H)
    lows=recent_confirmed(pl,i,MAX_FORMATION_H)
    if len(highs)<2 or len(lows)<2:return None
    h1,h2=highs[-2],highs[-1]; l1,l2=lows[-2],lows[-1]
    start=min(h1,l1)
    age=i-start
    if not (MIN_FORMATION_H<=age<=MAX_FORMATION_H):return None
    if max(h2,l2)>=i-PIVOT_R+1:return None
    if h2<=h1 or l2<=l1:return None
    hi1,hi2=bars[h1].h,bars[h2].h; lo1,lo2=bars[l1].l,bars[l2].l
    mid=max(1e-12,(hi1+hi2+lo1+lo2)/4)
    high_drop=(hi1-hi2)/mid
    low_rise=(lo2-lo1)/mid
    high_flat=abs(hi2-hi1)/mid<=0.004
    low_flat=abs(lo2-lo1)/mid<=0.004
    desc_high=hi2<hi1 and high_drop>=0.002
    asc_low=lo2>lo1 and low_rise>=0.002
    if desc_high and asc_low:kind="SYMMETRIC"
    elif high_flat and asc_low:kind="ASCENDING"
    elif desc_high and low_flat:kind="DESCENDING"
    else:return None
    upper=line_y(h1,hi1,h2,hi2,i)
    lower=line_y(l1,lo1,l2,lo2,i)
    upper0=line_y(h1,hi1,h2,hi2,start)
    lower0=line_y(l1,lo1,l2,lo2,start)
    w0=upper0-lower0; w=upper-lower
    if w0<=0 or w<=0:return None
    # Require meaningful compression but not absurd convergence already crossed.
    if w/w0>0.70:return None
    if w/mid<0.003:return None
    # Price should still be mostly inside the contracting boundaries at detection.
    if bars[i].c>upper*1.003 or bars[i].c<lower*0.997:return None
    return Triangle(sym,kind,i,start,h1,h2,l1,l2,upper,lower,w0,w)

def volume_ratio(bars,i):
    if i<24:return 0.0
    med=median([b.qv for b in bars[i-24:i]]) or 0.0
    return bars[i].qv/med if med>0 else 0.0

def detect_signals(sym,bars):
    if len(bars)<400:return []
    ph,pl=pivots(bars); a=atr(bars); out=[]; cooldown={}
    for i in range(200,len(bars)-HOLD_HOURS-STALE_AUDIT_H-5):
        tri=classify_triangle(bars,ph,pl,i,sym)
        if not tri or not a[i] or a[i]<=0:continue
        # Prevent repeated signals from same structural anchor.
        key=(tri.kind,tri.high1_i,tri.high2_i,tri.low1_i,tri.low2_i)
        if key in cooldown and i-cooldown[key]<24:continue
        upper=tri.upper_at_detect; lower=tri.lower_at_detect
        buf=max(0.10*a[i],0.0008*bars[i].c)
        bull=bars[i].c>upper+buf
        bear=bars[i].c<lower-buf
        if tri.kind=="ASCENDING":bear=False
        if tri.kind=="DESCENDING":bull=False
        if not (bull or bear):continue
        side="LONG" if bull else "SHORT"
        boundary=upper if bull else lower
        vr=volume_ratio(bars,i)
        # Direct: next 1h open after completed breakout bar.
        ei=i+1; entry=bars[ei].o
        if side=="LONG": stop=min(boundary-buf, min(x.l for x in bars[max(tri.start_i,i-24):i+1]))
        else: stop=max(boundary+buf, max(x.h for x in bars[max(tri.start_i,i-24):i+1]))
        risk=abs(entry-stop)
        if entry<=0 or risk<=0 or not (0.004<=risk/entry<=0.08):continue
        out.append(Signal(sym,tri.kind,"4A_DIRECT",side,i,i,entry,stop,bars[i].t,boundary,vr))
        if vr>=VOLUME_MULT:
            out.append(Signal(sym,tri.kind,"4A_DIRECT_VOL",side,i,i,entry,stop,bars[i].t,boundary,vr))
        # Retest: planned limit exactly at broken boundary. Stop uses triangle opposite structure buffer.
        rentry=boundary
        if side=="LONG": rstop=min(tri.lower_at_detect-buf, boundary-0.5*a[i])
        else: rstop=max(tri.upper_at_detect+buf, boundary+0.5*a[i])
        rrisk=abs(rentry-rstop)
        if rentry>0 and rrisk>0 and 0.004<=rrisk/rentry<=0.08:
            out.append(Signal(sym,tri.kind,"4B_RETEST",side,i,i,rentry,rstop,bars[i].t,boundary,vr))
            if vr>=VOLUME_MULT:
                out.append(Signal(sym,tri.kind,"4B_RETEST_VOL",side,i,i,rentry,rstop,bars[i].t,boundary,vr))
        cooldown[key]=i
    return out

def segment(t):
    if t<ms(DISC_END):return "discovery"
    if t<ms(VAL_END):return "validation"
    return "final_holdout"

def simulate_direct(sig,bars,rr):
    ei=sig.breakout_i+1; entry=sig.planned_entry; risk=abs(entry-sig.stop)
    target=entry+rr*risk if sig.side=="LONG" else entry-rr*risk
    gross=None; outcome="TIME"; last=entry
    for k in range(ei,min(len(bars),ei+HOLD_HOURS)):
        b=bars[k]; last=b.c
        # adverse first
        if (sig.side=="LONG" and b.l<=sig.stop) or (sig.side=="SHORT" and b.h>=sig.stop):
            gross=-1.0; outcome="SL"; break
        if (sig.side=="LONG" and b.h>=target) or (sig.side=="SHORT" and b.l<=target):
            gross=rr; outcome="TP"; break
    if gross is None:
        gross=(last-entry)/risk if sig.side=="LONG" else (entry-last)/risk
        gross=max(-1.0,min(rr,gross))
    net=gross-COST_RATE*entry/risk
    return {"filled":True,"fill_delay_h":1,"order_state":"FILLED","gross_r":gross,"net_r":net,"outcome":outcome}

def simulate_retest(sig,bars,rr,ttl=RETEST_TTL_H):
    start=sig.breakout_i+1; entry=sig.planned_entry; risk=abs(entry-sig.stop)
    intended1=entry+risk if sig.side=="LONG" else entry-risk
    fill_i=None; state="EXPIRED"; stale_touch=False
    for k in range(start,min(len(bars),start+ttl)):
        b=bars[k]
        touched=(b.l<=entry if sig.side=="LONG" else b.h>=entry)
        moved=(b.h>=intended1 if sig.side=="LONG" else b.l<=intended1)
        invalid=(b.c<=sig.stop if sig.side=="LONG" else b.c>=sig.stop)
        # If same bar both touch and moved, conservative assumption: touch may fill first.
        if touched: fill_i=k; state="FILLED"; break
        if invalid: state="INVALIDATED"; break
        if moved: state="MOVED_WITHOUT_FILL"; break
    if fill_i is None:
        # audit later touches without converting them into fills
        for k in range(start+ttl,min(len(bars),start+ttl+STALE_AUDIT_H)):
            b=bars[k]
            if (b.l<=entry if sig.side=="LONG" else b.h>=entry):
                stale_touch=True; break
        return {"filled":False,"fill_delay_h":None,"order_state":state,"stale_touch":stale_touch,
                "gross_r":0.0,"net_r":0.0,"outcome":"NO_FILL"}
    target=entry+rr*risk if sig.side=="LONG" else entry-rr*risk
    gross=None; outcome="TIME"; last=entry
    for k in range(fill_i,min(len(bars),fill_i+HOLD_HOURS)):
        b=bars[k]; last=b.c
        if (sig.side=="LONG" and b.l<=sig.stop) or (sig.side=="SHORT" and b.h>=sig.stop):
            gross=-1.0; outcome="SL"; break
        if (sig.side=="LONG" and b.h>=target) or (sig.side=="SHORT" and b.l<=target):
            gross=rr; outcome="TP"; break
    if gross is None:
        gross=(last-entry)/risk if sig.side=="LONG" else (entry-last)/risk
        gross=max(-1.0,min(rr,gross))
    net=gross-COST_RATE*entry/risk
    return {"filled":True,"fill_delay_h":fill_i-sig.breakout_i,"order_state":"FILLED","stale_touch":False,
            "gross_r":gross,"net_r":net,"outcome":outcome}

def metrics(rows,per_signal=False):
    if not rows:return {"signals":0,"filled":0,"fill_rate":None,"avg_r":None,"pf":None,"sum_r":0.0,"max_dd_r":0.0}
    filled=[r for r in rows if r["filled"]]
    vals=[r["net_r"] for r in (rows if per_signal else filled)]
    eq=peak=dd=0.0
    for x in vals:
        eq+=x; peak=max(peak,eq); dd=max(dd,peak-eq)
    gains=sum(x for x in vals if x>0); losses=-sum(x for x in vals if x<0)
    return {
        "signals":len(rows),"filled":len(filled),"fill_rate":len(filled)/len(rows),
        "win_rate":sum(r["net_r"]>0 for r in filled)/len(filled) if filled else None,
        "avg_r":sum(vals)/len(vals) if vals else None,
        "pf":gains/losses if losses>0 else None,"sum_r":sum(vals),"max_dd_r":dd,
        "moved_without_fill":sum(r.get("order_state")=="MOVED_WITHOUT_FILL" for r in rows),
        "invalidated":sum(r.get("order_state")=="INVALIDATED" for r in rows),
        "expired":sum(r.get("order_state")=="EXPIRED" for r in rows),
        "stale_touches":sum(bool(r.get("stale_touch")) for r in rows),
        "median_fill_delay_h":median([r.get("fill_delay_h") for r in filled if r.get("fill_delay_h") is not None]),
    }

def main():
    OUTDIR.mkdir(parents=True,exist_ok=True)
    rows=[]; coverage={}; errors=[]
    for n,sym in enumerate(SYMBOLS,1):
        try:
            print(f"[{n}/{len(SYMBOLS)}] {sym} loading",flush=True)
            bars=load_1h(sym); sigs=detect_signals(sym,bars)
            coverage[sym]={"bars":len(bars),"signals":len(sigs)}
            print(f"{sym}: bars={len(bars)} signals={len(sigs)}",flush=True)
            for s in sigs:
                for rr in RRS:
                    sim=simulate_direct(s,bars,rr) if s.variant.startswith("4A") else simulate_retest(s,bars,rr)
                    row=asdict(s); row.update(sim); row["rr"]=rr; row["segment"]=segment(s.signal_t)
                    rows.append(row)
        except Exception as exc:
            errors.append({"symbol":sym,"error":repr(exc)}); print(f"ERROR {sym}: {exc!r}",flush=True)
    variants=sorted({r["variant"] for r in rows}); kinds=sorted({r["kind"] for r in rows})
    report={
        "generated_at_utc":datetime.now(timezone.utc).isoformat(),"research_only":True,"order_placement":False,
        "window":{"start":START.isoformat(),"discovery_end":DISC_END.isoformat(),"validation_end":VAL_END.isoformat(),"end":END.isoformat()},
        "symbols":list(SYMBOLS),"cost_rate":COST_RATE,"volume_mult":VOLUME_MULT,"retest_ttl_h":RETEST_TTL_H,
        "errors":errors,"coverage":coverage,"rows":len(rows),"results":{},"ttl_sensitivity":{},"robust_shortlist":[],
    }
    for v in variants:
        report["results"][v]={}
        for rr in RRS:
            report["results"][v][str(rr)]={}
            for seg in ("discovery","validation","final_holdout"):
                xs=[r for r in rows if r["variant"]==v and r["rr"]==rr and r["segment"]==seg]
                report["results"][v][str(rr)][seg]={"filled_metrics":metrics(xs,False),"per_signal_metrics":metrics(xs,True)}
            # compact robustness gate; exploratory only
            a=report["results"][v][str(rr)]
            vals=[a[s]["per_signal_metrics"].get("avg_r") for s in ("discovery","validation","final_holdout")]
            ns=[a[s]["per_signal_metrics"].get("signals",0) for s in ("discovery","validation","final_holdout")]
            if all(x is not None and x>0 for x in vals) and min(ns)>=20:
                report["robust_shortlist"].append({"variant":v,"rr":rr,"avg_r_per_signal":vals,"signals":ns})
    # Retest TTL sensitivity at rr=1.5, using same signals but recomputed fill logic.
    for ttl in (4,8,12):
        bucket=[]
        for sym in SYMBOLS:
            try:
                bars=load_1h(sym); sigs=[s for s in detect_signals(sym,bars) if s.variant.startswith("4B")]
                for s in sigs:
                    z=asdict(s); z.update(simulate_retest(s,bars,1.5,ttl=ttl)); z["segment"]=segment(s.signal_t); bucket.append(z)
            except Exception: pass
        report["ttl_sensitivity"][str(ttl)]={v:metrics([r for r in bucket if r["variant"]==v],True) for v in sorted({r["variant"] for r in bucket})}
    # By triangle type / side summary at primary 1.5R.
    report["by_kind_side"]={}
    for v in variants:
        report["by_kind_side"][v]={}
        for k in kinds:
            for side in ("LONG","SHORT"):
                xs=[r for r in rows if r["variant"]==v and r["rr"]==1.5 and r["kind"]==k and r["side"]==side]
                if xs: report["by_kind_side"][v][f"{k}_{side}"]=metrics(xs,True)
    (OUTDIR/"summary.json").write_text(json.dumps(report,indent=2,sort_keys=True),encoding="utf-8")
    with (OUTDIR/"rows.csv").open("w",newline="",encoding="utf-8") as f:
        if rows:
            w=csv.DictWriter(f,fieldnames=sorted(rows[0].keys())); w.writeheader(); w.writerows(rows)
    print(json.dumps({"errors":errors,"rows":len(rows),"robust_shortlist":report["robust_shortlist"]},indent=2),flush=True)
    return 0 if not errors else 2

if __name__=="__main__": raise SystemExit(main())
