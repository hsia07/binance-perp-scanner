#!/usr/bin/env python3
"""Structure confluence v3 research pass.

Uses the frozen v2 entries, then enriches each setup with causal/pre-entry features
and performs loser autopsy + dev/OOS filter scans. Research only; no orders.
"""
from __future__ import annotations

import argparse, csv, json, math, statistics, time
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import requests

from backtest_structure_confluence_v2 import (
    Bar, Setup, Result, DAY_MS, atr14, current_universe, detect_setups,
    fetch_15m, index_by_time, metrics, pivots, simulate,
)


def iso(ms:int)->str:
    return datetime.fromtimestamp(ms/1000,tz=timezone.utc).isoformat()


def safe_div(a,b,default=0.0):
    return a/b if b else default


def body_ratio(b:Bar)->float:
    r=b.h-b.l
    return safe_div(abs(b.c-b.o),r)


def rejection_score(b:Bar,side:str)->float:
    r=b.h-b.l
    if r<=0:return 0.0
    body=abs(b.c-b.o)
    if side=="SHORT":
        wick=b.h-max(b.o,b.c)
        close_loc=(b.h-b.c)/r
    else:
        wick=min(b.o,b.c)-b.l
        close_loc=(b.c-b.l)/r
    return max(0.0,min(2.0,0.55*safe_div(wick,max(body,1e-12))+0.75*close_loc+0.35*body_ratio(b)))


def fvg_candidates(bars:List[Bar],lo:int,hi:int,side:str)->List[dict]:
    out=[]
    for j in range(max(2,lo),min(len(bars)-1,hi)+1):
        if side=="SHORT" and bars[j].h<bars[j-2].l:
            z0,z1=bars[j].h,bars[j-2].l
        elif side=="LONG" and bars[j].l>bars[j-2].h:
            z0,z1=bars[j-2].h,bars[j].l
        else:
            continue
        out.append({"i":j,"lo":min(z0,z1),"hi":max(z0,z1)})
    return out


def overlap(a,b,c,d):
    return max(a,c)<=min(b,d)


def find_relevant_fvg(bars,atr,setup:Setup,ei:int,bi:int,event_i:int)->dict:
    # v2 enters at next candle after rejection, so retest/rejection candle is ei-1.
    ri=max(bi+1,ei-1)
    rb=bars[ri]
    cands=fvg_candidates(bars,max(event_i-2,bi-24),bi+1,setup.side)
    hit=[z for z in cands if overlap(rb.l,rb.h,z["lo"],z["hi"])]
    if not hit:
        return {"fvg_found":False,"fvg_quality_score":0.0,"fvg_freshness":0,
                "fvg_fill_pct":0.0,"fvg_displacement_atr":0.0,"fvg_after_sweep":False,
                "fvg_caused_bos":False,"fvg_acceptance_beyond":False}
    # Prefer the newest relevant FVG, matching discretionary freshness logic.
    z=max(hit,key=lambda x:x["i"]); zi=z["i"]; a=atr[zi] or atr[max(0,zi-1)] or 0.0
    mid=bars[max(0,zi-1)]
    displacement=safe_div(abs(mid.c-mid.o),a)
    touches=0
    for k in range(zi+1,ri):
        if overlap(bars[k].l,bars[k].h,z["lo"],z["hi"]): touches+=1
    width=max(z["hi"]-z["lo"],1e-12)
    if setup.side=="SHORT":
        fill=max(0.0,min(1.5,(rb.h-z["lo"])/width))
        acceptance=rb.c>z["hi"]
        caused_bos=bars[zi].c<setup.neckline
    else:
        fill=max(0.0,min(1.5,(z["hi"]-rb.l)/width))
        acceptance=rb.c<z["lo"]
        caused_bos=bars[zi].c>setup.neckline
    fresh=touches==0
    sweep=prior_high_low_sweep(bars,atr,event_i,setup.side)[0]
    score=0.0
    score += 2.0 if displacement>=1.0 else (1.0 if displacement>=0.6 else 0.0)
    score += 1.5 if caused_bos else 0.0
    score += 1.5 if sweep else 0.0
    score += 1.5 if fresh else (0.5 if touches==1 else 0.0)
    score += 1.0 if 0.25<=fill<=1.0 else 0.0
    score -= 2.0 if acceptance else 0.0
    return {"fvg_found":True,"fvg_quality_score":score,"fvg_freshness":touches,
            "fvg_fill_pct":fill,"fvg_displacement_atr":displacement,"fvg_after_sweep":sweep,
            "fvg_caused_bos":caused_bos,"fvg_acceptance_beyond":acceptance}


def prior_high_low_sweep(bars,atr,event_i:int,side:str)->Tuple[bool,float]:
    ph,pl=pivots(bars)
    candidates=[]
    lo=max(5,event_i-192)
    flags=ph if side=="SHORT" else pl
    for k in range(lo,event_i-2):
        if flags[k]: candidates.append(k)
    if not candidates:return False,0.0
    k=candidates[-1]; a=atr[event_i] or 0.0
    if side=="SHORT":
        swept=bars[event_i].h>bars[k].h and min(b.c for b in bars[event_i:min(len(bars),event_i+5)])<bars[k].h
        depth=safe_div(bars[event_i].h-bars[k].h,a)
    else:
        swept=bars[event_i].l<bars[k].l and max(b.c for b in bars[event_i:min(len(bars),event_i+5)])>bars[k].l
        depth=safe_div(bars[k].l-bars[event_i].l,a)
    return bool(swept),max(0.0,depth)


def prior_structure_distance(bars,atr,ei:int,side:str,lookback:int)->float:
    a=atr[ei] or atr[max(0,ei-1)] or 0.0
    if a<=0:return 99.0
    lo=max(0,ei-lookback)
    if side=="SHORT":
        levels=[bars[k].h for k in range(lo,ei) if bars[k].h>=bars[ei].o]
        return min((x-bars[ei].o)/a for x in levels) if levels else 99.0
    levels=[bars[k].l for k in range(lo,ei) if bars[k].l<=bars[ei].o]
    return min((bars[ei].o-x)/a for x in levels) if levels else 99.0


def neckline_quality(bars,setup:Setup,bi:int,ei:int)->dict:
    seq=bars[bi:min(ei,len(bars))]
    if not seq:return {"neckline_acceptance_ratio":0.0,"neckline_confirmed_closes":0,"neckline_retest_close_valid":False}
    if setup.side=="SHORT": vals=[b.c<setup.neckline for b in seq]
    else: vals=[b.c>setup.neckline for b in seq]
    consecutive=0; best=0
    for v in vals:
        consecutive=consecutive+1 if v else 0;best=max(best,consecutive)
    rb=bars[max(bi,ei-1)]
    retest_valid=rb.c<setup.neckline if setup.side=="SHORT" else rb.c>setup.neckline
    return {"neckline_acceptance_ratio":sum(vals)/len(vals),"neckline_confirmed_closes":best,
            "neckline_retest_close_valid":retest_valid}


def premium_location(setup:Setup)->float:
    lo=min(setup.breakdown_extreme,setup.event_extreme);hi=max(setup.breakdown_extreme,setup.event_extreme)
    return safe_div(setup.entry-lo,hi-lo,0.5)


def trace_static(setup:Setup,bars:List[Bar],cost_rate:float)->dict:
    idx=index_by_time(bars);ei=idx.get(setup.entry_t)
    if ei is None:return {}
    risk=abs(setup.stop-setup.entry);end=min(len(bars)-1,ei+96)
    stop_i=None;target_i=None;mfe=0.0;mae=0.0
    for j in range(ei,end+1):
        b=bars[j]
        if setup.side=="SHORT":
            mfe=max(mfe,safe_div(setup.entry-b.l,risk));mae=max(mae,safe_div(b.h-setup.entry,risk))
            if b.h>=setup.stop:stop_i=j;break
            if b.l<=setup.structural_target:target_i=j;break
        else:
            mfe=max(mfe,safe_div(b.h-setup.entry,risk));mae=max(mae,safe_div(setup.entry-b.l,risk))
            if b.l<=setup.stop:stop_i=j;break
            if b.h>=setup.structural_target:target_i=j;break
    eventual=False;post_stop_mfe=0.0;bars_to_target=None
    if stop_i is not None:
        for j in range(stop_i+1,end+1):
            b=bars[j]
            if setup.side=="SHORT":
                post_stop_mfe=max(post_stop_mfe,safe_div(setup.entry-b.l,risk))
                hit=b.l<=setup.structural_target
            else:
                post_stop_mfe=max(post_stop_mfe,safe_div(b.h-setup.entry,risk))
                hit=b.h>=setup.structural_target
            if hit:
                eventual=True;bars_to_target=j-stop_i;break
    return {"mfe_before_exit_r":mfe,"mae_before_exit_r":mae,"stop_bar":stop_i,
            "eventual_target_after_stop":eventual,"post_stop_mfe_r":post_stop_mfe,
            "bars_stop_to_target":bars_to_target if bars_to_target is not None else -1}


def enrich(setup:Setup,bars:List[Bar],cost_rate:float)->dict:
    idx=index_by_time(bars);ei=idx[setup.entry_t]
    # Find exact event/BOS bars by timestamp from setup.
    event_i=idx.get(setup.event_t,ei);bi=idx.get(setup.bos_t,ei)
    atr=atr14(bars)
    sweep,sweep_depth=prior_high_low_sweep(bars,atr,event_i,setup.side)
    fvg=find_relevant_fvg(bars,atr,setup,ei,bi,event_i)
    neck=neckline_quality(bars,setup,bi,ei)
    rb=bars[max(bi,ei-1)]
    out={
        "symbol":setup.symbol,"side":setup.side,"entry_t":setup.entry_t,
        "risk_pct":setup.risk_pct,"target_rr":setup.target_rr,"event_return":setup.event_return,
        "confluence_count":len(setup.confluences.split('+')) if setup.confluences else 0,
        "double_pattern":setup.double_pattern,"fib":setup.fib,"neckline_retest":setup.neckline_retest,"fvg":setup.fvg,
        "prior_sweep":sweep,"sweep_depth_atr":sweep_depth,
        "htf_resistance_4h_atr":prior_structure_distance(bars,atr,ei,setup.side,16*12),
        "htf_resistance_1d_atr":prior_structure_distance(bars,atr,ei,setup.side,96*7),
        "premium_location":premium_location(setup),"rejection_score":rejection_score(rb,setup.side),
    }
    out.update(fvg);out.update(neck);out.update(trace_static(setup,bars,cost_rate))
    return out


def calc(rows:List[dict])->dict:
    if not rows:return {"trades":0}
    rs=[float(x["net_r"]) for x in rows];wins=[x for x in rs if x>0];loss=[x for x in rs if x<=0]
    eq=peak=dd=0.0;st=mx=0
    for r in rs:
        eq+=r;peak=max(peak,eq);dd=max(dd,peak-eq)
        if r<=0:st+=1;mx=max(mx,st)
        else:st=0
    gp=sum(wins);gl=abs(sum(loss))
    return {"trades":len(rs),"win_rate":len(wins)/len(rs),"avg_r":statistics.mean(rs),
            "pf":gp/gl if gl else None,"sum_r":sum(rs),"max_dd_r":dd,"max_losing_streak":mx}


def passes(row:dict,name:str)->bool:
    v=row
    rules={
      "double":v["double_pattern"],"fib":v["fib"],"double_fib":v["double_pattern"] and v["fib"],
      "risk_1_3pct":0.01<=v["risk_pct"]<=0.03,"risk_ge_1pct":v["risk_pct"]>=0.01,
      "three_confluence":v["confluence_count"]==3,"no_fvg":not v["fvg"],
      "sweep":v["prior_sweep"],"sweep_double":v["prior_sweep"] and v["double_pattern"],
      "fvg_q3":v["fvg_found"] and v["fvg_quality_score"]>=3.0,
      "fvg_q4":v["fvg_found"] and v["fvg_quality_score"]>=4.0,
      "fresh_fvg":v["fvg_found"] and v["fvg_freshness"]==0,
      "fresh_fvg_q3":v["fvg_found"] and v["fvg_freshness"]==0 and v["fvg_quality_score"]>=3.0,
      "neck_accept_50":v["neckline_acceptance_ratio"]>=0.50,
      "neck_accept_75":v["neckline_acceptance_ratio"]>=0.75,
      "neck_close_valid":v["neckline_retest_close_valid"],
      "reject_08":v["rejection_score"]>=0.8,"reject_10":v["rejection_score"]>=1.0,
      "premium_50":v["premium_location"]>=0.50,"premium_62":v["premium_location"]>=0.62,
      "near_4h_1atr":v["htf_resistance_4h_atr"]<=1.0,"near_1d_15atr":v["htf_resistance_1d_atr"]<=1.5,
      "double_fib_risk":v["double_pattern"] and v["fib"] and 0.01<=v["risk_pct"]<=0.03,
      "double_fib_sweep":v["double_pattern"] and v["fib"] and v["prior_sweep"],
      "double_fib_neck":v["double_pattern"] and v["fib"] and v["neckline_acceptance_ratio"]>=0.50,
      "double_fib_fvgq":v["double_pattern"] and v["fib"] and (not v["fvg"] or v["fvg_quality_score"]>=3.0),
      "quality_stack":v["double_pattern"] and v["fib"] and 0.01<=v["risk_pct"]<=0.03 and v["rejection_score"]>=0.8,
    }
    return bool(rules[name])


def write_csv(path:Path,rows:List[dict]):
    if not rows:return
    keys=list(rows[0].keys())
    with path.open("w",newline="",encoding="utf-8") as f:
        w=csv.DictWriter(f,fieldnames=keys);w.writeheader();w.writerows(rows)


def main():
    ap=argparse.ArgumentParser();ap.add_argument("--days",type=int,default=365);ap.add_argument("--top-symbols",type=int,default=80)
    ap.add_argument("--min-current-quote-volume",type=float,default=10_000_000);ap.add_argument("--min-event-quote-volume",type=float,default=5_000_000)
    ap.add_argument("--pump-threshold",type=float,default=.15);ap.add_argument("--dump-threshold",type=float,default=.15);ap.add_argument("--cost-rate",type=float,default=.001)
    ap.add_argument("--output-dir",default="backtest_results/structure_v3_research");args=ap.parse_args()
    outdir=Path(args.output_dir);outdir.mkdir(parents=True,exist_ok=True)
    ses=requests.Session();ses.headers.update({"User-Agent":"structure-backtest-v3-research/1.0"})
    end=int(time.time()*1000);start=end-args.days*DAY_MS
    syms=current_universe(ses,args.top_symbols,args.min_current_quote_volume)
    enriched=[];fail={};total_setups=0
    for n,sym in enumerate(syms,1):
        try:
            bars=fetch_15m(ses,sym,start,end)
            setups=detect_setups(sym,bars,args.pump_threshold,args.dump_threshold,args.min_event_quote_volume)
            total_setups+=len(setups)
            for s in setups:
                if s.side!="SHORT":continue
                r=simulate(s,bars,"STATIC",args.cost_rate)
                if not r:continue
                e=enrich(s,bars,args.cost_rate);e.update({"net_r":r.net_r,"outcome":r.outcome,"tp1_hit":r.tp1_hit})
                enriched.append(e)
            print(f"[{n:03d}/{len(syms):03d}] {sym}: setups={len(setups)} short_rows={len(enriched)}")
        except Exception as ex:
            fail[sym]=repr(ex);print(f"{sym}: ERROR {ex}")
    enriched.sort(key=lambda x:x["entry_t"])
    if not enriched:return 2
    split=enriched[0]["entry_t"]+int((enriched[-1]["entry_t"]-enriched[0]["entry_t"])*2/3)
    dev=[x for x in enriched if x["entry_t"]<split];oos=[x for x in enriched if x["entry_t"]>=split]
    rule_names=["double","fib","double_fib","risk_1_3pct","risk_ge_1pct","three_confluence","no_fvg","sweep","sweep_double",
      "fvg_q3","fvg_q4","fresh_fvg","fresh_fvg_q3","neck_accept_50","neck_accept_75","neck_close_valid","reject_08","reject_10",
      "premium_50","premium_62","near_4h_1atr","near_1d_15atr","double_fib_risk","double_fib_sweep","double_fib_neck","double_fib_fvgq","quality_stack"]
    scans=[]
    for name in rule_names:
        d=[x for x in dev if passes(x,name)];o=[x for x in oos if passes(x,name)];f=[x for x in enriched if passes(x,name)]
        scans.append({"rule":name,"dev":calc(d),"oos":calc(o),"full":calc(f)})
    scans.sort(key=lambda x:((x["oos"].get("avg_r") or -99),x["oos"].get("trades",0)),reverse=True)
    losers=[x for x in enriched if x["outcome"]=="SL"]
    stop_sweeps=[x for x in losers if x.get("eventual_target_after_stop")]
    loser_summary={
      "sl_count":len(losers),"eventual_target_after_stop_count":len(stop_sweeps),
      "eventual_target_after_stop_rate":safe_div(len(stop_sweeps),len(losers)),
      "tight_stop_lt_1pct":sum(x["risk_pct"]<.01 for x in losers),
      "no_double":sum(not x["double_pattern"] for x in losers),
      "no_fib":sum(not x["fib"] for x in losers),
      "fvg_low_quality_lt3":sum(x["fvg"] and x["fvg_quality_score"]<3 for x in losers),
      "neck_accept_lt50":sum(x["neckline_acceptance_ratio"]<.5 for x in losers),
      "no_prior_sweep":sum(not x["prior_sweep"] for x in losers),
    }
    flat=[]
    for s in scans:
        row={"rule":s["rule"]}
        for sl in ("dev","oos","full"):
            for k,v in s[sl].items():row[f"{sl}_{k}"]=v
        flat.append(row)
    # Serialize timestamps only at output boundary.
    csv_rows=[]
    for x in enriched:
        y=x.copy();y["entry_t"]=iso(y["entry_t"]);csv_rows.append(y)
    write_csv(outdir/"enriched_short_static.csv",csv_rows)
    write_csv(outdir/"loser_autopsy.csv",[x for x in csv_rows if x["outcome"]=="SL"])
    write_csv(outdir/"filter_scan.csv",flat)
    summary={"generated_at_utc":datetime.now(timezone.utc).isoformat(),"baseline_full":calc(enriched),"baseline_dev":calc(dev),"baseline_oos":calc(oos),
             "loser_autopsy":loser_summary,"filters":scans,"failures":fail,"short_rows":len(enriched),"all_v2_setups":total_setups}
    (outdir/"summary_v3.json").write_text(json.dumps(summary,indent=2,sort_keys=True),encoding="utf-8")
    lines=["# Structure Confluence v3 Research","","Frozen v2 entries; SHORT + STATIC only for causal feature research.","",
      "## Baseline",f"- Full: {calc(enriched)}",f"- Dev 2/3: {calc(dev)}",f"- OOS 1/3: {calc(oos)}","",
      "## Loser autopsy",f"- {json.dumps(loser_summary,sort_keys=True)}","","## Filter scan (sorted by OOS Avg R)","",
      "| Rule | Dev N | Dev WR | Dev AvgR | Dev PF | OOS N | OOS WR | OOS AvgR | OOS PF |","|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for s in scans:
        d,o=s["dev"],s["oos"]
        lines.append(f"| {s['rule']} | {d.get('trades',0)} | {100*(d.get('win_rate') or 0):.1f}% | {d.get('avg_r',0):.3f} | {d.get('pf',0) if d.get('pf') is not None else 0:.3f} | {o.get('trades',0)} | {100*(o.get('win_rate') or 0):.1f}% | {o.get('avg_r',0):.3f} | {o.get('pf',0) if o.get('pf') is not None else 0:.3f} |")
    lines += ["","## Interpretation rules","","- Do not promote a filter from full-sample performance alone.","- Prefer conditions that improve both dev and OOS Avg R/PF with useful sample size.","- FVG quality is contextual: displacement, BOS, prior sweep, freshness, fill depth, and acceptance are scored separately.","- `eventual_target_after_stop` distinguishes direction failures from stop-placement/timing failures.","- This pass does not change entries; it identifies candidates for a later frozen v3 entry rule."]
    (outdir/"REPORT_v3.md").write_text("\n".join(lines)+"\n",encoding="utf-8")
    print(json.dumps({"baseline":calc(enriched),"loser_autopsy":loser_summary,"top_filters":scans[:8]},indent=2))
    return 0


if __name__=="__main__":
    raise SystemExit(main())
