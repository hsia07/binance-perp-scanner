#!/usr/bin/env python3
"""Ten-strategy causal discovery batch v1.

RESEARCH ONLY. NO ORDER PLACEMENT.

Runs ten distinct hypotheses under one shared data/split/cost harness. The final
holdout is only reported for strategies that pass both discovery and validation.
No parameter optimizer is present; thresholds are frozen in the research spec.
"""
from __future__ import annotations

import csv, json, math, statistics, time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import requests

BASE = "https://fapi.binance.com"
HOUR_MS = 3600_000
OUTDIR = Path("backtest_results/strategy_batch_10_v1")
SPEC_PATH = Path("research_specs/strategy_batch_10_v1.json")
START = int(datetime(2023, 8, 1, tzinfo=timezone.utc).timestamp() * 1000)
DISC = int(datetime(2023, 9, 13, tzinfo=timezone.utc).timestamp() * 1000)
VAL = int(datetime(2024, 9, 13, tzinfo=timezone.utc).timestamp() * 1000)
FINAL = int(datetime(2025, 9, 13, tzinfo=timezone.utc).timestamp() * 1000)
END = int(datetime(2026, 9, 12, tzinfo=timezone.utc).timestamp() * 1000)
TOP_N = 30
MIN_QV = 20_000_000.0
BASE_COST = 0.001

@dataclass
class Bar:
    t:int; o:float; h:float; l:float; c:float; qv:float


def get_json(sess, path, params=None, retries=6):
    for attempt in range(retries):
        try:
            r = sess.get(BASE + path, params=params, timeout=30)
            if r.status_code == 200:
                return r.json()
            if r.status_code in (418, 429) or r.status_code >= 500:
                time.sleep(min(20.0, 1.2 * (2 ** attempt))); continue
            raise RuntimeError(f"{path} HTTP {r.status_code}: {r.text[:180]}")
        except requests.RequestException:
            if attempt == retries - 1: raise
            time.sleep(min(10.0, 1.0 * (2 ** attempt)))
    raise RuntimeError("request retries exhausted")


def universe(sess):
    info = get_json(sess, "/fapi/v1/exchangeInfo")
    ticks = get_json(sess, "/fapi/v1/ticker/24hr")
    qv = {x["symbol"]:float(x.get("quoteVolume") or 0) for x in ticks}
    out=[]
    for s in info.get("symbols",[]):
        sym=s.get("symbol")
        if sym=="BTCUSDT": continue
        if s.get("status")!="TRADING" or s.get("contractType")!="PERPETUAL" or s.get("quoteAsset")!="USDT": continue
        if qv.get(sym,0)<MIN_QV: continue
        out.append((qv[sym],sym,int(s.get("onboardDate") or START)))
    out.sort(reverse=True)
    return out[:TOP_N]


def fetch_1h(sess,sym,start,end):
    out=[]; cur=start
    while cur<end:
        d=get_json(sess,"/fapi/v1/klines",{"symbol":sym,"interval":"1h","startTime":cur,"endTime":end-1,"limit":1500})
        if not d: break
        out += [Bar(int(x[0]),float(x[1]),float(x[2]),float(x[3]),float(x[4]),float(x[7])) for x in d]
        nxt=int(d[-1][0])+HOUR_MS
        if nxt<=cur: break
        cur=nxt; time.sleep(.06)
        if len(d)<1500: break
    z={b.t:b for b in out if start<=b.t<end}
    return [z[t] for t in sorted(z)]


def fetch_funding(sess,sym,start,end):
    out=[]; cur=start
    while cur<end:
        d=get_json(sess,"/fapi/v1/fundingRate",{"symbol":sym,"startTime":cur,"endTime":end-1,"limit":1000})
        if not d: break
        for x in d: out.append((int(x["fundingTime"]),float(x["fundingRate"])))
        nxt=int(d[-1]["fundingTime"])+1
        if nxt<=cur: break
        cur=nxt; time.sleep(.04)
        if len(d)<1000: break
    return {t:r for t,r in out if start<=t<end}


def split_name(t):
    if DISC<=t<VAL:return "discovery"
    if VAL<=t<FINAL:return "validation"
    if FINAL<=t<END:return "final"
    return None


def atr14(b):
    tr=[]; out=[None]*len(b)
    for i,x in enumerate(b):
        p=b[i-1].c if i else x.c
        tr.append(max(x.h-x.l,abs(x.h-p),abs(x.l-p)))
        if i>=13: out[i]=sum(tr[i-13:i+1])/14
    return out


def ema(vals,n):
    if not vals:return []
    a=2/(n+1); out=[vals[0]]
    for x in vals[1:]: out.append(a*x+(1-a)*out[-1])
    return out


def median_prior(vals,i,n):
    lo=max(0,i-n); arr=vals[lo:i]
    return statistics.median(arr) if arr else None


def std(vals):
    return statistics.pstdev(vals) if len(vals)>=2 else 0.0


def hourly_returns(b):
    r=[0.0]*len(b)
    for i in range(1,len(b)): r[i]=b[i].c/b[i-1].c-1 if b[i-1].c else 0.0
    return r


def mkrow(strategy,sym,t,side,gross_r,risk_ret,cost_mult=1.0,meta=None):
    return {"strategy":strategy,"symbol":sym,"entry_t":t,"split":split_name(t),"side":side,
            "gross_r":gross_r,"risk_return":risk_ret,"cost_mult":cost_mult,
            "meta":json.dumps(meta or {},sort_keys=True,separators=(",",":"))}


def sim_dir(strategy,sym,b,ei,side,stop,target,max_hold,meta=None):
    if ei>=len(b):return None
    e=b[ei].o
    risk=(e-stop) if side=="LONG" else (stop-e)
    reward=(target-e) if side=="LONG" else (e-target)
    if e<=0 or risk<=0 or reward<=0:return None
    rr=reward/risk; end=min(len(b)-1,ei+max_hold)
    gross=None
    for j in range(ei,end+1):
        x=b[j]
        if side=="LONG":
            if x.l<=stop: gross=-1.0; break
            if x.h>=target: gross=rr; break
        else:
            if x.h>=stop: gross=-1.0; break
            if x.l<=target: gross=rr; break
    if gross is None:
        gross=((b[end].c-e)/risk) if side=="LONG" else ((e-b[end].c)/risk)
        gross=max(-1.0,min(rr,gross))
    return mkrow(strategy,sym,b[ei].t,side,gross,risk/e,1.0,meta)


def causal_beta_pair(alt,btc):
    am={x.t:x for x in alt}; bm={x.t:x for x in btc}; ts=sorted(set(am)&set(bm))
    if len(ts)<800:return [],[]
    ac=[am[t].c for t in ts]; bc=[bm[t].c for t in ts]; ao=[am[t].o for t in ts]; bo=[bm[t].o for t in ts]
    xr=[0.0]*len(ts); yr=[0.0]*len(ts)
    for i in range(1,len(ts)):
        xr[i]=bc[i]/bc[i-1]-1; yr[i]=ac[i]/ac[i-1]-1
    under=[]; over=[]; last_u=last_o=-999
    for i in range(730,len(ts)-14):
        if split_name(ts[i+1]) is None: continue
        lo=i-4-720; hi=i-4
        if lo<1: continue
        xs=xr[lo:hi]; ys=yr[lo:hi]
        vx=statistics.pvariance(xs)
        if vx<=1e-12: continue
        cov=sum((x-statistics.mean(xs))*(y-statistics.mean(ys)) for x,y in zip(xs,ys))/len(xs)
        vy=statistics.pvariance(ys)
        if vy<=1e-12:continue
        beta=cov/vx; corr=cov/math.sqrt(vx*vy)
        if not (.30<=beta<=2.5 and corr>=.35):continue
        btc4=bc[i]/bc[i-4]-1
        if abs(btc4)<.02:continue
        alt4=ac[i]/ac[i-4]-1; resid=alt4-beta*btc4; sig=max(1e-6,math.sqrt(vy)*2); z=resid/sig
        def pairrow(name,side_sign):
            ei=i+1; ae,be=ao[ei],bo[ei]; risk=max(.5*abs(resid),.003); end=min(len(ts)-1,ei+12); g=0.0
            for j in range(ei,end+1):
                pr=side_sign*((ac[j]/ae-1)-beta*(bc[j]/be-1)); g=pr
                if pr<=-risk:g=-risk;break
                if pr>=risk:g=risk;break
            return mkrow(name,am[ts[ei]].__class__.__name__ if False else "PAIR",ts[ei],"LONG_REL" if side_sign>0 else "SHORT_REL",g/risk,risk,2.0,
                         {"alt":alt[0].t if False else "","beta":beta,"corr":corr,"z":z,"btc4":btc4,"resid":resid})
        if btc4>0 and z<=-1 and i-last_u>=12: under.append(pairrow("S01_LEAD_LAG_CATCHUP",1)); last_u=i
        elif btc4<0 and z>=1 and i-last_u>=12: under.append(pairrow("S01_LEAD_LAG_CATCHUP",-1)); last_u=i
        if z>=1.25 and i-last_o>=12: over.append(pairrow("S02_LEAD_LAG_OVERREACTION_FADE",-1)); last_o=i
        elif z<=-1.25 and i-last_o>=12: over.append(pairrow("S02_LEAD_LAG_OVERREACTION_FADE",1)); last_o=i
    return under,over


def directional_strategies(sym,b,funding):
    rows=[]
    if len(b)<800:return rows
    atr=atr14(b); closes=[x.c for x in b]; rets=hourly_returns(b); e168=ema(closes,168); qvs=[x.qv for x in b]
    idx={x.t:i for i,x in enumerate(b)}
    last={k:-9999 for k in ("S03","S04","S05","S06","S07","S08","S09")}
    for i in range(720,len(b)-50):
        if split_name(b[i+1].t) is None or not atr[i] or atr[i]<=0:continue
        a=atr[i]; x=b[i]; rng=max(x.h-x.l,1e-12); body=abs(x.c-x.o); uw=x.h-max(x.o,x.c); lw=min(x.o,x.c)-x.l
        # S03: 20d extreme sweep and reclaim.
        if i-last["S03"]>=24:
            ph=max(z.h for z in b[i-480:i]); pl=min(z.l for z in b[i-480:i])
            if x.h>ph and x.c<ph and uw/rng>=.35:
                e=b[i+1].o; st=x.h+.15*a; r=st-e
                if r>0:
                    q=sim_dir("S03_LIQUIDITY_SWEEP_RECLAIM",sym,b,i+1,"SHORT",st,e-1.5*r,30,{"sweep":"high"})
                    if q:rows.append(q);last["S03"]=i
            elif x.l<pl and x.c>pl and lw/rng>=.35:
                e=b[i+1].o; st=x.l-.15*a; r=e-st
                if r>0:
                    q=sim_dir("S03_LIQUIDITY_SWEEP_RECLAIM",sym,b,i+1,"LONG",st,e+1.5*r,30,{"sweep":"low"})
                    if q:rows.append(q);last["S03"]=i
        # S04: 20d Donchian + volume + 7d trend.
        if i-last["S04"]>=24:
            ph=max(z.h for z in b[i-480:i]); pl=min(z.l for z in b[i-480:i]); medq=median_prior(qvs,i,720) or 0; trend=closes[i]/closes[i-168]-1
            if medq and x.c>ph and x.qv>=1.8*medq and trend>=.05:
                e=b[i+1].o; st=e-1.25*a; q=sim_dir("S04_DONCHIAN_VOLUME_BREAKOUT",sym,b,i+1,"LONG",st,e+2.0*(e-st),36,{"trend7d":trend})
                if q:rows.append(q);last["S04"]=i
            elif medq and x.c<pl and x.qv>=1.8*medq and trend<=-.05:
                e=b[i+1].o; st=e+1.25*a; q=sim_dir("S04_DONCHIAN_VOLUME_BREAKOUT",sym,b,i+1,"SHORT",st,e-2.0*(st-e),36,{"trend7d":trend})
                if q:rows.append(q);last["S04"]=i
        # S05: 7d EMA stretch + rejection.
        if i-last["S05"]>=18:
            dev=(x.c-e168[i])/a
            if dev>=3 and uw/rng>=.30 and x.c<x.o:
                e=b[i+1].o; st=x.h+.15*a; risk=st-e; tgt=e168[i]
                if risk>0 and e-tgt>=1.25*risk:
                    q=sim_dir("S05_EMA_STRETCH_REVERSION",sym,b,i+1,"SHORT",st,tgt,48,{"dev_atr":dev})
                    if q:rows.append(q);last["S05"]=i
            elif dev<=-3 and lw/rng>=.30 and x.c>x.o:
                e=b[i+1].o; st=x.l-.15*a; risk=e-st; tgt=e168[i]
                if risk>0 and tgt-e>=1.25*risk:
                    q=sim_dir("S05_EMA_STRETCH_REVERSION",sym,b,i+1,"LONG",st,tgt,48,{"dev_atr":dev})
                    if q:rows.append(q);last["S05"]=i
        # S06: low 7d realised vol relative to prior 30d, then 48h break.
        if i-last["S06"]>=24:
            v7=std(rets[i-168:i]); v30=std(rets[i-720:i-168]); hi48=max(z.h for z in b[i-48:i]); lo48=min(z.l for z in b[i-48:i])
            if v30>0 and v7<=.60*v30 and x.c>hi48:
                e=b[i+1].o; st=e-a; q=sim_dir("S06_VOL_COMPRESSION_EXPANSION",sym,b,i+1,"LONG",st,e+1.8*(e-st),36,{"v7_v30":v7/v30})
                if q:rows.append(q);last["S06"]=i
            elif v30>0 and v7<=.60*v30 and x.c<lo48:
                e=b[i+1].o; st=e+a; q=sim_dir("S06_VOL_COMPRESSION_EXPANSION",sym,b,i+1,"SHORT",st,e-1.8*(st-e),36,{"v7_v30":v7/v30})
                if q:rows.append(q);last["S06"]=i
        # S07: volume climax + rejection wick.
        if i-last["S07"]>=18:
            medq=median_prior(qvs,i,720) or 0
            if medq and x.qv>=4*medq and rng>=2*a and uw/rng>=.45 and x.c<=x.l+.45*rng:
                e=b[i+1].o; st=x.h+.10*a; r=st-e
                if r>0:
                    q=sim_dir("S07_VOLUME_CLIMAX_REVERSAL",sym,b,i+1,"SHORT",st,e-1.35*r,24,{"qv_mult":x.qv/medq})
                    if q:rows.append(q);last["S07"]=i
            elif medq and x.qv>=4*medq and rng>=2*a and lw/rng>=.45 and x.c>=x.h-.45*rng:
                e=b[i+1].o; st=x.l-.10*a; r=e-st
                if r>0:
                    q=sim_dir("S07_VOLUME_CLIMAX_REVERSAL",sym,b,i+1,"LONG",st,e+1.35*r,24,{"qv_mult":x.qv/medq})
                    if q:rows.append(q);last["S07"]=i
    # Funding strategies trigger only on observed funding timestamps.
    for t,rate in funding.items():
        i=idx.get(t)
        if i is None or i<200 or i+1>=len(b) or split_name(b[i+1].t) is None or not atr[i]:continue
        a=atr[i]; e=b[i+1].o
        if abs(rate)>=.0005 and i-last["S08"]>=8:
            if rate>0:
                st=e+1.4*a; q=sim_dir("S08_FUNDING_EXTREME_CONTRARIAN",sym,b,i+1,"SHORT",st,e-1.5*(st-e),16,{"funding":rate})
            else:
                st=e-1.4*a; q=sim_dir("S08_FUNDING_EXTREME_CONTRARIAN",sym,b,i+1,"LONG",st,e+1.5*(e-st),16,{"funding":rate})
            if q:rows.append(q);last["S08"]=i
        if i>=8 and abs(rate)>=.0003 and i-last["S09"]>=8:
            p8=b[i].c/b[i-8].c-1
            q=None
            if rate>0 and p8>=.04:
                st=e+1.25*a; q=sim_dir("S09_FUNDING_PRICE_DIVERGENCE",sym,b,i+1,"SHORT",st,e-1.75*(st-e),20,{"funding":rate,"p8":p8})
            elif rate<0 and p8<=-.04:
                st=e-1.25*a; q=sim_dir("S09_FUNDING_PRICE_DIVERGENCE",sym,b,i+1,"LONG",st,e+1.75*(e-st),20,{"funding":rate,"p8":p8})
            if q:rows.append(q);last["S09"]=i
    return rows


def cross_sectional(data):
    maps={s:{x.t:i for i,x in enumerate(b)} for s,b in data.items()}; common=sorted(set.intersection(*(set(m) for m in maps.values()))) if data else []
    rows=[]
    for t in common:
        dt=datetime.fromtimestamp(t/1000,tz=timezone.utc)
        if dt.hour!=0:continue
        vals=[]
        for s,b in data.items():
            i=maps[s][t]
            if i<24 or i+12>=len(b):continue
            r=b[i].c/b[i-24].c-1
            vals.append((r,s,i))
        if len(vals)<12:continue
        disp=std([x[0] for x in vals])
        if disp<.04:continue
        vals.sort(); longs=vals[:3]; shorts=vals[-3:]
        longret=[];shortret=[]
        for _,s,i in longs:
            b=data[s]; longret.append(b[i+12].c/b[i+1].o-1)
        for _,s,i in shorts:
            b=data[s]; shortret.append(b[i+1].o/b[i+12].c-1)
        pair=(statistics.mean(longret)+statistics.mean(shortret))/2
        risk=max(.5*disp,.02)
        rows.append(mkrow("S10_CROSS_SECTIONAL_DISPERSION_FADE","BASKET",t+HOUR_MS,"MARKET_NEUTRAL",pair/risk,risk,2.0,{"dispersion":disp,"longs":[x[1] for x in longs],"shorts":[x[1] for x in shorts]}))
    return rows


def metrics(rows,cost=BASE_COST):
    if not rows:return {"trades":0,"win_rate":None,"avg_r":None,"median_r":None,"pf":None,"sum_r":0.0,"max_dd_r":0.0,"max_losing_streak":0}
    xs=sorted(rows,key=lambda r:r["entry_t"]); rs=[]
    for r in xs:
        rr=float(r["gross_r"])-cost*float(r["cost_mult"])/max(float(r["risk_return"]),1e-9)
        rs.append(rr)
    gp=sum(x for x in rs if x>0); gl=-sum(x for x in rs if x<=0); eq=peak=dd=0.;st=mx=0
    for x in rs:
        eq+=x;peak=max(peak,eq);dd=max(dd,peak-eq)
        if x<=0:st+=1;mx=max(mx,st)
        else:st=0
    return {"trades":len(rs),"win_rate":sum(x>0 for x in rs)/len(rs),"avg_r":statistics.mean(rs),"median_r":statistics.median(rs),"pf":gp/gl if gl>0 else None,"sum_r":sum(rs),"max_dd_r":dd,"max_losing_streak":mx}


def prelim(d,v):
    return d["trades"]>=40 and v["trades"]>=40 and (d["pf"] or 0)>=1.10 and (v["pf"] or 0)>=1.10 and (d["avg_r"] or -9)>=.02 and (v["avg_r"] or -9)>=.02


def finalpass(f,stress):
    return f["trades"]>=30 and (f["pf"] or 0)>=1.10 and (f["avg_r"] or -9)>=.02 and (stress.get("0.0015",{}).get("pf") or 0)>=1.0


def main():
    spec=json.loads(SPEC_PATH.read_text(encoding="utf-8")); sess=requests.Session();sess.headers.update({"User-Agent":"strategy-batch-10-v1"})
    btc=fetch_1h(sess,"BTCUSDT",START,END); uni=universe(sess); data={}; funding={}; errors=[]; coverage=[]
    for n,(_,s,onboard) in enumerate(uni,1):
        try:
            st=max(START,onboard); b=fetch_1h(sess,s,st,END); f=fetch_funding(sess,s,st,END); data[s]=b;funding[s]=f;coverage.append({"symbol":s,"bars":len(b),"funding":len(f)});print(f"[{n}/{len(uni)}] {s}: bars={len(b)} funding={len(f)}",flush=True)
        except Exception as e:
            errors.append({"symbol":s,"error":repr(e)});print(f"ERROR {s}: {e!r}",flush=True)
    allrows=[]
    for s,b in data.items():
        u,o=causal_beta_pair(b,btc)
        for r in u+o:
            r["symbol"]=s
        allrows.extend(u);allrows.extend(o);allrows.extend(directional_strategies(s,b,funding.get(s,{})))
    allrows.extend(cross_sectional(data))
    ids=[x["id"] for x in spec["strategies"]]; report={"generated_at_utc":datetime.now(timezone.utc).isoformat(),"research_only":True,"order_placement":False,"spec":spec,"errors":errors,"coverage":coverage,"results":{},"robust_shortlist":[]}
    emitted=[]
    for sid in ids:
        sr=[r for r in allrows if r["strategy"]==sid]; d=[r for r in sr if r["split"]=="discovery"];v=[r for r in sr if r["split"]=="validation"]
        dm,vm=metrics(d),metrics(v); ok=prelim(dm,vm); block={"discovery":dm,"validation":vm,"preliminary_gate_pass":ok};emitted.extend(d);emitted.extend(v)
        if ok:
            f=[r for r in sr if r["split"]=="final"]; fm=metrics(f); stress={str(c):metrics(f,c) for c in (.001,.0015,.002,.003)}; block["final_holdout"]=fm;block["cost_stress_final"]=stress;block["final_gate_pass"]=finalpass(fm,stress);emitted.extend(f)
            if block["final_gate_pass"]:report["robust_shortlist"].append(sid)
        else:
            block["final_holdout"]="NOT_REVEALED";block["final_gate_pass"]=False
        report["results"][sid]=block
    OUTDIR.mkdir(parents=True,exist_ok=True);(OUTDIR/"summary.json").write_text(json.dumps(report,indent=2,sort_keys=True),encoding="utf-8")
    if emitted:
        keys=["strategy","symbol","entry_t","split","side","gross_r","risk_return","cost_mult","meta"]
        with (OUTDIR/"emitted_trades.csv").open("w",newline="",encoding="utf-8") as f:
            w=csv.DictWriter(f,fieldnames=keys);w.writeheader();w.writerows(emitted)
    print(json.dumps({"robust_shortlist":report["robust_shortlist"],"results":report["results"],"errors":errors},indent=2),flush=True)
    return 0 if not errors else 2

if __name__=="__main__": raise SystemExit(main())
