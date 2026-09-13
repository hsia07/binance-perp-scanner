#!/usr/bin/env python3
from __future__ import annotations
import argparse,csv,gzip,json,math
from datetime import datetime,timezone
from pathlib import Path

HORIZONS=(6,12,24,48,72);MULTS=(0.50,0.75,1.00,1.25,1.50,2.00,2.50,3.00,4.00);HOUR=3600*1000
DATA_END=int(datetime(2025,9,1,tzinfo=timezone.utc).timestamp()*1000)
def mn(x):return f'{int(round(x*100)):03d}'
def find(root,name):
    xs=list(Path(root).rglob(name))
    if len(xs)!=1:raise RuntimeError(f'{name}: {xs}')
    return xs[0]
def month_of(t):return datetime.fromtimestamp(int(t)/1000,tz=timezone.utc).strftime('%Y-%m')
def finite(v):
    try:return math.isfinite(float(v))
    except:return False
def blank(v):return v is None or v==''
def main():
    ap=argparse.ArgumentParser();ap.add_argument('--month',required=True);ap.add_argument('--parent',default='parent_neutral');ap.add_argument('--root',default='backtest_results/universal_factor_zoo_v14_outcome_path_shards');args=ap.parse_args();ym=args.month
    pp=find(args.parent,'neutral_factor_panel.csv.gz');root=Path(args.root,ym);sp=find(root,'outcome_path_sidecar.csv.gz');summary=json.loads(find(root,'summary.json').read_text())
    pkeys=[]
    with gzip.open(pp,'rt',encoding='utf-8',newline='') as fh:
        for r in csv.DictReader(fh):
            m=month_of(r['anchor_t'])
            if m==ym:pkeys.append((r['anchor_t'],r['symbol']))
            elif pkeys and m>ym:break
    errors=[];rows=0;hcounts={h:0 for h in HORIZONS}
    with gzip.open(sp,'rt',encoding='utf-8',newline='') as fh:
        rd=csv.DictReader(fh)
        for i,r in enumerate(rd):
            rows+=1
            if i>=len(pkeys) or (r['anchor_t'],r['symbol'])!=pkeys[i]:errors.append(f'key mismatch row {rows}');break
            a=int(r['anchor_t']);entry=r.get('entry_price');unit=r.get('atr_unit');maxbars=int(float(r.get('max_path_bars_available') or 0))
            if not blank(entry) and (not finite(entry) or float(entry)<=0):errors.append(f'bad entry row {rows}')
            if not blank(unit) and (not finite(unit) or float(unit)<=0):errors.append(f'bad atr unit row {rows}')
            prev_up=None;prev_down=None
            for m in MULTS:
                u=r.get(f'up_hit_idx_atr_{mn(m)}');d=r.get(f'down_hit_idx_atr_{mn(m)}')
                if not blank(u):
                    ui=int(float(u))
                    if ui<0 or ui>=maxbars:errors.append(f'up hit out of range row {rows}')
                    if prev_up is not None and ui<prev_up:errors.append(f'up hit nonmonotone row {rows}')
                    prev_up=ui
                if not blank(d):
                    di=int(float(d))
                    if di<0 or di>=maxbars:errors.append(f'down hit out of range row {rows}')
                    if prev_down is not None and di<prev_down:errors.append(f'down hit nonmonotone row {rows}')
                    prev_down=di
            for h in HORIZONS:
                av=str(r.get(f'h{h}_available','0'))
                if av not in ('0','1'):errors.append(f'bad h{h} availability row {rows}')
                if a+h*HOUR>DATA_END and av!='0':errors.append(f'h{h} crosses development boundary row {rows}')
                if av=='1':
                    hcounts[h]+=1
                    vals=[r.get(f'h{h}_close_ret'),r.get(f'h{h}_mfe'),r.get(f'h{h}_mae')]
                    if not all(finite(x) for x in vals):errors.append(f'h{h} missing path stats row {rows}');continue
                    cr,mfe,mae=map(float,vals)
                    if mfe+1e-12<cr:errors.append(f'h{h} MFE<close row {rows}')
                    if mae-1e-12>cr:errors.append(f'h{h} MAE>close row {rows}')
                    if mfe<-1e-12:errors.append(f'h{h} negative MFE row {rows}')
                    if mae>1e-12:errors.append(f'h{h} positive MAE row {rows}')
                    fs=r.get(f'h{h}_future_funding_sum')
                    if str(r.get('funding_source_available','0'))=='1' and not finite(fs):errors.append(f'h{h} missing funding sum row {rows}')
            if len(errors)>30:break
    if rows!=len(pkeys):errors.append(f'row count mismatch {rows}!={len(pkeys)}')
    if summary.get('post_development_boundary_read') is not False:errors.append('post boundary read flag not false')
    if summary.get('final_holdout_read') is not False:errors.append('final holdout read flag not false')
    if summary.get('strategy_ranked') is not False:errors.append('strategy_ranked not false')
    out={'version':'universal_factor_zoo_v14_outcome_path_month_shard_integrity_v1','month':ym,'status':'PASS' if not errors else 'FAIL','rows':rows,'horizon_available_rows':hcounts,'errors':errors,'final_holdout_read':False,'post_development_boundary_read':False}
    (root/'integrity.json').write_text(json.dumps(out,indent=2,sort_keys=True));print(json.dumps(out,indent=2),flush=True)
    if errors:raise SystemExit(2)
if __name__=='__main__':main()
