#!/usr/bin/env python3
"""Future-only validation for frozen BOS body displacement >=0.5 ATR.

Research only. No order placement. The entry itself remains frozen Strategy-1
Candidate-A: SHORT / FAILED_RECLAIM / pump>=20% / Fib required / STATIC exit.
Only post-freeze resolved trades are evaluated. The 0.5 ATR threshold is never tuned.
"""
from __future__ import annotations

import csv
import json
import math
import random
import statistics
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

from scripts.backtest_structure_confluence_v2 import atr14, fetch_15m, simulate
from scripts.backtest_structure_confluence_v3_2 import current_universe_meta
from scripts.causal_confluence_lab_v1 import build_mode_setups
from scripts.strategy1_entry_quality_autopsy_v2 import add_micro_features, cost_r

SPEC = Path("research_specs/bos_disp_forward_validation_v1.json")
OUT = Path("backtest_results/bos_disp_forward_validation_v1")
ENTRY_MODE = "FAILED_RECLAIM"
PUMP_MIN = 0.20
TOP_N = 80
MIN_CURRENT_QV = 10_000_000.0
MIN_EVENT_QV = 5_000_000.0
BASE_COST = 0.001
WARMUP = timedelta(days=14)
LOOKBACK = timedelta(days=240)


def f(x, default=None):
    try:
        if x is None or x == "": return default
        v = float(x)
        return v if math.isfinite(v) else default
    except (TypeError, ValueError):
        return default


def i(x, default=0):
    try: return int(float(x))
    except (TypeError, ValueError): return default


def parse_dt(x):
    return datetime.fromisoformat(str(x).replace("Z", "+00:00")).astimezone(timezone.utc)


def max_dd(vals):
    eq = peak = dd = 0.0
    for x in vals:
        eq += x; peak = max(peak, eq); dd = max(dd, peak-eq)
    return dd


def metrics(rows, key="net_r_0010"):
    vals = [float(r[key]) for r in sorted(rows, key=lambda z: int(z["entry_t"])) if r.get(key) is not None]
    if not vals:
        return {"n":0,"pf":None,"avg_r":None,"sum_r":0.0,"max_dd_r":0.0,"win_rate":None}
    gp = sum(x for x in vals if x>0); gl = -sum(x for x in vals if x<=0)
    return {"n":len(vals),"pf":gp/gl if gl>0 else None,"avg_r":statistics.mean(vals),
            "median_r":statistics.median(vals),"sum_r":sum(vals),"max_dd_r":max_dd(vals),
            "win_rate":sum(x>0 for x in vals)/len(vals)}


def bootstrap_delta(high, low, iterations=5000, seed=50001):
    a=[float(r["net_r_0010"]) for r in high]; b=[float(r["net_r_0010"]) for r in low]
    if not a or not b:
        return {"iterations":iterations,"probability_delta_gt_zero":None,"observed_delta_avg_r":None}
    rng=random.Random(seed); gt=0; ds=[]
    for _ in range(iterations):
        ma=sum(a[rng.randrange(len(a))] for _ in range(len(a)))/len(a)
        mb=sum(b[rng.randrange(len(b))] for _ in range(len(b)))/len(b)
        d=ma-mb; ds.append(d); gt += d>0
    ds.sort()
    def q(p): return ds[min(len(ds)-1,max(0,int(round((len(ds)-1)*p))))]
    return {"iterations":iterations,"probability_delta_gt_zero":gt/iterations,
            "observed_delta_avg_r":statistics.mean(a)-statistics.mean(b),
            "delta_p5":q(.05),"delta_p50":q(.50),"delta_p95":q(.95)}


def main():
    spec=json.loads(SPEC.read_text(encoding="utf-8"))
    freeze=parse_dt(spec["freeze_date_utc"]); freeze_ms=int(freeze.timestamp()*1000)
    threshold=float(spec["threshold_frozen"]); gate=spec["future_gate"]
    now=datetime.now(timezone.utc); end_ms=int(now.timestamp()*1000)
    fetch_start=max(freeze-WARMUP, now-LOOKBACK-WARMUP)
    start_ms=int(fetch_start.timestamp()*1000)

    sess=requests.Session(); sess.headers.update({"User-Agent":"bos-disp-forward-validation-v1"})
    universe=current_universe_meta(sess, TOP_N, MIN_CURRENT_QV)
    rows=[]; errors=[]; coverage=[]
    for n,meta in enumerate(universe,1):
        sym=meta["symbol"]
        onboard=int(meta.get("onboard_date") or start_ms)
        s=max(start_ms,onboard)
        if s>=end_ms: continue
        try:
            bars=fetch_15m(sess,sym,s,end_ms-1)
            idx={x.t:j for j,x in enumerate(bars)}; atr=atr14(bars)
            pairs=build_mode_setups(sym,bars,ENTRY_MODE,.15,MIN_EVENT_QV)
            frozen=[(setup,ctx) for setup,ctx in pairs if setup.entry_t>=freeze_ms and setup.event_return>=PUMP_MIN and bool(setup.fib)]
            emitted=0
            for setup,ctx in frozen:
                if setup.entry_t not in idx: continue
                res=simulate(setup,bars,"STATIC",BASE_COST)
                if res is None: continue
                feat=add_micro_features(setup,ctx,bars,idx,atr)
                row={
                    "symbol":sym,"entry_t":setup.entry_t,"event_return":setup.event_return,
                    "target_rr":setup.target_rr,"risk_pct":setup.risk_pct,
                    "gross_r":float(res.gross_r),"net_r_0010":float(res.gross_r)-cost_r(setup,BASE_COST),
                    "bos_body_atr":feat.get("bos_body_atr"),
                }
                stress=float(gate["cost_stress_rate"])
                row["net_r_stress"]=float(res.gross_r)-cost_r(setup,stress)
                rows.append(row); emitted += 1
            coverage.append({"symbol":sym,"bars":len(bars),"frozen_entries":len(frozen),"resolved_rows":emitted})
            print(f"[{n}/{len(universe)}] {sym}: future={len(frozen)} resolved={emitted}",flush=True)
        except Exception as exc:
            errors.append({"symbol":sym,"error":repr(exc)})
            print(f"ERROR {sym}: {exc!r}",flush=True)

    rows.sort(key=lambda r:int(r["entry_t"]))
    kept=[r for r in rows if f(r.get("bos_body_atr"),-999)>=threshold]
    vetoed=[r for r in rows if f(r.get("bos_body_atr"),-999)<threshold]
    base=metrics(rows); km=metrics(kept); vm=metrics(vetoed)
    stress=metrics(kept,key="net_r_stress")
    delta=None if km.get("avg_r") is None or vm.get("avg_r") is None else km["avg_r"]-vm["avg_r"]
    boot=bootstrap_delta(kept,vetoed)
    days=max(0,int((now-freeze).total_seconds()//86400))
    checks={
      "minimum_calendar_days": days>=int(gate["minimum_calendar_days"]),
      "minimum_total_future_trades": len(rows)>=int(gate["minimum_total_future_trades"]),
      "minimum_kept_trades": len(kept)>=int(gate["minimum_kept_trades"]),
      "minimum_vetoed_trades": len(vetoed)>=int(gate["minimum_vetoed_trades"]),
      "kept_pf": (km.get("pf") or 0)>=float(gate["kept_pf_min"]),
      "kept_avg_r": km.get("avg_r") is not None and km["avg_r"]>=float(gate["kept_avg_r_min"]),
      "delta_avg_r": delta is not None and delta>=float(gate["kept_minus_vetoed_avg_r_min"]),
      "bootstrap_delta": boot.get("probability_delta_gt_zero") is not None and boot["probability_delta_gt_zero"]>=float(gate["bootstrap_probability_delta_gt_zero_min"]),
      "cost_stress_pf": (stress.get("pf") or 0)>=float(gate["cost_stress_pf_min"]),
      "collection_errors_zero": len(errors)==0,
    }
    sample_evaluable=days>=int(gate["minimum_calendar_days"]) and len(rows)>=int(gate["minimum_total_future_trades"]) and len(kept)>=int(gate["minimum_kept_trades"]) and len(vetoed)>=int(gate["minimum_vetoed_trades"])
    result={
      "version":spec["version"],"research_only":True,"order_placement":False,
      "freeze_date_utc":spec["freeze_date_utc"],"as_of_utc":now.isoformat(),
      "calendar_days_since_freeze":days,"threshold_frozen":threshold,
      "future_rows":len(rows),"kept_rows":len(kept),"vetoed_rows":len(vetoed),
      "base":base,"bos_ge_0_5atr":km,"bos_lt_0_5atr":vm,"delta_avg_r":delta,
      "cost_stress":{"rate":gate["cost_stress_rate"],"metrics":stress},"bootstrap":boot,
      "coverage":coverage,"errors":errors,"checks":checks,"sample_evaluable":sample_evaluable,
      "validation_pass":sample_evaluable and all(checks.values()),
      "note":"Threshold frozen at 0.5 ATR; do not retune on this future sample."
    }
    OUT.mkdir(parents=True,exist_ok=True)
    (OUT/"gate_status.json").write_text(json.dumps(result,indent=2,sort_keys=True),encoding="utf-8")
    with (OUT/"future_rows.csv").open("w",newline="",encoding="utf-8") as fh:
        keys=["symbol","entry_t","event_return","target_rr","risk_pct","gross_r","net_r_0010","net_r_stress","bos_body_atr"]
        w=csv.DictWriter(fh,fieldnames=keys); w.writeheader(); w.writerows(rows)
    print(json.dumps({k:result[k] for k in ("future_rows","kept_rows","vetoed_rows","sample_evaluable","validation_pass")},indent=2),flush=True)


if __name__=="__main__":
    main()
