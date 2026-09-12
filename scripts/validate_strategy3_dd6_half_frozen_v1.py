#!/usr/bin/env python3
"""Frozen one-shot validation for Strategy 3 DD6_HALF risk overlay.

Research only. No order placement.

Candidate frozen BEFORE this run:
- Strategy 3 base signal unchanged: SHORT + HOLD2 + STRICT_TREND
- next 1h open entry
- structural stop above rejection/swing high + 0.10 ATR
- fixed 2R target, 24h max hold
- portfolio risk overlay DD6_HALF: if portfolio drawdown BEFORE a trade is >=6R,
  size that trade at 0.5x risk; otherwise 1.0x.

This uses a third, fixed symbol basket disjoint from both the original 20-symbol
Strategy 3 discovery basket and the first 20-symbol frozen validation basket.
Historical dates are not fully time-untouched, so this is symbol-disjoint one-shot
replication, not proof of live edge.
"""
from __future__ import annotations
import json, statistics
from datetime import datetime, timezone
from pathlib import Path

from scripts.research_strategy4_sr_rejection_continuation_v1 import load_1h, detect_signals, passes_filter, simulate

OUTDIR = Path('backtest_results/strategy3_dd6_half_frozen_v1')
SIDE='SHORT'; CONFIRMATION='HOLD2'; FILTER='STRICT_TREND'; RR=2.0; HOLD_H=24
CUTOFF_MS=int(datetime(2024,7,1,tzinfo=timezone.utc).timestamp()*1000)
SYMBOLS=(
 'IOTAUSDT','NEOUSDT','QTUMUSDT','IOSTUSDT','KNCUSDT','ZILUSDT','BATUSDT','RSRUSDT','COTIUSDT','STORJUSDT',
 'LRCUSDT','CELOUSDT','EGLDUSDT','FLOWUSDT','ROSEUSDT','GALAUSDT','DYDXUSDT','ENSUSDT','ICPUSDT','GRTUSDT',
)

def metrics(vals):
    vals=list(vals)
    if not vals:return {'trades':0,'avg_r':None,'pf':None,'sum_r':0.0,'max_dd_r':0.0,'win_rate':None}
    gp=sum(x for x in vals if x>0); gl=-sum(x for x in vals if x<0); eq=peak=dd=0.0
    for x in vals:
        eq+=x; peak=max(peak,eq); dd=max(dd,peak-eq)
    return {'trades':len(vals),'avg_r':statistics.mean(vals),'pf':gp/gl if gl>0 else None,'sum_r':sum(vals),'max_dd_r':dd,'win_rate':sum(x>0 for x in vals)/len(vals)}

def overlay(rows):
    xs=sorted(rows,key=lambda r:(r['signal_t'],r['symbol']))
    eq=peak=0.0; out=[]
    for r in xs:
        dd_before=peak-eq; w=0.5 if dd_before>=6.0 else 1.0
        wr=float(r['net_r'])*w; eq+=wr; peak=max(peak,eq)
        out.append({**r,'risk_weight':w,'weighted_r':wr,'dd_before_r':dd_before})
    return out

def main():
    OUTDIR.mkdir(parents=True,exist_ok=True); rows=[]; errors=[]; coverage={}
    for n,sym in enumerate(SYMBOLS,1):
        try:
            bars=load_1h(sym); sigs=detect_signals(sym,bars)
            kept=[s for s in sigs if s.side==SIDE and s.confirmation==CONFIRMATION and passes_filter(s,FILTER)]
            for s in kept:
                o=simulate(s,bars,RR,HOLD_H)
                rows.append({'symbol':sym,'signal_t':s.signal_t,'net_r':o['net_r']})
            coverage[sym]={'bars':len(bars),'signals':len(kept)}
            print(f'[{n}/{len(SYMBOLS)}] {sym}: {len(kept)}',flush=True)
        except Exception as e:
            errors.append({'symbol':sym,'error':repr(e)}); print(f'ERROR {sym}: {e!r}',flush=True)
    rows=sorted(rows,key=lambda r:(r['signal_t'],r['symbol']))
    weighted=overlay(rows)
    def seg(rs,key): return metrics([float(r[key]) for r in rs])
    pre=[r for r in rows if r['signal_t']<CUTOFF_MS]; post=[r for r in rows if r['signal_t']>=CUTOFF_MS]
    wpre=[r for r in weighted if r['signal_t']<CUTOFF_MS]; wpost=[r for r in weighted if r['signal_t']>=CUTOFF_MS]
    control=seg(rows,'net_r'); dd6=seg(weighted,'weighted_r')
    cpre=seg(pre,'net_r'); cpost=seg(post,'net_r'); dpre=seg(wpre,'weighted_r'); dpost=seg(wpost,'weighted_r')
    retention=(dd6['avg_r']/control['avg_r']) if control['avg_r'] and control['avg_r']>0 else None
    dd_ratio=(dd6['max_dd_r']/control['max_dd_r']) if control['max_dd_r'] else None
    passed=(
      not errors and control['trades']>=100 and cpre['trades']>=30 and cpost['trades']>=30
      and (control['avg_r'] or -999)>0 and (control['pf'] or 0)>1.05
      and (dd6['avg_r'] or -999)>0 and (dd6['pf'] or 0)>1.05
      and (dpre['avg_r'] or -999)>0 and (dpost['avg_r'] or -999)>0
      and retention is not None and retention>=0.70
      and dd_ratio is not None and dd_ratio<=0.70
    )
    report={
      'generated_at_utc':datetime.now(timezone.utc).isoformat(),'strategy':'Strategy 3 DD6_HALF Frozen v1',
      'research_only':True,'order_placement':False,'frozen':True,'validation_type':'third_symbol_disjoint_one_shot_replication',
      'candidate':{'base':'SHORT HOLD2 STRICT_TREND, next 1h open, structural stop +0.10 ATR, 2R, 24h','overlay':'DD6_HALF: risk=0.5x when pre-trade portfolio DD >=6R'},
      'symbols':list(SYMBOLS),'coverage':coverage,'errors':errors,
      'metrics':{'control_full':control,'dd6_full':dd6,'control_pre_2024_07':cpre,'control_post_2024_07':cpost,'dd6_pre_2024_07':dpre,'dd6_post_2024_07':dpost},
      'derived':{'avg_r_retention':retention,'max_dd_ratio':dd_ratio,'max_dd_reduction':(1-dd_ratio) if dd_ratio is not None else None},
      'pass_rule':{'full_trades_min':100,'each_half_trades_min':30,'control_avg_r_gt':0,'control_pf_gt':1.05,'dd6_avg_r_gt':0,'dd6_pf_gt':1.05,'dd6_each_half_avg_r_gt':0,'avg_r_retention_min':0.70,'max_dd_ratio_max':0.70},
      'passed':passed,
      'notes':['No parameter changes are permitted after viewing this run.','This is independent of the two symbol baskets used for Strategy 3 discovery and first frozen replication, but historical dates are not fully untouched.','No exchange order placement is performed.']
    }
    (OUTDIR/'summary.json').write_text(json.dumps(report,indent=2,sort_keys=True),encoding='utf-8')
    print(json.dumps({'errors':errors,'passed':passed,'metrics':report['metrics'],'derived':report['derived']},indent=2),flush=True)
    return 0 if not errors else 2
if __name__=='__main__': raise SystemExit(main())
