#!/usr/bin/env python3
"""Strict integrity validator for Universal Factor Zoo v14 neutral panel v1.

Data integrity only. No strategy ranking, future-return labels, or performance metrics.
"""
from __future__ import annotations
import argparse,csv,gzip,json,math
from collections import Counter,defaultdict
from datetime import datetime,timezone
from pathlib import Path

END_MS=int(datetime(2025,9,1,tzinfo=timezone.utc).timestamp()*1000)
SIX_H_MS=6*3600*1000
FORBIDDEN_TOKENS=('future','label','outcome','pnl','profit','net_r','target_return','forward_return')
PERCENTILE_COLS=('liquidity_percentile','ret_6h_percentile','ret_24h_percentile','ret_7d_percentile','rv_24h_percentile','volume_impulse_percentile')
CORE_NONMISSING=(
 'median_daily_quotevol_7d','ret_1h','ret_6h','ret_24h','ret_72h','ret_7d',
 'realized_vol_24h','realized_vol_7d','range_24h','range_7d',
 'distance_to_24h_high','distance_to_24h_low','distance_to_7d_high','distance_to_7d_low',
 'atr14_1h_pct','quotevol_6h','quotevol_24h','quotevol_7d','quotevol_6h_vs_7d_mean6h',
 'btc_ret_6h','btc_ret_24h','btc_ret_7d','btc_realized_vol_24h','btc_range_7d'
)

def asfloat(x):
    if x is None or x=='':return None
    try:return float(x)
    except:return None

def asint(x):
    try:return int(float(x))
    except:return None

def main():
    ap=argparse.ArgumentParser();ap.add_argument('--dir',default='backtest_results/universal_factor_zoo_v14_neutral_panel_v1');args=ap.parse_args()
    d=Path(args.dir);panel=d/'neutral_factor_panel.csv.gz';summary=json.loads((d/'summary.json').read_text())
    errors=[];warnings=[];rows=0;dup=0;seen=set();by_anchor=Counter();declared=defaultdict(set);eligible=defaultdict(set);symbols=set();core_missing=Counter();pct_bad=Counter();liq_bad=trail_bad=time_bad=anchor_bad=0
    with gzip.open(panel,'rt',newline='',encoding='utf-8') as fh:
        rd=csv.DictReader(fh);fields=rd.fieldnames or []
        forbidden=[c for c in fields if any(tok in c.lower() for tok in FORBIDDEN_TOKENS)]
        if forbidden:errors.append({'forbidden_columns':forbidden})
        for r in rd:
            rows+=1;a=asint(r.get('anchor_t'));s=r.get('symbol','');symbols.add(s)
            key=(a,s)
            if key in seen:dup+=1
            else:seen.add(key)
            if a is None or a>=END_MS:time_bad+=1
            if a is None or a%SIX_H_MS!=0:anchor_bad+=1
            by_anchor[a]+=1
            sn=asint(r.get('selected_universe_n'));en=asint(r.get('eligible_universe_n'))
            declared[a].add(sn);eligible[a].add(en)
            liq=asfloat(r.get('median_daily_quotevol_7d'))
            if liq is None or liq<1_000_000:liq_bad+=1
            tb=asint(r.get('trailing_7d_bar_count'))
            if tb is None or tb<160:trail_bad+=1
            for c in PERCENTILE_COLS:
                v=asfloat(r.get(c))
                if v is not None and not (0<=v<=1):pct_bad[c]+=1
            for c in CORE_NONMISSING:
                v=asfloat(r.get(c))
                if v is None or not math.isfinite(v):core_missing[c]+=1
    if dup:errors.append({'duplicate_anchor_symbol_rows':dup})
    if time_bad:errors.append({'rows_at_or_after_panel_end_or_bad_time':time_bad})
    if anchor_bad:errors.append({'rows_not_on_6h_utc_anchor':anchor_bad})
    if liq_bad:errors.append({'rows_below_liquidity_floor':liq_bad})
    if trail_bad:errors.append({'rows_below_160_trailing_hour_bars':trail_bad})
    if pct_bad:errors.append({'percentile_out_of_range':dict(pct_bad)})
    if core_missing:errors.append({'core_feature_missing':dict(core_missing)})
    over={str(a):n for a,n in by_anchor.items() if n>300}
    if over:errors.append({'anchors_over_300_rows':over})
    mismatch={}
    for a,n in by_anchor.items():
        ds=declared[a];es=eligible[a]
        if len(ds)!=1 or next(iter(ds))!=n:mismatch[str(a)]={'actual':n,'declared_selected':sorted(x for x in ds if x is not None)}
        if len(es)!=1:warnings.append({'anchor':a,'eligible_universe_n_not_constant':sorted(x for x in es if x is not None)})
        elif next(iter(es)) is not None and next(iter(es))<n:errors.append({'anchor':a,'eligible_lt_selected':{'eligible':next(iter(es)),'selected':n}})
    if mismatch:errors.append({'selected_universe_count_mismatch':mismatch})
    if rows!=int(summary.get('panel_rows',-1)):errors.append({'summary_panel_rows_mismatch':{'csv':rows,'summary':summary.get('panel_rows')}})
    if len(symbols)!=int(summary.get('unique_symbols_in_panel',-1)):errors.append({'summary_unique_symbols_mismatch':{'csv':len(symbols),'summary':summary.get('unique_symbols_in_panel')}})
    if int(summary.get('historical_panel_symbols_absent_2025_08',0))<=0:errors.append({'survivorship_control_not_demonstrated':summary.get('historical_panel_symbols_absent_2025_08')})
    if summary.get('final_holdout_read') is not False:errors.append({'final_holdout_read_not_false':summary.get('final_holdout_read')})
    result={'version':'universal_factor_zoo_v14_neutral_panel_integrity_v1','status':'PASS' if not errors else 'FAIL','rows':rows,'anchors':len(by_anchor),'unique_symbols':len(symbols),'errors':errors,'warnings':warnings,'final_holdout_read':False}
    (d/'integrity_validation.json').write_text(json.dumps(result,indent=2,sort_keys=True),encoding='utf-8')
    print(json.dumps(result,indent=2,sort_keys=True))
    if errors:raise SystemExit(2)
if __name__=='__main__':main()
