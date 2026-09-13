#!/usr/bin/env python3
from __future__ import annotations
import csv,gzip,json
from datetime import datetime,timezone
from pathlib import Path

PARENT=Path('parent_neutral');SHARDS=Path('downloaded_oi_shards');OUT=Path('backtest_results/universal_factor_zoo_v14_oi_positioning_sidecar_v1')
MONTHS=[]
y,m=2023,9
while (y,m)<=(2025,8):
    MONTHS.append(f'{y:04d}-{m:02d}');m+=1
    if m==13:y+=1;m=1

def find(root,name):
    xs=list(Path(root).rglob(name))
    if len(xs)!=1:raise RuntimeError(f'{root} {name}: {xs}')
    return xs[0]
def month(t):return datetime.fromtimestamp(int(t)/1000,tz=timezone.utc).strftime('%Y-%m')
def main():
    pp=find(PARENT,'neutral_factor_panel.csv.gz');OUT.mkdir(parents=True,exist_ok=True)
    month_files={}
    month_summaries={}
    for ym in MONTHS:
        roots=[p for p in SHARDS.rglob('*') if p.is_dir() and ym in p.name]
        cands=[]
        for r in roots:cands+=list(r.rglob('oi_positioning_sidecar.csv.gz'))
        if not cands:cands=list(SHARDS.rglob(f'**/{ym}/oi_positioning_sidecar.csv.gz'))
        if len(cands)!=1:raise RuntimeError(f'{ym} sidecar candidates {cands}')
        month_files[ym]=cands[0]
        sj=cands[0].parent/'summary.json';ij=cands[0].parent/'integrity.json'
        if not sj.exists() or not ij.exists():raise RuntimeError(f'missing summary/integrity {ym}')
        s=json.loads(sj.read_text());integ=json.loads(ij.read_text())
        if integ.get('status')!='PASS':raise RuntimeError(f'integrity not PASS {ym}')
        month_summaries[ym]=s
    outp=OUT/'oi_positioning_sidecar.csv.gz';rows=0;avail=0;errors=[];writer=None;ofh=gzip.open(outp,'wt',encoding='utf-8',newline='')
    try:
        with gzip.open(pp,'rt',encoding='utf-8',newline='') as pf:
            pr=csv.DictReader(pf);current_month=None;sr=None;sfh=None
            for p in pr:
                ym=month(p['anchor_t'])
                if ym!=current_month:
                    if sfh:sfh.close()
                    sfh=gzip.open(month_files[ym],'rt',encoding='utf-8',newline='');sr=csv.DictReader(sfh);current_month=ym
                    if writer is None:writer=csv.DictWriter(ofh,fieldnames=sr.fieldnames);writer.writeheader()
                try:r=next(sr)
                except StopIteration:errors.append(f'shard exhausted {ym} at parent row {rows+1}');break
                if (r['anchor_t'],r['symbol'])!=(p['anchor_t'],p['symbol']):errors.append(f'key mismatch {ym} row {rows+1}');break
                writer.writerow(r);rows+=1;avail+=int(r.get('open_interest_positioning_available') or 0)
            if sfh:sfh.close()
    finally:ofh.close()
    if rows!=806043:errors.append(f'expected 806043 rows got {rows}')
    overall=avail/rows if rows else 0
    if overall<0.80:errors.append(f'overall availability below prereg gate {overall}')
    summary={'version':'universal_factor_zoo_v14_oi_positioning_sidecar_v1','rows':rows,'available_rows':avail,'available_fraction':overall,'months':month_summaries,'status':'PASS' if not errors else 'FAIL','errors':errors,'strategy_outcomes_read':False,'future_return_labels_read':False,'final_holdout_read':False}
    (OUT/'summary.json').write_text(json.dumps(summary,indent=2,sort_keys=True));print(json.dumps(summary,indent=2),flush=True)
    if errors:raise SystemExit(2)
if __name__=='__main__':main()
