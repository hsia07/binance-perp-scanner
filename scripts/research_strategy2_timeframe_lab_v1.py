#!/usr/bin/env python3
"""Strategy 2 Timeframe Lab v1 — BTC/ETH only, research only.

Compare 1D control vs 12H vs 4H HTF structure while keeping 1H liquidity sweep,
1H BOS confirmation, midpoint LIMIT, 8h TTL, structural stop, and 2R fixed.

Candidate selection uses ONLY 2022-01-01..2026-09-01. A single 12H/4H candidate
per side is then evaluated on the temporally earlier 2020-01-01..2022-01-01 window.
That replication window is disjoint from timeframe selection, but not fully pristine
at the Strategy-family level because Daily Strategy 2 was previously inspected there.
"""
from __future__ import annotations
import json, statistics
from datetime import datetime, timezone
from pathlib import Path

import scripts.research_strategy2_htf_fib_v1 as base
import scripts.research_strategy2_liq_fib_sr_v2 as s2

OUT = Path('backtest_results/strategy2_timeframe_lab_v1')
SYMBOLS = ('BTCUSDT','ETHUSDT')
SIDES = ('LONG','SHORT')
HTFS = (24,12,4)
TTL_H = 8
RR = 2.0
LOAD_START = datetime(2019,9,1,tzinfo=timezone.utc)
REP_START = datetime(2020,1,1,tzinfo=timezone.utc)
REP_END = datetime(2022,1,1,tzinfo=timezone.utc)
SEL_START = datetime(2022,1,1,tzinfo=timezone.utc)
SEL_END = datetime(2026,9,1,tzinfo=timezone.utc)

def ms(d): return int(d.timestamp()*1000)

def aggregate_h(bars,hours):
    step = hours*3600*1000
    groups = {}
    for b in bars: groups.setdefault((b.t//step)*step,[]).append(b)
    out=[]
    for t in sorted(groups):
        xs=sorted(groups[t],key=lambda x:x.t)
        if len(xs)!=hours: continue
        out.append(base.DayBar(t,xs[0].o,max(x.h for x in xs),min(x.l for x in xs),xs[-1].c,sum(x.qv for x in xs)))
    return out

def idx_before(htf,t,hours):
    bucket=(t//(hours*3600*1000))*(hours*3600*1000)
    lo,hi=0,len(htf)
    while lo<hi:
        m=(lo+hi)//2
        if htf[m].t<bucket: lo=m+1
        else: hi=m
    return lo-1 if lo>0 else None

def confirmed(flags,known_i,r=2):
    return [p for p in range(2,min(len(flags)-2,known_i-r+1)) if flags[p]]

def latest_level(flags,known_i,max_age):
    xs=[x for x in confirmed(flags,known_i) if known_i-x<=max_age]
    return xs[-1] if xs else None

def latest_up_impulse(htf,ph,pl,known_i,atr,max_age):
    highs=confirmed(ph,known_i); lows=confirmed(pl,known_i)
    for h in reversed(highs):
        prior=[x for x in lows if x<h]
        if not prior: continue
        l=prior[-1]; a=atr[h]
        if a and htf[h].h-htf[l].l>=2*a and h-l<=max_age: return l,h
    return None

def latest_down_impulse(htf,ph,pl,known_i,atr,max_age):
    lows=confirmed(pl,known_i); highs=confirmed(ph,known_i)
    for l in reversed(lows):
        prior=[x for x in highs if x<l]
        if not prior: continue
        h=prior[-1]; a=atr[l]
        if a and htf[h].h-htf[l].l>=2*a and l-h<=max_age: return h,l
    return None

def detect(symbol,bars,hours):
    htf=aggregate_h(bars,hours)
    if len(htf)<80: return []
    atrt=base.atr_days(htf); atrh=base.atr_hours(bars); ph,pl=base.pivots(htf)
    out=[]; last={}; max_age=max(30,int((90*24)/hours))
    for i in range(24*90,len(bars)-150):
        hi=idx_before(htf,bars[i].t,hours)
        if hi is None or hi<60 or atrt[hi] is None or atrh[i] is None: continue
        ah=float(atrh[i]); at=float(atrt[hi])
        if ah<=0 or at<=0: continue
        for side in SIDES:
            if side=='LONG':
                si=latest_level(pl,hi,max_age)
                if si is None: continue
                sr=htf[si].l; sr_half=max(.25*at,.004*sr); sr_zone=(sr-sr_half,sr+sr_half)
                imp=latest_up_impulse(htf,ph,pl,hi,atrt,max_age); fib=None
                if imp:
                    li,hh=imp; low,high=htf[li].l,htf[hh].h; rng=high-low
                    if rng>0: fib=(high-.786*rng,high-.50*rng)
                pool=s2.liquidity_pool(bars,i,side,ah,sr,sr_half)
                if not pool: continue
                liq,n=pool; lhalf=max(.25*ah,.0015*liq); lz=(liq-lhalf,liq+lhalf)
                if not s2.intersect([sr_zone,lz]) or not (bars[i].l<liq and bars[i].c>liq): continue
                if liq-bars[i].l>max(1.5*ah,.02*liq): continue
                extreme=bars[i].l; conf=None
                for j in range(i,min(i+9,len(bars)-130)):
                    if bars[j].c<extreme: break
                    if base.bullish_bos3(bars,j): conf=j; break
            else:
                ri=latest_level(ph,hi,max_age)
                if ri is None: continue
                sr=htf[ri].h; sr_half=max(.25*at,.004*sr); sr_zone=(sr-sr_half,sr+sr_half)
                imp=latest_down_impulse(htf,ph,pl,hi,atrt,max_age); fib=None
                if imp:
                    hh,li=imp; high,low=htf[hh].h,htf[li].l; rng=high-low
                    if rng>0: fib=(low+.50*rng,low+.786*rng)
                pool=s2.liquidity_pool(bars,i,side,ah,sr,sr_half)
                if not pool: continue
                liq,n=pool; lhalf=max(.25*ah,.0015*liq); lz=(liq-lhalf,liq+lhalf)
                if not s2.intersect([sr_zone,lz]) or not (bars[i].h>liq and bars[i].c<liq): continue
                if bars[i].h-liq>max(1.5*ah,.02*liq): continue
                extreme=bars[i].h; conf=None
                for j in range(i,min(i+9,len(bars)-130)):
                    if bars[j].c>extreme: break
                    if s2.bearish_bos3(bars,j): conf=j; break
            if conf is None or fib is None: continue
            ov=s2.intersect([sr_zone,lz,fib])
            if not ov: continue
            if conf-last.get(side,-999999)<24: continue
            entry=(ov[0]+ov[1])/2; ac=float(atrh[conf] or ah)
            if side=='LONG':
                if bars[conf].c<=entry: continue
                stop=extreme-max(.25*ac,.0015*entry); risk=entry-stop
            else:
                if bars[conf].c>=entry: continue
                stop=extreme+max(.25*ac,.0015*entry); risk=stop-entry
            if risk<=0 or entry<=0: continue
            rp=risk/entry
            if not (.003<=rp<=.08): continue
            out.append(s2.Signal(symbol,'2C_SR_LIQ_FIB',side,i,conf,bars[conf].t,entry,stop,rp,sr,sr_zone[0],sr_zone[1],liq,n,fib[0],fib[1],ov[0],ov[1],extreme))
            last[side]=conf
    return out

def metrics(rows):
    sig=len(rows); filled=[r for r in rows if r['filled']]; vals=[r['net_r'] for r in filled]
    gp=sum(x for x in vals if x>0); gl=-sum(x for x in vals if x<0); eq=peak=dd=0.0
    for r in sorted(filled,key=lambda x:x['signal_t']):
        eq+=r['net_r']; peak=max(peak,eq); dd=max(dd,peak-eq)
    return {'signals':sig,'filled':len(filled),'fill_rate':len(filled)/sig if sig else None,'avg_r_filled':statistics.mean(vals) if vals else None,'avg_r_per_signal':sum(vals)/sig if sig else None,'pf':gp/gl if gl>0 else None,'sum_r':sum(vals),'max_dd_r':dd}

def summarize(rows,start,end):
    xs=[r for r in rows if ms(start)<=r['signal_t']<ms(end)]
    return {'full':metrics(xs),'by_symbol':{s:metrics([r for r in xs if r['symbol']==s]) for s in SYMBOLS}}

def select_candidate(results,side):
    eligible=[]
    for h in (12,4):
        m=results[str(h)][side]['selection']['full']; by=results[str(h)][side]['selection']['by_symbol']
        if m['filled']>=20 and (m['avg_r_per_signal'] or -999)>0 and (m['pf'] or 0)>1.05 and all((by[s]['avg_r_per_signal'] or -999)>=0 for s in SYMBOLS):
            eligible.append((m['avg_r_per_signal'],m['filled'],h))
    if not eligible: return None
    eligible.sort(reverse=True); return eligible[0][2]

def replication_status(rep):
    f=rep['full']; by=rep['by_symbol']
    if f['signals']<20 or f['filled']<8 or any(by[s]['signals']<5 or by[s]['filled']<2 for s in SYMBOLS): return 'INSUFFICIENT'
    ok=(f['avg_r_per_signal'] or -999)>0 and (f['pf'] or 0)>1.10 and all((by[s]['avg_r_per_signal'] or -999)>=0 for s in SYMBOLS)
    return 'PASS' if ok else 'FAIL'

def main():
    OUT.mkdir(parents=True,exist_ok=True)
    base.START=LOAD_START; base.END=SEL_END; base.CACHE=Path('.research_cache/strategy2_timeframe_lab_v1')
    bars={}; errors=[]
    for s in SYMBOLS:
        try: bars[s]=base.load_1h(s); print(s,len(bars[s]),flush=True)
        except Exception as e: errors.append({'symbol':s,'error':repr(e)})
    rows=[]
    for h in HTFS:
        for s,b in bars.items():
            sigs=detect(s,b,h); print(f'{h}H {s} signals={len(sigs)}',flush=True)
            for sig in sigs:
                if not (ms(REP_START)<=sig.signal_t<ms(SEL_END)): continue
                fs=s2.fill_status(sig,b,TTL_H)
                r={'htf_h':h,'symbol':s,'side':sig.side,'signal_t':sig.signal_t,'filled':fs['status']=='FILLED','status':fs['status'],'net_r':0.0}
                if r['filled']: r.update(s2.simulate_filled(sig,b,int(fs['fill_i']),RR))
                rows.append(r)
    results={}
    for h in HTFS:
        results[str(h)]={}
        for side in SIDES:
            sleeve=[r for r in rows if r['htf_h']==h and r['side']==side]
            results[str(h)][side]={'selection':summarize(sleeve,SEL_START,SEL_END),'replication':summarize(sleeve,REP_START,REP_END)}
    selected={}; verdict={}
    for side in SIDES:
        h=select_candidate(results,side); selected[side]=h
        verdict[side]='NO_CANDIDATE' if h is None else replication_status(results[str(h)][side]['replication'])
    report={'strategy':'Strategy 2 Timeframe Lab v1','research_only':True,'order_placement':False,'domain':list(SYMBOLS),'htf_hours':list(HTFS),'selection_window':[SEL_START.isoformat(),SEL_END.isoformat()],'replication_window':[REP_START.isoformat(),REP_END.isoformat()],'selection_rule':'Among 12H/4H separately per side: >=20 fills, AvgR/signal>0, PF>1.05, BTC and ETH each nonnegative AvgR/signal; rank by AvgR/signal then fills. 1D is control only.','replication_rule':'PASS if >=20 signals, >=8 fills, BTC/ETH each >=5 signals and >=2 fills, pooled AvgR/signal>0, PF>1.10, BTC/ETH each nonnegative AvgR/signal; otherwise FAIL/INSUFFICIENT.','selected_candidate_htf_h':selected,'replication_verdict':verdict,'results':results,'errors':errors,'notes':['This isolates HTF structure timeframe only; sweep and confirmation remain 1H.','If 4H is promising, a separate phase may test 15m confirmation.','2020-2021 is disjoint from timeframe selection but not fully pristine at the Strategy-family level because Daily Strategy 2 was previously inspected there.','No exchange orders.']}
    (OUT/'summary.json').write_text(json.dumps(report,indent=2,sort_keys=True),encoding='utf-8')
    print(json.dumps({'selected':selected,'verdict':verdict,'errors':errors},indent=2),flush=True)
    return 0 if not errors else 2
if __name__=='__main__': raise SystemExit(main())
