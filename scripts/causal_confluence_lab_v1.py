#!/usr/bin/env python3
"""Causal confluence / entry-timing research lab v1.

Research only. No order placement, no strategy mutation.

Purpose:
1) Rebuild fully-causal SHORT-after-pump setups using the REARM_6H horizon.
2) Compare pre-specified causal entry modes.
3) Explore a bounded family of signal-quality filters and combinations.
4) Identify repeatable veto candidates (conditions under which SHORTs should not be taken).

Important: this is exploratory model selection, NOT untouched validation. Ranking uses
cross-year / rolling-block stability and minimum sample sizes to reduce overfitting.
Any candidate promoted from this lab must be frozen and tested separately.
"""
from __future__ import annotations

import itertools
import json
import math
import statistics
import time
from dataclasses import asdict, replace
from datetime import datetime, timezone
from pathlib import Path

import requests

from scripts.backtest_structure_confluence_v2 import (
    DAY_MS, Setup, atr14, bearish_fvgs, bearish_rejection, fetch_15m,
    four_hour_background_ok, overlaps, pivots, recent_index, rolling_sum, simulate,
)
from scripts.backtest_structure_confluence_v3_2 import current_universe_meta, metric_rows
from scripts.autopsy_causal_bullish_reversal_v1 import detect_structure

OUTDIR = Path("backtest_results/causal_confluence_lab_v1")
ENTRY_MODES = (
    "NEXT_OPEN",
    "FAILED_RECLAIM",
    "REJECTION_LOW_BREAK_4",
    "MICRO_BOS_4",
)
BASE_COST = .001


def first_1h_confirm_idx(bars, start_i, end_i, level):
    for j in range(max(0, start_i), min(len(bars), end_i + 1)):
        dt = datetime.fromtimestamp(bars[j].t / 1000, tz=timezone.utc)
        if dt.minute == 45 and bars[j].c < level:
            return j
    return None


def bool_features_before_entry(bars, entry_i):
    completed = bars[:entry_i]
    s15 = detect_structure(completed[-192:], "15m") if completed else {}
    return {
        "bullish15": bool(s15.get("bullish_structure", False)),
        "w15_hold": bool(s15.get("w_breakout_hold", False)),
        "hl15": bool(s15.get("higher_low", False)),
        "bull_bos15": bool(s15.get("bullish_bos", False)),
    }


def rejection_quality(b):
    rng = b.h - b.l
    if rng <= 0:
        return 0.0, 1.0
    body = abs(b.c - b.o)
    upper = b.h - max(b.o, b.c)
    wick_body = upper / max(body, 1e-12)
    close_pos = (b.c - b.l) / rng
    return wick_body, close_pos


def median(xs):
    return statistics.median(xs) if xs else None


def find_trigger(bars, retest_i, stop_j, mode, neckline):
    """Return (signal_i, reference_retest_i), where entry is signal_i+1 open."""
    if mode == "NEXT_OPEN":
        return retest_i, retest_i
    if mode == "FAILED_RECLAIM":
        b = bars[retest_i]
        if b.h >= neckline and b.c < neckline:
            return retest_i, retest_i
        return None
    last = min(stop_j - 1, retest_i + 4)
    if mode == "REJECTION_LOW_BREAK_4":
        level = bars[retest_i].l
        for k in range(retest_i + 1, last + 1):
            if bars[k].c < level:
                return k, retest_i
        return None
    if mode == "MICRO_BOS_4":
        for k in range(retest_i + 1, last + 1):
            lo = max(0, k - 4)
            if k > lo and bars[k].c < min(x.l for x in bars[lo:k]):
                return k, retest_i
        return None
    raise ValueError(mode)


def build_mode_setups(symbol, bars, mode, pump_threshold=.15, min_event_qv=5_000_000.0):
    if len(bars) < 300:
        return []
    atr = atr14(bars)
    ph, pl = pivots(bars)
    qv24 = rolling_sum([b.qv for b in bars], 96)
    out = []
    last_event = -10000

    for i in range(100, len(bars) - 150):
        if atr[i] is None or atr[i] <= 0 or i - last_event < 48 or not ph[i]:
            continue
        base = min(b.l for b in bars[i-96:i])
        event_ret = bars[i].h / base - 1 if base > 0 else 0
        if event_ret < pump_threshold or qv24[i] < min_event_qv:
            continue
        neck_i = recent_index(pl, max(5, i-32), i-3)
        if neck_i is None:
            continue
        neckline = bars[neck_i].l
        double = any(
            ph[k] and abs(bars[k].h-bars[i].h) <= max(.015*bars[i].h, 1.25*atr[i])
            for k in range(max(5, i-32), i-3)
        )
        bos_i = next((j for j in range(i+3, min(len(bars)-110, i+36)) if bars[j].c < neckline), None)
        if bos_i is None:
            continue
        breakdown = min(b.l for b in bars[i:bos_i+1])
        rng = bars[i].h - breakdown
        if rng <= 0 or not four_hour_background_ok(bars, bos_i, "SHORT"):
            continue
        fib_lo = breakdown + .50*rng
        fib_hi = breakdown + .786*rng
        fvgs = bearish_fvgs(bars, max(i-2, bos_i-20), bos_i+1)
        confirm_i = first_1h_confirm_idx(bars, bos_i, min(len(bars)-101, bos_i+24), neckline)
        if confirm_i is None:
            continue
        start_j = confirm_i + 1
        stop_j = min(len(bars)-100, confirm_i+25)
        if start_j >= stop_j:
            continue

        accepted = None
        for j in range(start_j, stop_j):
            a = atr[j]
            if not a:
                continue
            if bars[j].c > bars[i].h:
                break
            fs = {
                "fib": overlaps(bars[j].l, bars[j].h, fib_lo, fib_hi),
                "neckline": bars[j].h >= neckline-.30*a and bars[j].l <= neckline+.30*a,
                "fvg": any(overlaps(bars[j].l, bars[j].h, z0, z1) for z0, z1 in fvgs),
                "double": double,
            }
            if sum(bool(v) for v in fs.values()) < 2 or not bearish_rejection(bars[j]):
                continue
            trig = find_trigger(bars, j, stop_j, mode, neckline)
            if trig is None:
                continue
            signal_i, ref_retest_i = trig
            entry_i = signal_i + 1
            if entry_i >= len(bars)-96 or entry_i >= stop_j + 1:
                continue
            entry = bars[entry_i].o
            a2 = atr[entry_i] or atr[entry_i-1]
            retest = max(b.h for b in bars[bos_i+1:signal_i+1])
            stop = retest + max(.15*a2, .0015*entry)
            if stop <= entry:
                continue
            risk = stop-entry
            target = breakdown
            reward = entry-target
            if risk <= 0 or reward <= 0 or entry <= 0:
                continue
            rr = reward/risk
            risk_pct = risk/entry
            if not (0.01 <= risk_pct <= 0.03) or rr < 1.5:
                continue
            retrace = (bars[ref_retest_i].h-breakdown)/rng if rng > 0 else None
            wb, cp = rejection_quality(bars[ref_retest_i])
            prev_qv = [b.qv for b in bars[max(0,ref_retest_i-8):ref_retest_i]]
            med_qv = median(prev_qv)
            vol_contract = bool(med_qv and bars[ref_retest_i].qv <= med_qv)
            feats = bool_features_before_entry(bars, entry_i)
            names = [k for k,v in fs.items() if v]
            setup = Setup(
                symbol, "SHORT", bars[i].t, bars[bos_i].t, bars[entry_i].t,
                entry, stop, target, risk_pct, rr, "+".join(names),
                bool(fs["double"]), bool(fs["fib"]), bool(fs["neckline"]), bool(fs["fvg"]),
                True, True, event_ret, qv24[i], bars[i].h, neckline, breakdown, retest,
            )
            accepted = (setup, {
                "entry_mode": mode,
                "event_i": i,
                "bos_i": bos_i,
                "confirm_i": confirm_i,
                "retest_i": ref_retest_i,
                "signal_i": signal_i,
                "confirm_lag_bars": confirm_i-bos_i,
                "retest_lag_bars": ref_retest_i-confirm_i,
                "confluence_n": len(names),
                "retrace_frac": retrace,
                "wick_body": wb,
                "close_pos": cp,
                "volume_contract": vol_contract,
                **feats,
            })
            break
        if accepted is not None:
            out.append(accepted)
            last_event = i
    return out


def safe_metric(rows):
    return metric_rows(rows) if rows else {"trades": 0}


def by_year(rows):
    out = {}
    years = sorted(set(datetime.fromtimestamp(r["entry_t"]/1000,tz=timezone.utc).year for r in rows))
    for y in years:
        xs=[r for r in rows if datetime.fromtimestamp(r["entry_t"]/1000,tz=timezone.utc).year==y]
        out[str(y)] = safe_metric(xs)
    return out


def halfyear_key(ms):
    d=datetime.fromtimestamp(ms/1000,tz=timezone.utc)
    return f"{d.year}-H{1 if d.month<=6 else 2}"


def stability(rows):
    blocks={}
    for r in rows:
        blocks.setdefault(halfyear_key(r["entry_t"]),[]).append(r)
    mets={k:safe_metric(v) for k,v in sorted(blocks.items())}
    avgs=[m.get("avg_r") for m in mets.values() if m.get("trades",0)>=10 and m.get("avg_r") is not None]
    yrs=by_year(rows)
    yavgs=[m.get("avg_r") for m in yrs.values() if m.get("trades",0)>=10 and m.get("avg_r") is not None]
    return {
        "halfyear": mets,
        "positive_halfyear_fraction": (sum(x>0 for x in avgs)/len(avgs)) if avgs else None,
        "median_halfyear_avg_r": statistics.median(avgs) if avgs else None,
        "worst_halfyear_avg_r": min(avgs) if avgs else None,
        "positive_years": sum(x>0 for x in yavgs),
        "year_count": len(yavgs),
        "worst_year_avg_r": min(yavgs) if yavgs else None,
    }


def filter_defs():
    return {
        "no_bullish15": lambda r: not r["bullish15"],
        "conf3": lambda r: r["confluence_n"] >= 3,
        "must_fvg": lambda r: bool(r["fvg"]),
        "must_neckline": lambda r: bool(r["neckline_retest"]),
        "must_fib": lambda r: bool(r["fib"]),
        "must_double": lambda r: bool(r["double_pattern"]),
        "pump20": lambda r: r["event_return"] >= .20,
        "pump30": lambda r: r["event_return"] >= .30,
        "confirm_fast_2h": lambda r: r["confirm_lag_bars"] <= 8,
        "retest_fast_2h": lambda r: r["retest_lag_bars"] <= 8,
        "deep_retrace_618": lambda r: r.get("retrace_frac") is not None and r["retrace_frac"] >= .618,
        "deep_retrace_70": lambda r: r.get("retrace_frac") is not None and r["retrace_frac"] >= .70,
        "strong_rejection": lambda r: r["wick_body"] >= 1.0 and r["close_pos"] <= .35,
        "volume_contract": lambda r: bool(r["volume_contract"]),
        "risk_le_2pct": lambda r: r["risk_pct"] <= .02,
        "risk_le_2_5pct": lambda r: r["risk_pct"] <= .025,
        "rr_ge_2": lambda r: r["target_rr"] >= 2.0,
        "rr_ge_2_5": lambda r: r["target_rr"] >= 2.5,
    }


def evaluate_variant(rows, names, defs, recent_cut):
    xs=[r for r in rows if all(defs[n](r) for n in names)]
    met=safe_metric(xs)
    stab=stability(xs)
    recent=safe_metric([r for r in xs if r["entry_t"]>=recent_cut])
    return {
        "filters": list(names),
        "metrics": met,
        "recent_365d": recent,
        "by_year": by_year(xs),
        "stability": stab,
    }


def veto_audit(rows, feature, recent_cut):
    kept=[r for r in rows if not bool(r.get(feature,False))]
    base=safe_metric(rows); km=safe_metric(kept)
    years=sorted(set(datetime.fromtimestamp(r["entry_t"]/1000,tz=timezone.utc).year for r in rows))
    deltas={}
    for y in years:
        a=[r for r in rows if datetime.fromtimestamp(r["entry_t"]/1000,tz=timezone.utc).year==y]
        k=[r for r in kept if datetime.fromtimestamp(r["entry_t"]/1000,tz=timezone.utc).year==y]
        ma,mk=safe_metric(a),safe_metric(k)
        if ma.get("avg_r") is not None and mk.get("avg_r") is not None:
            deltas[str(y)]=mk["avg_r"]-ma["avg_r"]
    return {
        "feature": feature,
        "vetoed_n": len(rows)-len(kept),
        "kept_n": len(kept),
        "base_avg_r": base.get("avg_r"),
        "kept_avg_r": km.get("avg_r"),
        "delta_avg_r": (km.get("avg_r")-base.get("avg_r")) if km.get("avg_r") is not None and base.get("avg_r") is not None else None,
        "kept_pf": km.get("pf"),
        "kept_dd": km.get("max_dd_r"),
        "year_delta_avg_r": deltas,
        "years_improved": sum(v>0 for v in deltas.values()),
        "recent_365d": safe_metric([r for r in kept if r["entry_t"]>=recent_cut]),
    }


def main():
    days=1095; top_symbols=80; min_current_qv=10_000_000.0; min_event_qv=5_000_000.0
    sess=requests.Session(); sess.headers.update({"User-Agent":"causal-confluence-lab-v1"})
    end_ms=int(time.time()*1000); start_ms=end_ms-days*DAY_MS; recent_cut=end_ms-365*DAY_MS
    universe=current_universe_meta(sess,top_symbols,min_current_qv)
    mode_rows={m:[] for m in ENTRY_MODES}; errors=[]

    for n,meta in enumerate(universe,1):
        sym=meta["symbol"]
        try:
            bars=fetch_15m(sess,sym,max(start_ms,meta["onboard_date"] or start_ms),end_ms)
            for mode in ENTRY_MODES:
                pairs=build_mode_setups(sym,bars,mode,.15,min_event_qv)
                for setup,ctx in pairs:
                    res=simulate(setup,bars,"STATIC",BASE_COST)
                    if res is None: continue
                    row=asdict(res)
                    row.update(ctx)
                    row.update({
                        "risk_pct": setup.risk_pct,
                        "event_t": setup.event_t,
                        "bos_t": setup.bos_t,
                        "year": datetime.fromtimestamp(setup.entry_t/1000,tz=timezone.utc).year,
                    })
                    mode_rows[mode].append(row)
            print(f"[{n}/{len(universe)}] {sym}: "+" ".join(f"{m}={len(mode_rows[m])}" for m in ENTRY_MODES),flush=True)
        except Exception as exc:
            errors.append({"symbol":sym,"error":repr(exc)})
            print(f"ERROR {sym}: {exc!r}",flush=True)

    defs=filter_defs()
    single=list(defs)
    # Bounded search: baseline, every single filter, all pairs, plus triples anchored on no_bullish15.
    combos=[tuple()]+[(x,) for x in single]
    combos += list(itertools.combinations(single,2))
    combos += [("no_bullish15",a,b) for a,b in itertools.combinations([x for x in single if x!="no_bullish15"],2)]
    # de-duplicate canonicalized tuples
    seen=set(); uniq=[]
    for c in combos:
        c=tuple(sorted(set(c)))
        if c not in seen:
            seen.add(c); uniq.append(c)

    report={
        "generated_at_utc":datetime.now(timezone.utc).isoformat(),
        "research_only":True,
        "order_placement":False,
        "exploratory_multiple_comparisons":True,
        "tested_filter_combinations_per_entry_mode":len(uniq),
        "entry_modes":{},
        "errors":errors,
    }

    for mode in ENTRY_MODES:
        rows=sorted(mode_rows[mode],key=lambda r:r["entry_t"])
        ev=[]
        for c in uniq:
            x=evaluate_variant(rows,c,defs,recent_cut)
            if x["metrics"].get("trades",0)>=40:
                ev.append(x)
        def rank_key(x):
            m=x["metrics"]; s=x["stability"]; r=x["recent_365d"]
            n=m.get("trades",0); avg=m.get("avg_r") if m.get("avg_r") is not None else -999
            ravg=r.get("avg_r") if r.get("avg_r") is not None else -999
            pos=s.get("positive_halfyear_fraction") if s.get("positive_halfyear_fraction") is not None else -1
            wy=s.get("worst_year_avg_r") if s.get("worst_year_avg_r") is not None else -999
            # Stability-first ordering; not a claim of unbiased optimization.
            return (s.get("positive_years",0),pos,min(avg,ravg),wy,math.log(max(n,1)))
        ev_sorted=sorted(ev,key=rank_key,reverse=True)
        robust=[x for x in ev_sorted if x["metrics"].get("trades",0)>=120 and x["stability"].get("positive_years",0)>=3 and (x["recent_365d"].get("avg_r") or -999)>0 and (x["metrics"].get("pf") or 0)>1.05]

        veto_features=[
            "bullish15","w15_hold","hl15","bull_bos15","volume_contract",
            "fvg","fib","neckline_retest","double_pattern",
        ]
        vetoes=[veto_audit(rows,f,recent_cut) for f in veto_features]
        vetoes=sorted(vetoes,key=lambda x:((x["years_improved"]),x["delta_avg_r"] if x["delta_avg_r"] is not None else -999),reverse=True)

        report["entry_modes"][mode]={
            "base":safe_metric(rows),
            "base_by_year":by_year(rows),
            "base_stability":stability(rows),
            "top20_stability_ranked":ev_sorted[:20],
            "robust_shortlist":robust[:20],
            "veto_audit":vetoes,
        }

    OUTDIR.mkdir(parents=True,exist_ok=True)
    (OUTDIR/"summary.json").write_text(json.dumps(report,indent=2,sort_keys=True),encoding="utf-8")
    compact={
        "errors":errors,
        "tested_filter_combinations_per_entry_mode":len(uniq),
        "entry_modes":{
            m:{
                "base":report["entry_modes"][m]["base"],
                "top5":[{
                    "filters":x["filters"],"metrics":x["metrics"],"recent_365d":x["recent_365d"],"stability":x["stability"]
                } for x in report["entry_modes"][m]["top20_stability_ranked"][:5]],
                "robust_shortlist_n":len(report["entry_modes"][m]["robust_shortlist"]),
                "top_vetoes":report["entry_modes"][m]["veto_audit"][:5],
            } for m in ENTRY_MODES
        }
    }
    print(json.dumps(compact,indent=2,sort_keys=True),flush=True)
    return 0 if not errors else 2


if __name__=="__main__":
    raise SystemExit(main())
