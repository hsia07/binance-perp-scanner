#!/usr/bin/env python3
"""Fast targeted schema/timestamp audit for Binance Vision derivative families.

Uses fixed pre-holdout dates and small symbol fallbacks. Data engineering only;
no strategy outcomes or future-return labels are read.
"""
from __future__ import annotations
import csv, io, json, re, time, urllib.error, urllib.request, zipfile
from pathlib import Path

OUT=Path('backtest_results/universal_factor_zoo_v14_derivative_timestamp_audit_targeted')
BASE='https://data.binance.vision/data/futures/um'
UA={'User-Agent':'v14-derivative-timestamp-audit-targeted/2.0'}
SYMS=['LTCUSDT','ATOMUSDT','LINKUSDT','ETHUSDT','BTCUSDT']
MONTH='2024-01'; DAY='2024-01-15'; INTERVAL='1h'

CASES={
 'fundingRate':('monthly',lambda s:f'fundingRate/{s}/{s}-fundingRate-{MONTH}.zip'),
 'indexPriceKlines':('monthly',lambda s:f'indexPriceKlines/{s}/{INTERVAL}/{s}-{INTERVAL}-{MONTH}.zip'),
 'markPriceKlines':('monthly',lambda s:f'markPriceKlines/{s}/{INTERVAL}/{s}-{INTERVAL}-{MONTH}.zip'),
 'premiumIndexKlines':('monthly',lambda s:f'premiumIndexKlines/{s}/{INTERVAL}/{s}-{INTERVAL}-{MONTH}.zip'),
 'metrics':('daily',lambda s:f'metrics/{s}/{s}-metrics-{DAY}.zip'),
 'aggTrades':('daily',lambda s:f'aggTrades/{s}/{s}-aggTrades-{DAY}.zip'),
 'trades':('daily',lambda s:f'trades/{s}/{s}-trades-{DAY}.zip'),
 'bookDepth':('daily',lambda s:f'bookDepth/{s}/{s}-bookDepth-{DAY}.zip'),
 'bookTicker':('daily',lambda s:f'bookTicker/{s}/{s}-bookTicker-{DAY}.zip'),
}

def fetch(url,retries=4):
    err=None
    for i in range(retries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url,headers=UA),timeout=45) as r:return r.read()
        except urllib.error.HTTPError as e:
            if e.code==404:return None
            err=e
        except Exception as e:err=e
        if i<retries-1:time.sleep(min(5,.5*2**i))
    raise RuntimeError(f'{url}: {err!r}')

def read_case(fam):
    scope,maker=CASES[fam]
    for s in SYMS:
        rel=maker(s);url=f'{BASE}/{scope}/{rel}'
        raw=fetch(url)
        if raw is None:continue
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            name=z.namelist()[0]; text=z.read(name).decode('utf-8-sig',errors='replace')
        rows=[r for r in csv.reader(io.StringIO(text)) if r]
        if not rows:continue
        first=rows[0]
        has_header=any(not re.fullmatch(r'[-+]?\d+(?:\.\d+)?',x.strip()) for x in first)
        header=[x.strip() for x in first] if has_header else [f'col_{i}' for i in range(len(first))]
        data=rows[1:6] if has_header else rows[:5]
        return {'symbol':s,'url':url,'zip_bytes':len(raw),'member':name,'header':header,'rows':data}
    return None

def infer(header,rows):
    out=[]
    for j,h in enumerate(header):
        n=re.sub(r'[^a-z0-9]+','_',h.lower()).strip('_')
        vals=[r[j] for r in rows if j<len(r)]
        nums=[]
        for v in vals:
            try:nums.append(float(v))
            except:pass
        unit=None
        if nums:
            m=sorted(nums)[len(nums)//2]
            if 1e12<=m<1e15:unit='ms'
            elif 1e9<=m<1e11:unit='s'
            elif 1e15<=m<1e18:unit='us'
        semantic_time=any(k in n for k in ('time','timestamp','date'))
        # Large numeric identifiers (e.g. update_id) can look like epoch-ms.
        # Magnitude-only inference is allowed only for anonymous no-header columns.
        anonymous_epoch=n.startswith('col_') and unit is not None
        if semantic_time or anonymous_epoch:
            out.append({'index':j,'name':h,'normalized':n,'epoch_unit':unit,'sample':vals[:2]})
    return out

def admission(fam,tcols):
    names={x['normalized'] for x in tcols}
    if fam in ('indexPriceKlines','markPriceKlines','premiumIndexKlines'):
        if 'close_time' in names:return 'YES','only rows with close_time < anchor_t'
        return 'HOLD','close_time missing'
    if fam=='fundingRate':
        return ('YES','only realized funding rows with calc_time < anchor_t') if 'calc_time' in names else ('HOLD','calc_time missing')
    if fam=='metrics':
        return ('YES','only snapshots with create_time < anchor_t; never backfill') if 'create_time' in names else ('HOLD','create_time missing')
    if fam=='aggTrades':
        return ('YES_BUT_EXPENSIVE','aggregate only records with transact_time < anchor_t') if 'transact_time' in names else ('HOLD','transact_time missing')
    if fam=='trades':
        return ('YES_BUT_EXPENSIVE','aggregate only records with time < anchor_t') if 'time' in names else ('HOLD','time missing')
    if fam=='bookDepth':
        return ('YES_BUT_EXPENSIVE','aggregate only snapshots with timestamp < anchor_t') if 'timestamp' in names else ('HOLD','timestamp missing')
    if fam=='bookTicker':
        return ('YES_BUT_EXPENSIVE','use event_time as the conservative as-known time; require event_time < anchor_t') if 'event_time' in names else ('HOLD','event_time missing')
    return 'HOLD','timestamp semantics unresolved'

def main():
    results=[]
    for fam in CASES:
        rec={'family':fam}
        try:
            sample=read_case(fam)
            if not sample:
                rec.update(status='NO_SAMPLE',admit='HOLD',rule='no pre-holdout sample found');results.append(rec);continue
            tcols=infer(sample['header'],sample['rows']);adm,rule=admission(fam,tcols)
            rec.update(status='OK',symbol=sample['symbol'],url=sample['url'],zip_bytes=sample['zip_bytes'],member=sample['member'],header=sample['header'],time_columns=tcols,sample_rows=sample['rows'][:2],admit=adm,rule=rule)
        except Exception as e:
            rec.update(status='ERROR',error=repr(e),admit='HOLD',rule='audit failed')
        results.append(rec)
        print(json.dumps({k:rec.get(k) for k in ('family','status','symbol','admit','rule')},sort_keys=True),flush=True)
    summary={'version':'universal_factor_zoo_v14_derivative_timestamp_audit_targeted_v2','research_only':True,'strategy_outcomes_read':False,'future_return_labels_read':False,'final_holdout_read':False,'sample_month':MONTH,'sample_day':DAY,'families':results,'admitted':[x['family'] for x in results if str(x.get('admit','')).startswith('YES')],'held':[x['family'] for x in results if not str(x.get('admit','')).startswith('YES')]}
    OUT.mkdir(parents=True,exist_ok=True)
    (OUT/'summary.json').write_text(json.dumps(summary,indent=2,sort_keys=True),encoding='utf-8')
    print(json.dumps({'admitted':summary['admitted'],'held':summary['held'],'final_holdout_read':False},indent=2),flush=True)
if __name__=='__main__':main()
