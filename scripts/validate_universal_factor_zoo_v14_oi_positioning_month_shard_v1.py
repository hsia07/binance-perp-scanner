#!/usr/bin/env python3
from __future__ import annotations
import argparse,csv,gzip,json,math
from datetime import datetime,timezone
from pathlib import Path

FORBIDDEN=('future','outcome','pnl','profit','net_r','forward_return','target_return','label')
PCTS=('oi_change_24h_percentile',)

def find(root,name):
    xs=list(Path(root).rglob(name))
    if len(xs)!=1:raise RuntimeError(f'{name}: {xs}')
    return xs[0]
def blank(v):return v is None or v==''
def month(t):return datetime.fromtimestamp(int(t)/1000,tz=timezone.utc).strftime('%Y-%m')
def main():
    ap=argparse.ArgumentParser();ap.add_argument('--month',required=True);ap.add_argument('--parent',default='parent_neutral');ap.add_argument('--shard-root',default='backtest_results/universal_factor_zoo_v14_oi_positioning_shards');args=ap.parse_args();ym=args.month
    parent=find(args.parent,'neutral_factor_panel.csv.gz');root=Path(args.shard_root,ym);side=find(root,'oi_positioning_sidecar.csv.gz');summary=json.loads(find(root,'summary.json').read_text())
    pkeys=[]
    with gzip.open(parent,'rt',encoding='utf-8',newline='') as fh:
        for r in csv.DictReader(fh):
            m=month(r['anchor_t'])
            if m==ym:pkeys.append((r['anchor_t'],r['symbol']))
            elif pkeys and m>ym:break
    errors=[];rows=0;avail=0
    with gzip.open(side,'rt',encoding='utf-8',newline='') as fh:
        rd=csv.DictReader(fh)
        for c in rd.fieldnames or []:
            if any(x in c.lower() for x in FORBIDDEN):errors.append(f'forbidden column {c}')
        for i,r in enumerate(rd):
            rows+=1
            if i>=len(pkeys) or (r['anchor_t'],r['symbol'])!=pkeys[i]:errors.append(f'key mismatch row {rows}');break
            a=int(r['anchor_t'])
            lt=r.get('latest_metric_t')
            if not blank(lt) and int(float(lt))>=a:errors.append(f'noncausal current timestamp row {rows}')
            for h,k in ((6,'metric_6h_baseline_t'),(24,'metric_24h_baseline_t'),(72,'metric_72h_baseline_t')):
                if not blank(r.get(k)):
                    t=int(float(r[k]));target=a-h*3600*1000
                    if t>target or target-t>10*60*1000:errors.append(f'bad baseline {k} row {rows}')
            for k in PCTS:
                if not blank(r.get(k)):
                    x=float(r[k])
                    if not math.isfinite(x) or not 0<=x<=1:errors.append(f'bad percentile row {rows}')
            av=r.get('open_interest_positioning_available')
            if av not in ('0','1'):errors.append(f'bad availability row {rows}: {av}')
            if av=='1':
                avail+=1
                req=('open_interest_change_6h','open_interest_change_24h','open_interest_change_72h','open_interest_value_change_24h','top_trader_account_long_short_ratio_last','top_trader_position_long_short_ratio_last','global_account_long_short_ratio_last','taker_buy_sell_volume_ratio_last')
                if any(blank(r.get(k)) for k in req):errors.append(f'available row missing factor row {rows}')
            if len(errors)>20:break
    if rows!=len(pkeys):errors.append(f'row count mismatch {rows}!={len(pkeys)}')
    frac=avail/rows if rows else 0
    if frac<0.70:errors.append(f'monthly availability below prereg gate: {frac}')
    if summary.get('final_holdout_read') is not False:errors.append('final_holdout_read not false')
    out={'version':'universal_factor_zoo_v14_oi_positioning_month_shard_integrity_v1','month':ym,'status':'PASS' if not errors else 'FAIL','rows':rows,'available_rows':avail,'available_fraction':frac,'errors':errors,'final_holdout_read':False}
    (root/'integrity.json').write_text(json.dumps(out,indent=2,sort_keys=True));print(json.dumps(out,indent=2),flush=True)
    if errors:raise SystemExit(2)
if __name__=='__main__':main()
