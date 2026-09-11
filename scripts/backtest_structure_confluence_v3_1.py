#!/usr/bin/env python3
"""Structure confluence v3.1 research.

SHORT-only research pass on frozen v2 entries. Tests alternative structural stops,
true completed HTF pivots/FVG context, stricter FVG quality, untouched OOS and
simple chronological walk-forward slices. Research only: never places orders.
"""
from __future__ import annotations

import argparse, csv, json, statistics, time
from dataclasses import asdict, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import requests

from backtest_structure_confluence_v2 import (
    Bar, Setup, DAY_MS, atr14, current_universe, detect_setups, fetch_15m,
    index_by_time, pivots, simulate,
)
from backtest_structure_confluence_v3_research import enrich


def safe_div(a,b,default=0.0): return a/b if b else default

def iso(ms:int)->str: return datetime.fromtimestamp(ms/1000,tz=timezone.utc).isoformat()


def aggregate_completed(bars:List[Bar], factor:int, before_t:int)->List[Bar]:
    """Aggregate 15m bars into completed factor-sized bars ending before entry."""
    out=[]
    for i in range(0,len(bars)-factor+1,factor):
        chunk=bars[i:i+factor]
        if len(chunk)!=factor: continue
        end_t=chunk[-1].t + 15*60*1000
        if end_t>before_t: break
        out.append(Bar(chunk[0].t,chunk[0].o,max(x.h for x in chunk),min(x.l for x in chunk),
                       chunk[-1].c,sum(x.v for x in chunk),sum(x.qv for x in chunk)))
    return out


def confirmed_resistance(htf:List[Bar], entry:float, max_bars:int=80)->Tuple[Optional[float],float]:
    if len(htf)<7:return None,99.0
    ph,_=pivots(htf,2,2)
    start=max(0,len(htf)-max_bars)
    levels=[htf[i].h for i in range(start,len(htf)-2) if ph[i] and htf[i].h>=entry]
    if not levels:return None,99.0
    level=min(levels,key=lambda x:x-entry)
    # relative distance, converted to ATR later by caller
    return level,level-entry


def htf_bearish_fvg_overlap(htf:List[Bar], price_lo:float, price_hi:float, max_bars:int=80)->dict:
    """Newest completed HTF bearish FVG touched by the rejection candle."""
    hit=None
    lo=max(2,len(htf)-max_bars)
    for j in range(lo,len(htf)):
        if htf[j].h < htf[j-2].l:
            zlo,zhi=htf[j].h,htf[j-2].l
            if max(price_lo,zlo)<=min(price_hi,zhi): hit=(j,zlo,zhi)
    if not hit:return {"found":False,"freshness":99,"fill":0.0,"age":999,"width":0.0}
    j,zlo,zhi=hit;touches=0
    for k in range(j+1,len(htf)):
        if max(htf[k].l,zlo)<=min(htf[k].h,zhi):touches+=1
    w=max(zhi-zlo,1e-12)
    fill=max(0.0,min(1.5,(price_hi-zlo)/w))
    return {"found":True,"freshness":max(0,touches-1),"fill":fill,"age":len(htf)-1-j,"width":w}


def alt_setup(s:Setup,new_stop:float)->Optional[Setup]:
    if new_stop<=s.entry:return None
    risk=new_stop-s.entry;reward=s.entry-s.structural_target
    if reward<=0:return None
    rr=reward/risk;rp=risk/s.entry
    if rr<1.5 or rp>0.08:return None
    return replace(s,stop=new_stop,risk_pct=rp,target_rr=rr)


def candidate_stops(s:Setup,bars:List[Bar])->Dict[str,Optional[Setup]]:
    idx=index_by_time(bars);ei=idx.get(s.entry_t)
    if ei is None:return {}
    atr=atr14(bars);a=atr[ei] or atr[max(0,ei-1)] or 0.0
    if a<=0:return {"baseline":s}
    h1=aggregate_completed(bars[:ei+1],4,s.entry_t)
    h4=aggregate_completed(bars[:ei+1],16,s.entry_t)
    d1=aggregate_completed(bars[:ei+1],96,s.entry_t)
    r1,_=confirmed_resistance(h1,s.entry,120)
    r4,_=confirmed_resistance(h4,s.entry,80)
    rd,_=confirmed_resistance(d1,s.entry,45)
    buf15=max(.15*a,.0015*s.entry);buf35=max(.35*a,.0015*s.entry);buf50=max(.50*a,.0015*s.entry)
    raw={
      "baseline":s.stop,
      "retest_035atr":s.retest_extreme+buf35,
      "retest_050atr":s.retest_extreme+buf50,
      "sweep_high_015atr":max(s.retest_extreme,s.event_extreme)+buf15,
      "htf1h_015atr":max(s.retest_extreme,r1 if r1 is not None else s.retest_extreme)+buf15,
      "htf4h_015atr":max(s.retest_extreme,r4 if r4 is not None else s.retest_extreme)+buf15,
      "htf_stack_015atr":max([x for x in (s.retest_extreme,r1,r4,rd) if x is not None])+buf15,
    }
    return {k:(s if k=="baseline" else alt_setup(s,v)) for k,v in raw.items()}


def metrics(rows:List[dict])->dict:
    if not rows:return {"trades":0}
    rs=[x["net_r"] for x in rows];wins=[x for x in rs if x>0];loss=[x for x in rs if x<=0]
    eq=peak=dd=0.0;st=mx=0
    for r in rs:
        eq+=r;peak=max(peak,eq);dd=max(dd,peak-eq)
        if r<=0:st+=1;mx=max(mx,st)
        else:st=0
    gp=sum(wins);gl=abs(sum(loss))
    return {"trades":len(rs),"win_rate":len(wins)/len(rs),"avg_r":statistics.mean(rs),
            "pf":gp/gl if gl else None,"sum_r":sum(rs),"max_dd_r":dd,"max_losing_streak":mx}


def walk_forward(rows:List[dict],models:List[str])->dict:
    if not rows:return {}
    ts=sorted(x["entry_t"] for x in rows); lo,hi=ts[0],ts[-1]; span=max(1,hi-lo)
    out={}
    # Four chronological quarters; report each independently, no parameter tuning inside fold.
    for m in models:
        folds=[]
        for q in range(4):
            a=lo+span*q//4;b=lo+span*(q+1)//4 if q<3 else hi+1
            xs=[x for x in rows if x["model"]==m and a<=x["entry_t"]<b]
            folds.append(metrics(xs))
        out[m]=folds
    return out


def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--days",type=int,default=365);ap.add_argument("--top-symbols",type=int,default=80)
    ap.add_argument("--min-current-quote-volume",type=float,default=10_000_000)
    ap.add_argument("--min-event-quote-volume",type=float,default=5_000_000)
    ap.add_argument("--pump-threshold",type=float,default=.15);ap.add_argument("--dump-threshold",type=float,default=.15)
    ap.add_argument("--cost-rate",type=float,default=.001);ap.add_argument("--output-dir",default="backtest_results/structure_v3_1")
    args=ap.parse_args();outdir=Path(args.output_dir);outdir.mkdir(parents=True,exist_ok=True)
    sess=requests.Session();sess.headers.update({"User-Agent":"structure-v3.1-research"})
    end_ms=int(time.time()*1000);start_ms=end_ms-args.days*DAY_MS
    syms=current_universe(sess,args.top_symbols,args.min_current_quote_volume)
    trade_rows=[];feature_rows=[];errors=[]
    for n,sym in enumerate(syms,1):
        try:
            bars=fetch_15m(sess,sym,start_ms,end_ms)
            setups=[s for s in detect_setups(sym,bars,args.pump_threshold,args.dump_threshold,args.min_event_quote_volume) if s.side=="SHORT"]
            idx=index_by_time(bars);at=atr14(bars)
            for s in setups:
                ei=idx.get(s.entry_t)
                if ei is None:continue
                base_feat=enrich(s,bars,args.cost_rate)
                rb=bars[max(0,ei-1)];a=at[ei] or at[max(0,ei-1)] or 0.0
                h1=aggregate_completed(bars[:ei+1],4,s.entry_t);h4=aggregate_completed(bars[:ei+1],16,s.entry_t);d1=aggregate_completed(bars[:ei+1],96,s.entry_t)
                r1,d1raw=confirmed_resistance(h1,s.entry,120);r4,d4raw=confirmed_resistance(h4,s.entry,80);rd,ddraw=confirmed_resistance(d1,s.entry,45)
                hf1=htf_bearish_fvg_overlap(h1,rb.l,rb.h,120);hf4=htf_bearish_fvg_overlap(h4,rb.l,rb.h,80)
                q=float(base_feat.get("fvg_quality_score",0.0))
                if hf1["found"]:q+=1.0
                if hf4["found"]:q+=1.5
                if base_feat.get("fvg_found") and base_feat.get("fvg_freshness")==0:q+=.5
                feat=dict(base_feat)
                feat.update({
                  "entry_t":s.entry_t,"symbol":s.symbol,
                  "true_1h_res_atr":safe_div(d1raw,a,99.0),"true_4h_res_atr":safe_div(d4raw,a,99.0),"true_1d_res_atr":safe_div(ddraw,a,99.0),
                  "htf1h_fvg":hf1["found"],"htf4h_fvg":hf4["found"],"htf1h_fvg_freshness":hf1["freshness"],
                  "htf4h_fvg_freshness":hf4["freshness"],"fvg_quality_v31":q,
                });feature_rows.append(feat)
                for model,ss in candidate_stops(s,bars).items():
                    if ss is None:continue
                    rr=simulate(ss,bars,"STATIC",args.cost_rate)
                    if rr is None:continue
                    trade_rows.append({"symbol":sym,"entry_t":s.entry_t,"model":model,"net_r":rr.net_r,"outcome":rr.outcome,
                                      "risk_pct":ss.risk_pct,"target_rr":ss.target_rr,"stop":ss.stop,"entry":ss.entry,
                                      "structural_target":ss.structural_target,"fvg_quality_v31":q,"prior_sweep":bool(base_feat.get("prior_sweep")),
                                      "double_pattern":s.double_pattern,"fib":s.fib,"confluence_count":base_feat.get("confluence_count",0),
                                      "true_1h_res_atr":safe_div(d1raw,a,99.0),"true_4h_res_atr":safe_div(d4raw,a,99.0),
                                      "htf1h_fvg":hf1["found"],"htf4h_fvg":hf4["found"]})
            print(f"[{n}/{len(syms)}] {sym}: {len(setups)} short setups",flush=True)
        except Exception as e:
            errors.append({"symbol":sym,"error":repr(e)});print(f"ERROR {sym}: {e!r}",flush=True)
    trade_rows.sort(key=lambda x:(x["entry_t"],x["model"]));feature_rows.sort(key=lambda x:x["entry_t"])
    models=sorted(set(x["model"] for x in trade_rows))
    all_entries=sorted(set(x["entry_t"] for x in trade_rows));split=all_entries[int(len(all_entries)*2/3)] if all_entries else 0
    summary={"meta":vars(args),"models":{},"filters":{},"loser_autopsy":{},"walk_forward":walk_forward(trade_rows,models),"errors":errors}
    for m in models:
        xs=[x for x in trade_rows if x["model"]==m]
        summary["models"][m]={"full":metrics(xs),"dev":metrics([x for x in xs if x["entry_t"]<split]),"oos":metrics([x for x in xs if x["entry_t"]>=split])}
    # Frozen candidate filters applied to each stop model; emphasis on sufficient OOS N.
    filters={
      "risk_1_3pct":lambda x:.01<=x["risk_pct"]<=.03,
      "double_fib":lambda x:x["double_pattern"] and x["fib"],
      "three_confluence":lambda x:x["confluence_count"]==3,
      "true_htf_near":lambda x:min(x["true_1h_res_atr"],x["true_4h_res_atr"])<=1.5,
      "fvgq_v31_ge4":lambda x:x["fvg_quality_v31"]>=4,
      "fvgq_v31_ge5":lambda x:x["fvg_quality_v31"]>=5,
      "htf_fvg":lambda x:x["htf1h_fvg"] or x["htf4h_fvg"],
      "quality_stack":lambda x:.01<=x["risk_pct"]<=.03 and x["double_pattern"] and x["fib"] and min(x["true_1h_res_atr"],x["true_4h_res_atr"])<=1.5,
    }
    for m in models:
        summary["filters"][m]={}
        for name,fn in filters.items():
            xs=[x for x in trade_rows if x["model"]==m and fn(x)]
            summary["filters"][m][name]={"full":metrics(xs),"dev":metrics([x for x in xs if x["entry_t"]<split]),"oos":metrics([x for x in xs if x["entry_t"]>=split])}
    # Baseline loser autopsy using v3 post-stop labels.
    losers=[x for x in feature_rows if x.get("eventual_target_after_stop") is not None and x.get("stop_bar") is not None]
    stopped=[x for x in losers if x.get("stop_bar") is not None]
    eventual=[x for x in stopped if x.get("eventual_target_after_stop")]
    summary["loser_autopsy"]={"stopped":len(stopped),"eventual_target_after_stop":len(eventual),
      "eventual_rate":safe_div(len(eventual),len(stopped)),
      "median_post_stop_mfe_r":statistics.median([x.get("post_stop_mfe_r",0) for x in stopped]) if stopped else None,
      "median_bars_stop_to_target":statistics.median([x.get("bars_stop_to_target",-1) for x in eventual]) if eventual else None}
    if trade_rows:
        with (outdir/"stop_model_trades.csv").open("w",newline="",encoding="utf-8") as f:
            w=csv.DictWriter(f,fieldnames=list(trade_rows[0]));w.writeheader();w.writerows(trade_rows)
    if feature_rows:
        keys=sorted(set().union(*(x.keys() for x in feature_rows)))
        with (outdir/"features_v31.csv").open("w",newline="",encoding="utf-8") as f:
            w=csv.DictWriter(f,fieldnames=keys,extrasaction="ignore");w.writeheader();w.writerows(feature_rows)
    (outdir/"summary_v31.json").write_text(json.dumps(summary,indent=2,sort_keys=True),encoding="utf-8")
    lines=["# Structure Confluence v3.1 Research","","SHORT-only; frozen v2 entries; research only.","",
      "## Stop model comparison","","| Model | Slice | N | WR | Avg R | PF | Max DD R | Max loss streak |","|---|---|---:|---:|---:|---:|---:|---:|"]
    for m in models:
        for label,key in (("Full","full"),("Dev","dev"),("OOS","oos")):
            z=summary["models"][m][key]
            lines.append(f"| {m} | {label} | {z.get('trades',0)} | {100*z.get('win_rate',0):.1f}% | {z.get('avg_r',0):.3f} | {z.get('pf') if z.get('pf') is not None else 'n/a'} | {z.get('max_dd_r',0):.2f} | {z.get('max_losing_streak',0)} |")
    lines += ["","## Loser autopsy","",json.dumps(summary["loser_autopsy"],indent=2),"",
      "## Notes","","- HTF levels use actually aggregated completed 1H/4H/1D candles before entry.",
      "- Alternative stops are rejected if resulting structural RR <1.5 or stop distance >8%.",
      "- Same-bar ambiguity remains adverse-first via frozen v2 simulator.",
      "- Dev/OOS split is chronological. Four fixed chronological quarters are also reported as walk-forward stability slices.",
      "- Filters are hypotheses, not production rules; tiny OOS samples must not be promoted."]
    (outdir/"REPORT_v31.md").write_text("\n".join(lines)+"\n",encoding="utf-8")
    print(json.dumps(summary["models"],indent=2),flush=True)

if __name__=="__main__":main()
