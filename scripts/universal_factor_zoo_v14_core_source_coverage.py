#!/usr/bin/env python3
"""Audit point-in-time archive coverage for v14 core derivative sources.

No strategy outcomes or future-return labels are read. Coverage is measured only
against USD-M stable-quote contracts that actually have 1h kline archives in each
development month (2023-09 through 2025-08).
"""
from __future__ import annotations
import json,time,urllib.parse,urllib.request,xml.etree.ElementTree as ET,re
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor,as_completed
from pathlib import Path

OUT=Path('backtest_results/universal_factor_zoo_v14_core_source_coverage')
S3='https://s3-ap-northeast-1.amazonaws.com/data.binance.vision'
NS={'s3':'http://s3.amazonaws.com/doc/2006-03-01/'}
UA={'User-Agent':'universal-factor-zoo-v14-core-source-coverage/1.0'}
MONTH_LO='2023-09';MONTH_HI='2025-08'
BASE_ROOT='data/futures/um/monthly/klines/'
MONTHLY={
 'fundingRate':'data/futures/um/monthly/fundingRate/{s}/',
 'indexPriceKlines':'data/futures/um/monthly/indexPriceKlines/{s}/1h/',
 'markPriceKlines':'data/futures/um/monthly/markPriceKlines/{s}/1h/',
 'premiumIndexKlines':'data/futures/um/monthly/premiumIndexKlines/{s}/1h/'
}
METRICS='data/futures/um/daily/metrics/{s}/'

def get(url,retries=6):
    err=None
    for i in range(retries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url,headers=UA),timeout=45) as r:return r.read()
        except Exception as e:
            err=e
            if i<retries-1:time.sleep(min(8,.4*2**i))
    raise RuntimeError(f'GET failed {url}: {err!r}')

def pages(prefix,delimiter=''):
    token=None
    while True:
        q={'list-type':'2','max-keys':'1000','prefix':prefix,'delimiter':delimiter}
        if token:q['continuation-token']=token
        root=ET.fromstring(get(S3+'?'+urllib.parse.urlencode(q)))
        yield root
        if root.findtext('s3:IsTruncated','false',NS)!='true':break
        token=root.findtext('s3:NextContinuationToken',None,NS)
        if not token:break

def stable_perp(s):return '_' not in s and (s.endswith('USDT') or s.endswith('USDC') or s.endswith('BUSD'))

def symbols():
    out=[]
    for root in pages(BASE_ROOT,'/'):
        for e in root.findall('s3:CommonPrefixes/s3:Prefix',NS):
            p=e.text or '';s=p.rstrip('/').split('/')[-1]
            if stable_perp(s):out.append(s)
    return sorted(set(out))

def keys(prefix):
    out=[]
    for root in pages(prefix,''):
        for c in root.findall('s3:Contents',NS):
            k=c.findtext('s3:Key','',NS)
            if k.endswith('.zip'):out.append(k)
    return out

def months_from_keys(ks):
    out=set()
    for k in ks:
        for y,m in re.findall(r'(20\d\d)-(\d\d)',k):
            ym=f'{y}-{m}'
            if MONTH_LO<=ym<=MONTH_HI:out.add(ym)
    return out

def metric_days(ks):
    by=defaultdict(set)
    for k in ks:
        m=re.search(r'(20\d\d)-(\d\d)-(\d\d)',k)
        if not m:continue
        ym=f'{m.group(1)}-{m.group(2)}'
        if MONTH_LO<=ym<=MONTH_HI:by[ym].add(m.group(0))
    return {k:len(v) for k,v in by.items()}

def inspect_symbol(s):
    base=months_from_keys(keys(f'{BASE_ROOT}{s}/1h/'))
    src={}
    for fam,tpl in MONTHLY.items():src[fam]=months_from_keys(keys(tpl.format(s=s)))
    md=metric_days(keys(METRICS.format(s=s)))
    return s,base,src,md

def main():
    syms=symbols();results={};errors=[]
    with ThreadPoolExecutor(max_workers=32) as ex:
        futs={ex.submit(inspect_symbol,s):s for s in syms}
        for n,f in enumerate(as_completed(futs),1):
            s=futs[f]
            try:
                sym,base,src,md=f.result();results[sym]={'base':sorted(base),'src':{k:sorted(v) for k,v in src.items()},'metric_days':md}
            except Exception as e:errors.append({'symbol':s,'error':repr(e)})
            if n%50==0:print(f'inspected {n}/{len(syms)}',flush=True)
    if errors:raise RuntimeError(f'coverage errors: {errors[:10]}')

    denom=0;covered={k:0 for k in MONTHLY};metric_any=metric20=0
    by_month={}
    all_months=sorted({m for r in results.values() for m in r['base']})
    for ym in all_months:
        active=[s for s,r in results.items() if ym in r['base']];denom+=len(active)
        row={'month':ym,'active_symbol_months':len(active)}
        for fam in MONTHLY:
            c=sum(ym in results[s]['src'][fam] for s in active);covered[fam]+=c;row[fam+'_n']=c;row[fam+'_coverage']=c/len(active) if active else None
        ca=sum(results[s]['metric_days'].get(ym,0)>0 for s in active);c20=sum(results[s]['metric_days'].get(ym,0)>=20 for s in active)
        metric_any+=ca;metric20+=c20;row['metrics_any_n']=ca;row['metrics_any_coverage']=ca/len(active) if active else None;row['metrics_ge20d_n']=c20;row['metrics_ge20d_coverage']=c20/len(active) if active else None
        by_month[ym]=row
    summary={
      'version':'universal_factor_zoo_v14_core_source_coverage_v1','research_only':True,'strategy_outcomes_read':False,'future_return_labels_read':False,'final_holdout_read':False,
      'symbols_inspected':len(syms),'baseline_symbol_months':denom,'coverage':{fam:{'covered_symbol_months':covered[fam],'fraction':covered[fam]/denom if denom else None} for fam in MONTHLY},
      'metrics':{'any_day_fraction':metric_any/denom if denom else None,'ge20_days_fraction':metric20/denom if denom else None,'any_day_symbol_months':metric_any,'ge20_days_symbol_months':metric20},
      'monthly':by_month,
      'policy':'Coverage audit only. Missing archive coverage stays explicit and may not be imputed from future observations.'
    }
    OUT.mkdir(parents=True,exist_ok=True);(OUT/'summary.json').write_text(json.dumps(summary,indent=2,sort_keys=True),encoding='utf-8')
    print(json.dumps({'baseline_symbol_months':denom,'coverage':summary['coverage'],'metrics':summary['metrics'],'final_holdout_read':False},indent=2),flush=True)
if __name__=='__main__':main()
