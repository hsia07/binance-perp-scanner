#!/usr/bin/env python3
"""Audit how far SHORT losers continue against the position after the original stop.

Research only. Rebuilds frozen v2 SHORT setups and measures, for every baseline stop-out:
- whether the original structural target is later reached within the same 24h horizon;
- bars from stop to target;
- maximum adverse excursion after stop before target/end;
- adverse excursion in original R and percentage terms.
Same-bar treatment is conservative: the full high of a post-stop bar is counted before
crediting a target hit on that bar.
"""
from __future__ import annotations

import argparse, csv, json, statistics, time
from pathlib import Path
from typing import List

import requests

from backtest_structure_confluence_v2 import DAY_MS, Setup, atr14, current_universe, detect_setups, fetch_15m, index_by_time


def pctile(xs:List[float],p:float):
    if not xs:return None
    ys=sorted(xs); pos=(len(ys)-1)*p; lo=int(pos); hi=min(len(ys)-1,lo+1); f=pos-lo
    return ys[lo]*(1-f)+ys[hi]*f


def stats(xs):
    if not xs:return {"n":0}
    return {"n":len(xs),"median":statistics.median(xs),"p75":pctile(xs,.75),"p90":pctile(xs,.90),"p95":pctile(xs,.95),"max":max(xs)}


def audit_setup(s:Setup,bars):
    idx=index_by_time(bars); ei=idx.get(s.entry_t)
    if ei is None:return None
    risk=s.stop-s.entry
    if risk<=0:return None
    end=min(len(bars)-1,ei+96)
    stop_i=None
    # Baseline static path: adverse stop first, then target.
    for j in range(ei,end+1):
        b=bars[j]
        if b.h>=s.stop:
            stop_i=j; break
        if b.l<=s.structural_target:
            return None  # winner, not a stopped loser
    if stop_i is None:return None

    max_high=s.stop
    target_i=None
    for j in range(stop_i,end+1):
        b=bars[j]
        max_high=max(max_high,b.h)
        # Conservative: count full candle high before crediting its low hitting target.
        if j>stop_i and b.l<=s.structural_target:
            target_i=j; break
    eventual=target_i is not None
    extra=max(0.0,(max_high-s.stop)/risk)
    adverse=(max_high-s.entry)/risk
    adverse_pct=max_high/s.entry-1.0
    return {
        "symbol":s.symbol,"entry_t":s.entry_t,"entry":s.entry,"stop":s.stop,"target":s.structural_target,
        "risk_pct":s.risk_pct,"target_rr":s.target_rr,"stop_i":stop_i,"eventual_target":eventual,
        "bars_stop_to_target":(target_i-stop_i if eventual else -1),
        "max_high_after_stop":max_high,"extra_beyond_stop_r":extra,
        "max_adverse_from_entry_r":adverse,"max_adverse_pct":adverse_pct,
    }


def summarize(rows):
    stopped=len(rows); ev=[r for r in rows if r["eventual_target"]]; never=[r for r in rows if not r["eventual_target"]]
    def group(rs):
        return {
            "count":len(rs),
            "extra_beyond_stop_r":stats([r["extra_beyond_stop_r"] for r in rs]),
            "max_adverse_from_entry_r":stats([r["max_adverse_from_entry_r"] for r in rs]),
            "max_adverse_pct":stats([r["max_adverse_pct"] for r in rs]),
            "extra_r_thresholds":{str(x):sum(r["extra_beyond_stop_r"]>=x for r in rs) for x in (.25,.5,1,2,3,5)},
            "adverse_pct_thresholds":{str(x):sum(r["max_adverse_pct"]>=x for r in rs) for x in (.02,.03,.05,.075,.10,.15,.20)},
        }
    bars=[r["bars_stop_to_target"] for r in ev]
    return {
        "stopped":stopped,"eventual_target":len(ev),"eventual_rate":len(ev)/stopped if stopped else 0,
        "eventual_timing":{
            "bars_stats":stats(bars),
            "within_1h_4bars":sum(x<=4 for x in bars),
            "within_2h_8bars":sum(x<=8 for x in bars),
            "within_4h_16bars":sum(x<=16 for x in bars),
            "within_8h_32bars":sum(x<=32 for x in bars),
            "within_16h_64bars":sum(x<=64 for x in bars),
            "within_24h_96bars":sum(x<=96 for x in bars),
        },
        "eventual":group(ev),"never_target":group(never),"all_stopped":group(rows),
        "note":"Liquidation is not inferred directly. Exact liquidation depends on leverage, margin mode, maintenance margin, fees and exchange rules; max_adverse_pct is the observed price rise from entry for comparison."
    }


def main():
    ap=argparse.ArgumentParser();ap.add_argument("--days",type=int,default=365);ap.add_argument("--top-symbols",type=int,default=80)
    ap.add_argument("--min-current-quote-volume",type=float,default=10_000_000);ap.add_argument("--min-event-quote-volume",type=float,default=5_000_000)
    ap.add_argument("--pump-threshold",type=float,default=.15);ap.add_argument("--dump-threshold",type=float,default=.15)
    ap.add_argument("--output-dir",default="backtest_results/post_stop_excursion_audit")
    args=ap.parse_args();out=Path(args.output_dir);out.mkdir(parents=True,exist_ok=True)
    sess=requests.Session();sess.headers.update({"User-Agent":"post-stop-excursion-audit"})
    end_ms=int(time.time()*1000);start_ms=end_ms-args.days*DAY_MS
    syms=current_universe(sess,args.top_symbols,args.min_current_quote_volume); rows=[]; errors=[]
    for n,sym in enumerate(syms,1):
        try:
            bars=fetch_15m(sess,sym,start_ms,end_ms)
            setups=[s for s in detect_setups(sym,bars,args.pump_threshold,args.dump_threshold,args.min_event_quote_volume) if s.side=="SHORT"]
            for s in setups:
                r=audit_setup(s,bars)
                if r: rows.append(r)
            print(f"[{n}/{len(syms)}] {sym}: {len(setups)} shorts",flush=True)
        except Exception as e:
            errors.append({"symbol":sym,"error":repr(e)});print(f"ERROR {sym}: {e!r}",flush=True)
    rows.sort(key=lambda x:x["entry_t"])
    if rows:
        with (out/"post_stop_excursions.csv").open("w",newline="",encoding="utf-8") as f:
            w=csv.DictWriter(f,fieldnames=list(rows[0].keys()));w.writeheader();w.writerows(rows)
    summary=summarize(rows);summary["errors"]=errors;summary["meta"]=vars(args)
    (out/"summary.json").write_text(json.dumps(summary,indent=2,sort_keys=True),encoding="utf-8")
    print(json.dumps(summary,indent=2,sort_keys=True),flush=True)

if __name__=="__main__":main()
