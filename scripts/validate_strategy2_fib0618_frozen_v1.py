#!/usr/bin/env python3
"""Frozen symbol-disjoint validation for Strategy 2.

NO TUNING / RESEARCH ONLY / NO ORDER PLACEMENT.

Frozen candidate (selected before this validation is run):
- SHORT only
- Strategy 2C HTF S/R + liquidity sweep/reclaim + Fib confluence
- original midpoint LIMIT entry
- 8h TTL, stale fills forbidden
- FIB_NEAR_0618 exactly as defined in research_strategy2_setup_quality_v22.py
  (entry distance <= 20% of the already-required 0.50-0.786 Fib-zone width
   from the mapped 0.618 location)
- FULL_2R exit exactly as defined in v2.2

Validation universe is fixed below and is disjoint from the 20-symbol discovery
basket used by Strategy 2. It is intentionally frozen in source before results.
This is a symbol-disjoint replication, not a claim of fully time-untouched data.
"""
from __future__ import annotations

import json
import statistics
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

from scripts.research_strategy2_htf_fib_v1 import load_1h, atr_hours, COST_RATE
from scripts.research_strategy2_liq_fib_sr_v2 import detect_signals, fill_status
from scripts.research_strategy2_setup_quality_v22 import feature_row, passes, simulate_exit

OUTDIR = Path("backtest_results/strategy2_fib0618_frozen_v1")
TTL_H = 8
FILTER = "FIB_NEAR_0618"
EXIT_CFG = {"tp1_frac": 0.0, "be": False}
CUTOFF_MS = int(datetime(2024, 7, 1, tzinfo=timezone.utc).timestamp() * 1000)

# Fixed before running. None overlap the original Strategy-2 20-symbol basket.
SYMBOLS = (
    "ALGOUSDT","SANDUSDT","MANAUSDT","THETAUSDT","XTZUSDT",
    "EOSUSDT","RUNEUSDT","CRVUSDT","SUSHIUSDT","SNXUSDT",
    "KAVAUSDT","CHZUSDT","1INCHUSDT","ZECUSDT","DASHUSDT",
    "COMPUSDT","MKRUSDT","YFIUSDT","KSMUSDT","ENJUSDT",
)


def metrics(rows):
    n=len(rows); filled=[r for r in rows if r["filled"]]
    vals=[float(r["net_r"]) for r in filled]
    gp=sum(x for x in vals if x>0); gl=-sum(x for x in vals if x<0)
    eq=peak=dd=0.0
    for r in sorted(filled,key=lambda x:x["signal_t"]):
        x=float(r["net_r"]); eq+=x; peak=max(peak,eq); dd=max(dd,peak-eq)
    return {
        "signals":n,"filled":len(filled),"fill_rate":len(filled)/n if n else None,
        "win_rate":sum(x>0 for x in vals)/len(vals) if vals else None,
        "avg_r_filled":statistics.mean(vals) if vals else None,
        "median_r_filled":statistics.median(vals) if vals else None,
        "avg_r_per_signal":sum(vals)/n if n else None,
        "pf":gp/gl if gl>0 else None,"sum_r":sum(vals),"max_dd_r":dd,
        "stale_touch_rate":sum(bool(r.get("stale_touch_next24h")) for r in rows)/n if n else None,
    }


def main():
    OUTDIR.mkdir(parents=True,exist_ok=True)
    btc=load_1h("BTCUSDT"); btc_close={b.t:b.c for b in btc}
    rows=[]; coverage={}; errors=[]
    for n,sym in enumerate(SYMBOLS,1):
        try:
            bars=load_1h(sym); atrh=atr_hours(bars)
            sigs=[s for s in detect_signals(sym,bars) if s.setup=="2C_SR_LIQ_FIB" and s.side=="SHORT"]
            kept=0
            for sig in sigs:
                f=feature_row(sig,bars,atrh,btc_close)
                if not passes(FILTER,f):
                    continue
                kept+=1
                fs=fill_status(sig,bars,TTL_H)
                r={**asdict(sig),**f,**fs,"filled":fs["status"]=="FILLED"}
                if r["filled"]:
                    r.update(simulate_exit(sig,bars,int(fs["fill_i"]),EXIT_CFG))
                else:
                    r.update({"gross_r":0.0,"net_r":0.0,"outcome":"NO_FILL","tp1_hit":False})
                rows.append(r)
            coverage[sym]={"bars":len(bars),"raw_candidate_signals":len(sigs),"frozen_kept":kept}
            print(f"[{n}/{len(SYMBOLS)}] {sym}: raw={len(sigs)} kept={kept}",flush=True)
        except Exception as exc:
            errors.append({"symbol":sym,"error":repr(exc)})
            print(f"ERROR {sym}: {exc!r}",flush=True)

    pre=[r for r in rows if r["signal_t"]<CUTOFF_MS]
    post=[r for r in rows if r["signal_t"]>=CUTOFF_MS]
    full=metrics(rows); mpre=metrics(pre); mpost=metrics(post)
    # Pre-registered one-shot pass rule. Do not change after seeing this run.
    passed=(
        not errors and full["filled"]>=30 and (full["pf"] or 0)>1.10
        and (full["avg_r_per_signal"] or -999)>0
        and mpre["filled"]>=10 and mpost["filled"]>=10
        and (mpre["avg_r_per_signal"] or -999)>0
        and (mpost["avg_r_per_signal"] or -999)>0
    )
    report={
        "generated_at_utc":datetime.now(timezone.utc).isoformat(),
        "research_only":True,"order_placement":False,"frozen":True,
        "validation_type":"symbol_disjoint_one_shot_replication",
        "candidate":{"side":"SHORT","setup":"2C_SR_LIQ_FIB","filter":"FIB_NEAR_0618","entry":"original midpoint LIMIT","ttl_h":8,"exit":"FULL_2R"},
        "symbols":list(SYMBOLS),"coverage":coverage,"errors":errors,
        "metrics":{"full":full,"pre_2024_07":mpre,"post_2024_07":mpost},
        "pass_rule":{"filled_full_min":30,"pf_full_gt":1.10,"avg_r_per_signal_full_gt":0,"filled_each_half_min":10,"avg_r_per_signal_each_half_gt":0},
        "passed":passed,
        "notes":[
            "This basket is disjoint from the original 20-symbol discovery basket and was frozen before results.",
            "The historical dates themselves were previously visible on other symbols, so this is not fully time-untouched validation.",
            "No parameter changes are permitted based on this run; a failure is a failure.",
        ],
    }
    (OUTDIR/"summary.json").write_text(json.dumps(report,indent=2,sort_keys=True),encoding="utf-8")
    print(json.dumps({"errors":errors,"signals":len(rows),"passed":passed,"metrics":report["metrics"]},indent=2),flush=True)
    return 0 if not errors else 2

if __name__=="__main__": raise SystemExit(main())
