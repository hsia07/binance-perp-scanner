#!/usr/bin/env python3
from __future__ import annotations
import argparse,csv,gzip,json,math
from pathlib import Path

FORBIDDEN=('future','outcome','pnl','profit','net_r','target_return','forward_return','label')
TIME_FIELDS=('latest_funding_t','latest_premium_close_t','latest_mark_close_t','latest_index_close_t')
PCT_FIELDS=('funding_percentile','premium_percentile')
REQUIRED_AVAILABLE=('latest_realized_funding','realized_funding_sum_24h','realized_funding_sum_72h','premium_last_completed','premium_mean_6h','premium_mean_24h','premium_z_7d','mark_minus_index_pct_last_completed')

def find(root,name):
    xs=list(Path(root).rglob(name))
    if len(xs)!=1:raise RuntimeError(f'{name}: {xs}')
    return xs[0]
def blank(v):return v is None or v==''
def main():
    ap=argparse.ArgumentParser();ap.add_argument('--parent',default='parent_neutral');ap.add_argument('--sidecar',default='backtest_results/universal_factor_zoo_v14_funding_basis_sidecar_v1');args=ap.parse_args()
    pp=find(args.parent,'neutral_factor_panel.csv.gz');sp=find(args.sidecar,'funding_basis_sidecar.csv.gz');summary=json.loads(find(args.sidecar,'summary.json').read_text())
    errors=[];warnings=[];rows=0;avail=0
    with gzip.open(pp,'rt',encoding='utf-8',newline='') as pf,gzip.open(sp,'rt',encoding='utf-8',newline='') as sf:
        pr=csv.DictReader(pf);sr=csv.DictReader(sf)
        for c in sr.fieldnames or []:
            if any(x in c.lower() for x in FORBIDDEN):errors.append(f'forbidden column {c}')
        while True:
            try:a=next(pr)
            except StopIteration:a=None
            try:b=next(sr)
            except StopIteration:b=None
            if a is None or b is None:
                if a is not None or b is not None:errors.append('parent/sidecar row-count mismatch')
                break
            rows+=1
            if a['anchor_t']!=b['anchor_t'] or a['symbol']!=b['symbol']:
                errors.append(f'key mismatch row {rows}: {(a["anchor_t"],a["symbol"])} != {(b["anchor_t"],b["symbol"])}');break
            anchor=int(b['anchor_t'])
            for k in TIME_FIELDS:
                if not blank(b.get(k)) and int(float(b[k]))>=anchor:errors.append(f'noncausal {k} row {rows}')
            for k in PCT_FIELDS:
                if not blank(b.get(k)):
                    x=float(b[k])
                    if not math.isfinite(x) or x<0 or x>1:errors.append(f'bad percentile {k} row {rows}: {x}')
            av=b.get('funding_basis_available')
            if str(av) not in ('0','1'):errors.append(f'bad availability row {rows}: {av}')
            if str(av)=='1':
                avail+=1
                for k in REQUIRED_AVAILABLE:
                    if blank(b.get(k)):
                        errors.append(f'available row missing {k} at row {rows}');break
                    x=float(b[k])
                    if not math.isfinite(x):errors.append(f'available row nonfinite {k} at row {rows}')
            if len(errors)>20:break
    if rows!=806043:errors.append(f'expected 806043 rows, got {rows}')
    if summary.get('sidecar_rows')!=806043:errors.append(f'summary sidecar_rows mismatch: {summary.get("sidecar_rows")}')
    calc_frac=avail/rows if rows else 0
    if abs(float(summary.get('funding_basis_available_fraction',-1))-calc_frac)>1e-12:errors.append('summary availability fraction mismatch')
    for m in summary.get('monthly',[]):
        if float(m.get('available_fraction',0))<0.80:errors.append(f'monthly availability below prereg gate: {m}')
    if calc_frac<0.90:errors.append(f'overall availability below prereg gate: {calc_frac}')
    if summary.get('final_holdout_read') is not False:errors.append('summary final_holdout_read not false')
    if summary.get('future_return_labels_read') is not False:errors.append('summary future_return_labels_read not false')
    if summary.get('strategy_outcomes_read') is not False:errors.append('summary strategy_outcomes_read not false')
    out={'version':'universal_factor_zoo_v14_funding_basis_sidecar_integrity_v2','status':'PASS' if not errors else 'FAIL','rows':rows,'available_rows':avail,'available_fraction':calc_frac,'errors':errors,'warnings':warnings,'final_holdout_read':False}
    Path(args.sidecar,'integrity.json').write_text(json.dumps(out,indent=2,sort_keys=True))
    print(json.dumps(out,indent=2),flush=True)
    if errors:raise SystemExit(2)
if __name__=='__main__':main()
