#!/usr/bin/env python3
"""v3.4 Market Behavior Regime research.

Research-only. Does not change the frozen v3.2 Candidate A trades.
For every frozen trade, measure only information available BEFORE entry:
- resolved >=15% pump events across the frozen current-universe over the prior 14d;
- whether each pump reverted >=50% of its pump amplitude within 24h, or instead
  continued another >=10% first;
- cross-sectional pump-event count;
- BTC 7d range inherited from causal v3.3 features.

Pre-specified regime v1 (chosen before seeing this run):
  MR_STRONG: reversal_rate >=55%, continuation_rate <=30%, BTC 7d range <=20%
  MOMENTUM_DOMINANT: reversal_rate <40% OR continuation_rate >45% OR BTC range >20%
  MR_NEUTRAL: everything else
  INSUFFICIENT: <20 resolved pump events in the lookback.

This is exploratory regime research. A best-looking regime must be frozen and tested
again in a separate validation run before promotion.
"""
from __future__ import annotations

import argparse, csv, json, random, statistics, time
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import List

import requests

BASE = "https://fapi.binance.com"
HOUR_MS = 60 * 60 * 1000
DAY_MS = 24 * HOUR_MS

@dataclass
class HBar:
    t:int; o:float; h:float; l:float; c:float


def get_json(session, path, params=None, retries=6):
    for attempt in range(retries):
        try:
            r=session.get(BASE+path, params=params, timeout=30)
            if r.status_code==200:return r.json()
            if r.status_code in (418,429):time.sleep(min(20,1.5*(2**attempt)));continue
            if r.status_code>=500:time.sleep(min(10,2**attempt));continue
            raise RuntimeError(f"HTTP {r.status_code}: {r.text[:200]}")
        except (requests.RequestException,RuntimeError):
            if attempt==retries-1:raise
            time.sleep(min(10,2**attempt))
    raise RuntimeError("unreachable")


def fetch_1h(session,symbol,start_ms,end_ms):
    out=[];cur=start_ms
    while cur<end_ms:
        data=get_json(session,"/fapi/v1/klines",{"symbol":symbol,"interval":"1h","startTime":cur,"endTime":end_ms,"limit":1500})
        if not data:break
        out.extend(HBar(int(x[0]),float(x[1]),float(x[2]),float(x[3]),float(x[4])) for x in data)
        nxt=int(data[-1][0])+HOUR_MS
        if nxt<=cur:break
        cur=nxt
        if len(data)<1500:break
        time.sleep(.08)
    d={b.t:b for b in out if start_ms<=b.t<=end_ms}
    return [d[k] for k in sorted(d)]


def detect_pumps(symbol,bars,pump=.15,cooldown_hours=24):
    """First-close pump event; 24h forward outcome. Same-hour ambiguity => CONTINUATION."""
    events=[];last_i=-10_000
    for i in range(24,len(bars)-24):
        if i-last_i<cooldown_hours:continue
        base_low=min(x.l for x in bars[i-24:i])
        if base_low<=0:continue
        ret=bars[i].c/base_low-1
        if ret<pump:continue
        event_px=bars[i].c
        amp=event_px-base_low
        rev_level=event_px-.50*amp
        cont_level=event_px*1.10
        outcome="NONE";hit_i=i+24
        for j in range(i+1,i+25):
            b=bars[j]
            hit_cont=b.h>=cont_level
            hit_rev=b.l<=rev_level
            if hit_cont and hit_rev:
                outcome="CONTINUATION";hit_i=j;break
            if hit_cont:
                outcome="CONTINUATION";hit_i=j;break
            if hit_rev:
                outcome="REVERSAL";hit_i=j;break
        # Causal availability: even an early hit is not used until that hit bar closes.
        resolution_t=bars[hit_i].t+HOUR_MS
        events.append({"symbol":symbol,"event_t":bars[i].t+HOUR_MS,"resolution_t":resolution_t,
                       "base_low":base_low,"event_price":event_px,"pump_return":ret,"outcome":outcome})
        last_i=i
    return events


def metrics(rows,key="net_r"):
    if not rows:return {"trades":0}
    rs=[float(x[key]) for x in rows];wins=[r for r in rs if r>0];loss=[r for r in rs if r<=0]
    eq=peak=dd=0.;st=mx=0
    for r in rs:
        eq+=r;peak=max(peak,eq);dd=max(dd,peak-eq)
        if r<=0:st+=1;mx=max(mx,st)
        else:st=0
    return {"trades":len(rs),"win_rate":len(wins)/len(rs),"avg_r":statistics.mean(rs),"sum_r":sum(rs),
            "pf":sum(wins)/abs(sum(loss)) if loss and sum(loss)!=0 else None,"max_dd_r":dd,"max_losing_streak":mx}


def bootstrap_diff(a,b,iterations=5000,seed=34026):
    if not a or not b:return {"n_a":len(a),"n_b":len(b)}
    rng=random.Random(seed);vals=[]
    for _ in range(iterations):
        ma=sum(a[rng.randrange(len(a))] for _ in range(len(a)))/len(a)
        mb=sum(b[rng.randrange(len(b))] for _ in range(len(b)))/len(b)
        vals.append(ma-mb)
    vals.sort()
    def q(p):return vals[min(len(vals)-1,max(0,int(round((len(vals)-1)*p))))]
    return {"n_a":len(a),"n_b":len(b),"observed_diff":statistics.mean(a)-statistics.mean(b),
            "p2_5":q(.025),"p50":q(.5),"p97_5":q(.975),"iterations":iterations}


def classify(n,rev,cont,btc_range):
    if n<20:return "INSUFFICIENT"
    if rev>=.55 and cont<=.30 and btc_range<=.20:return "MR_STRONG"
    if rev<.40 or cont>.45 or btc_range>.20:return "MOMENTUM_DOMINANT"
    return "MR_NEUTRAL"


def weighted_metrics(rows):
    # Pre-specified illustrative allocation: strong=1R, neutral=.5R, momentum/insufficient=0R.
    weights={"MR_STRONG":1.0,"MR_NEUTRAL":.5,"MOMENTUM_DOMINANT":0.0,"INSUFFICIENT":0.0}
    xs=[]
    for r in rows:
        y=dict(r);y["weighted_r"]=float(r["net_r"])*weights[r["behavior_regime"]];xs.append(y)
    return metrics(xs,"weighted_r")


def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--trades",default="backtest_results/structure_v3_3/candidate_trades_regime.csv")
    ap.add_argument("--v32-summary",default="backtest_results/structure_v3_2/summary_v32.json")
    ap.add_argument("--lookback-days",type=int,default=14)
    ap.add_argument("--pump-threshold",type=float,default=.15)
    ap.add_argument("--min-events",type=int,default=20)
    ap.add_argument("--output-dir",default="backtest_results/structure_v3_4")
    args=ap.parse_args();out=Path(args.output_dir);out.mkdir(parents=True,exist_ok=True)

    with open(args.trades,newline="",encoding="utf-8") as f: trades=list(csv.DictReader(f))
    for r in trades:
        r["entry_t"]=int(r["entry_t"]);r["net_r"]=float(r["net_r"]);r["btc_7d_range"]=float(r["btc_7d_range"])
    trades.sort(key=lambda x:x["entry_t"])
    v32=json.loads(Path(args.v32_summary).read_text(encoding="utf-8"))
    universe=v32["meta"]["universe"]
    start=min(x["entry_t"] for x in trades)-(args.lookback_days+2)*DAY_MS
    end=max(x["entry_t"] for x in trades)

    sess=requests.Session();sess.headers.update({"User-Agent":"structure-v3.4-behavior-regime"})
    events=[];errors=[]
    for n,m in enumerate(universe,1):
        sym=m["symbol"] if isinstance(m,dict) else str(m)
        onboard=int(m.get("onboard_date",0)) if isinstance(m,dict) else 0
        try:
            bars=fetch_1h(sess,sym,max(start,onboard or start),end)
            ev=detect_pumps(sym,bars,args.pump_threshold)
            events.extend(ev)
            print(f"[{n}/{len(universe)}] {sym}: bars={len(bars)} pumps={len(ev)}",flush=True)
        except Exception as e:
            errors.append({"symbol":sym,"error":repr(e)});print(f"ERROR {sym}: {e!r}",flush=True)
    events.sort(key=lambda x:x["resolution_t"])

    enriched=[]
    for t in trades:
        et=t["entry_t"];lo=et-args.lookback_days*DAY_MS
        es=[e for e in events if lo<=e["resolution_t"]<et]
        n=len(es);rv=sum(e["outcome"]=="REVERSAL" for e in es);ct=sum(e["outcome"]=="CONTINUATION" for e in es)
        rev=rv/n if n else 0.;cont=ct/n if n else 0.;none=1-rev-cont if n else 0.
        regime=classify(n,rev,cont,t["btc_7d_range"])
        y=dict(t);y.update({"behavior_event_n":n,"pump_reversal_rate":rev,"pump_continuation_rate":cont,
                            "pump_none_rate":none,"behavior_regime":regime})
        enriched.append(y)

    regimes=["MR_STRONG","MR_NEUTRAL","MOMENTUM_DOMINANT","INSUFFICIENT"]
    summary={"meta":{"generated_at_utc":datetime.now(timezone.utc).isoformat(),"lookback_days":args.lookback_days,
                     "pump_threshold":args.pump_threshold,"minimum_events":args.min_events,"frozen_trade_count":len(trades),
                     "universe_count":len(universe),"pump_event_count":len(events),"errors":errors,
                     "causal_rule":"only pump events whose resolution bar closed before trade entry are visible",
                     "same_bar_ambiguity":"continuation wins, conservative for SHORT",
                     "exploratory":True,
                     "survivorship_warning":"inherits v3.2 current-universe survivorship bias; delisted historical contracts remain absent"},
             "baseline":metrics(enriched),"regimes":{},"bootstrap":{},"allocation_v1":weighted_metrics(enriched)}

    for rg in regimes:
        xs=[x for x in enriched if x["behavior_regime"]==rg]
        summary["regimes"][rg]={"full":metrics(xs),
            "older_history":metrics([x for x in xs if x["segment"]=="older_history"]),
            "recent_365d":metrics([x for x in xs if x["segment"]=="recent_365d"]),
            "by_year":{y:metrics([x for x in xs if x["year"]==y]) for y in sorted(set(x["year"] for x in enriched))}}
    strong=[x["net_r"] for x in enriched if x["behavior_regime"]=="MR_STRONG"]
    nonstrong=[x["net_r"] for x in enriched if x["behavior_regime"]!="MR_STRONG"]
    mom=[x["net_r"] for x in enriched if x["behavior_regime"]=="MOMENTUM_DOMINANT"]
    nonmom=[x["net_r"] for x in enriched if x["behavior_regime"]!="MOMENTUM_DOMINANT"]
    summary["bootstrap"]["strong_minus_non_strong"]=bootstrap_diff(strong,nonstrong)
    summary["bootstrap"]["non_momentum_minus_momentum"]=bootstrap_diff(nonmom,mom,seed=34027)

    # Continuous bins to inspect monotonicity without selecting a new gate in this run.
    summary["continuous_bins"]={}
    for name,field,cuts in [
        ("reversal_rate","pump_reversal_rate",[0,.35,.45,.55,.65,1.01]),
        ("continuation_rate","pump_continuation_rate",[0,.20,.30,.40,.50,1.01]),
        ("event_count","behavior_event_n",[0,20,40,70,100,10**9])]:
        arr=[]
        for a,b in zip(cuts[:-1],cuts[1:]):
            xs=[x for x in enriched if a<=float(x[field])<b]
            arr.append({"lo":a,"hi":b,"metrics":metrics(xs)})
        summary["continuous_bins"][name]=arr

    with (out/"candidate_trades_behavior.csv").open("w",newline="",encoding="utf-8") as f:
        keys=list(enriched[0].keys());w=csv.DictWriter(f,fieldnames=keys);w.writeheader();w.writerows(enriched)
    with (out/"pump_events.csv").open("w",newline="",encoding="utf-8") as f:
        keys=list(events[0].keys()) if events else ["symbol","event_t","resolution_t","base_low","event_price","pump_return","outcome"]
        w=csv.DictWriter(f,fieldnames=keys);w.writeheader();w.writerows(events)
    (out/"summary_v34.json").write_text(json.dumps(summary,indent=2,sort_keys=True),encoding="utf-8")

    lines=["# v3.4 Market Behavior Regime","","Frozen v3.2 Candidate A trades; no entry/SL/TP tuning.","",
           "## Pre-specified regime v1","","- MR_STRONG: reversal >=55%, continuation <=30%, BTC 7d range <=20%.",
           "- MOMENTUM_DOMINANT: reversal <40% OR continuation >45% OR BTC 7d range >20%.",
           "- MR_NEUTRAL: otherwise.","- INSUFFICIENT: <20 resolved pump events in prior 14d.","",
           "## Baseline","",json.dumps(summary["baseline"],sort_keys=True),"","## Regimes",""]
    for rg in regimes:lines += [f"### {rg}","",json.dumps(summary["regimes"][rg],sort_keys=True),""]
    lines += ["## Bootstrap","",json.dumps(summary["bootstrap"],sort_keys=True),"","## Pre-specified allocation v1","",
              json.dumps(summary["allocation_v1"],sort_keys=True),"","## Caveats","",
              "1. Exploratory multiple-hypothesis regime research; do not promote a best-looking result directly.",
              "2. Current-universe survivorship bias remains.","3. 1h OHLC cannot resolve intrabar ordering; same-bar reversal+continuation is classified continuation.",
              "4. Next step, if a stable pattern appears, is to freeze one regime definition and validate it separately."]
    (out/"REPORT_v34.md").write_text("\n".join(lines)+"\n",encoding="utf-8")
    print(json.dumps(summary,indent=2,sort_keys=True),flush=True)

if __name__=="__main__":main()
