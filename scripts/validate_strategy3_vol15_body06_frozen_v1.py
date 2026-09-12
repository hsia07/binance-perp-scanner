#!/usr/bin/env python3
"""Frozen symbol-disjoint validation for Strategy 3.

NO TUNING / RESEARCH ONLY / NO ORDER PLACEMENT.

Frozen candidate (selected before this validation is run):
- direct SHORT triangle breakout only
- volume ratio >= 1.5x prior-24h median quote volume
- breakout candle body >= 0.60 ATR
- next-1h-open entry
- original structural stop from triangle v1
- fixed 2R target, 48h maximum hold

Validation universe is fixed below and disjoint from the 20-symbol discovery basket.
This is a one-shot symbol-disjoint replication. Historical dates were previously
seen on other symbols, so it is not fully time-untouched validation.
"""
from __future__ import annotations

import json
import statistics
from datetime import datetime, timezone
from pathlib import Path

from scripts.research_strategy4_triangle_breakout_v1 import load_1h, atr, pivots, detect_signals
from scripts.research_strategy3_triangle_short_quality_v2 import ema, feature_row, passes, simulate

OUTDIR=Path("backtest_results/strategy3_vol15_body06_frozen_v1")
FILTER="VOL15_BODY06"
RR=2.0
HOLD_H=48
CUTOFF_MS=int(datetime(2024,7,1,tzinfo=timezone.utc).timestamp()*1000)

SYMBOLS=(
    "ALGOUSDT","SANDUSDT","MANAUSDT","THETAUSDT","XTZUSDT",
    "EOSUSDT","RUNEUSDT","CRVUSDT","SUSHIUSDT","SNXUSDT",
    "KAVAUSDT","CHZUSDT","1INCHUSDT","ZECUSDT","DASHUSDT",
    "COMPUSDT","MKRUSDT","YFIUSDT","KSMUSDT","ENJUSDT",
)


def metrics(rows):
    vals=[float(r["net_r"]) for r in sorted(rows,key=lambda x:x["signal_t"])]
    gp=sum(x for x in vals if x>0); gl=-sum(x for x in vals if x<0)
    eq=peak=dd=0.0; streak=best=0
    for x in vals:
        eq+=x; peak=max(peak,eq); dd=max(dd,peak-eq)
        if x<=0: streak+=1; best=max(best,streak)
        else: streak=0
    return {
        "trades":len(vals),"win_rate":sum(x>0 for x in vals)/len(vals) if vals else None,
        "avg_r":statistics.mean(vals) if vals else None,
        "median_r":statistics.median(vals) if vals else None,
        "pf":gp/gl if gl>0 else None,"sum_r":sum(vals),"max_dd_r":dd,"max_losing_streak":best,
    }


def main():
    OUTDIR.mkdir(parents=True,exist_ok=True)
    rows=[]; coverage={}; errors=[]
    for n,sym in enumerate(SYMBOLS,1):
        try:
            bars=load_1h(sym); a=atr(bars); ph,pl=pivots(bars); e72=ema([b.c for b in bars],72)
            sigs=[s for s in detect_signals(sym,bars) if s.variant=="4A_DIRECT" and s.side=="SHORT"]
            kept=0
            for sig in sigs:
                f=feature_row(sig,bars,a,ph,pl,e72)
                if f is None or not passes(FILTER,f): continue
                kept+=1
                out=simulate(sig,bars,RR,HOLD_H)
                if out is None: continue
                rows.append({"symbol":sym,"signal_t":sig.signal_t,**f,**out})
            coverage[sym]={"bars":len(bars),"raw_short_direct":len(sigs),"frozen_kept":kept}
            print(f"[{n}/{len(SYMBOLS)}] {sym}: raw={len(sigs)} kept={kept}",flush=True)
        except Exception as exc:
            errors.append({"symbol":sym,"error":repr(exc)})
            print(f"ERROR {sym}: {exc!r}",flush=True)
    pre=[r for r in rows if r["signal_t"]<CUTOFF_MS]; post=[r for r in rows if r["signal_t"]>=CUTOFF_MS]
    full=metrics(rows); mpre=metrics(pre); mpost=metrics(post)
    passed=(
        not errors and full["trades"]>=100 and (full["pf"] or 0)>1.10 and (full["avg_r"] or -999)>0
        and mpre["trades"]>=30 and mpost["trades"]>=30
        and (mpre["avg_r"] or -999)>0 and (mpost["avg_r"] or -999)>0
        and (mpre["pf"] or 0)>1.05 and (mpost["pf"] or 0)>1.05
    )
    report={
        "generated_at_utc":datetime.now(timezone.utc).isoformat(),
        "research_only":True,"order_placement":False,"frozen":True,
        "validation_type":"symbol_disjoint_one_shot_replication",
        "candidate":{"side":"SHORT","entry":"next 1h open","filter":"VOL15_BODY06","volume_ratio_min":1.5,"body_atr_min":0.60,"rr":2.0,"hold_h":48},
        "symbols":list(SYMBOLS),"coverage":coverage,"errors":errors,
        "metrics":{"full":full,"pre_2024_07":mpre,"post_2024_07":mpost},
        "pass_rule":{"trades_full_min":100,"pf_full_gt":1.10,"avg_r_full_gt":0,"trades_each_half_min":30,"pf_each_half_gt":1.05,"avg_r_each_half_gt":0},
        "passed":passed,
        "notes":[
            "This basket is disjoint from the original triangle 20-symbol discovery basket and was frozen before results.",
            "Historical dates themselves were previously visible on other symbols, so this is not fully time-untouched validation.",
            "No parameter changes are permitted based on this run; a failure is a failure.",
        ],
    }
    (OUTDIR/"summary.json").write_text(json.dumps(report,indent=2,sort_keys=True),encoding="utf-8")
    print(json.dumps({"errors":errors,"trades":len(rows),"passed":passed,"metrics":report["metrics"]},indent=2),flush=True)
    return 0 if not errors else 2

if __name__=="__main__": raise SystemExit(main())
