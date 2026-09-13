#!/usr/bin/env python3
"""Estimate archive size for v14 core derivative factor sources.

Data-engineering only. Lists pre-holdout Binance Vision objects and sums compressed
sizes; no strategy outcomes, future-return labels, or Final Holdout files are read.
"""
from __future__ import annotations
import json,re,time,urllib.parse,urllib.request,xml.etree.ElementTree as ET
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor,as_completed
from pathlib import Path

OUT=Path('backtest_results/universal_factor_zoo_v14_core_factor_scale')
S3='https://s3-ap-northeast-1.amazonaws.com/data.binance.vision'
NS={'s3':'http://s3.amazonaws.com/doc/2006-03-01/'}
UA={'User-Agent':'universal-factor-zoo-v14-core-factor-scale/1.0'}
LO='2023-09';HI='2025-08'
ROOT='data/futures/um/monthly/klines/'
SOURCES={
 'fundingRate':('data/futures/um/monthly/fundingRate/{s}/',None),
 'indexPriceKlines':('data/futures/um/monthly/indexPriceKlines/{s}/1h/',None),
 'markPriceKlines':('data/futures/um/monthly/markPriceKlines/{s}/1h/',None),
 'premiumIndexKlines':('data/futures/um/monthly/premiumIndexKlines/{s}/1h/',None),
 'metrics':('data/futures/um/daily/metrics/{s}/',None)
}

def get(url,retries=5):
    err=None
    for i in range(retries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url,headers=UA),timeout=45) as r:return r.read()
        except Exception as e:
            err=e
            if i<retries-1:time.sleep(min(8,.4*(2**i)))
    raise RuntimeError(f'GET failed {url}: {err!r}')

def pages(prefix,delimiter=''):
    tok=None
    while True:
        q={'list-type':'2','max-keys':'1000','prefix':prefix,'delimiter':delimiter}
        if tok:q['continuation-token']=tok
        root=ET.fromstring(get(S3+'?'+urllib.parse.urlencode(q)))
        yield root
        if root.findtext('s3:IsTruncated','false',NS)!='true':break
        tok=root.findtext('s3:NextContinuationToken',None,NS)
        if not tok:break

def stable(s):return '_' not in s and (s.endswith('USDT') or s.endswith('USDC') or s.endswith('BUSD'))

def symbols():
    ss=set()
    for root in pages(ROOT,'/'):
        for e in root.findall('s3:CommonPrefixes/s3:Prefix',NS):
            s=(e.text or '').rstrip('/').split('/')[-1]
            if stable(s):ss.add(s)
    return sorted(ss)

def list_objects(prefix):
    out=[]
    for root in pages(prefix,''):
        for c in root.findall('s3:Contents',NS):
            k=c.findtext('s3:Key','',NS);sz=int(c.findtext('s3:Size','0',NS) or 0)
            if not k.endswith('.zip'):continue
            out.append((k,sz))
    return out

def in_dev(k,fam):
    if fam=='metrics':
        m=re.search(r'(20\d\d)-(\d\d)-(\d\d)',k)
        if not m:return False
        ym=f'{m.group(1)}-{m.group(2)}'
    else:
        ms=re.findall(r'(20\d\d)-(\d\d)',k)
        if not ms:return False
        ym=f'{ms[-1][0]}-{ms[-1][1]}'
    return LO<=ym<=HI

def inspect(s):
    d={}
    for fam,(tpl,_) in SOURCES.items():
        objs=[x for x in list_objects(tpl.format(s=s)) if in_dev(x[0],fam)]
        d[fam]={'files':len(objs),'bytes':sum(sz for _,sz in objs)}
    return s,d

def main():
    syms=symbols();tot={f:{'files':0,'bytes':0,'symbols':0} for f in SOURCES};errs=[]
    with ThreadPoolExecutor(max_workers=32) as ex:
        futs={ex.submit(inspect,s):s for s in syms}
        for n,f in enumerate(as_completed(futs),1):
            s=futs[f]
            try:
                _,d=f.result()
                for fam,x in d.items():
                    tot[fam]['files']+=x['files'];tot[fam]['bytes']+=x['bytes'];tot[fam]['symbols']+=int(x['files']>0)
            except Exception as e:errs.append({'symbol':s,'error':repr(e)})
            if n%100==0:print(f'inspected {n}/{len(syms)}',flush=True)
    if errs:raise RuntimeError(str(errs[:10]))
    for fam,x in tot.items():x['gib']=x['bytes']/(1024**3)
    total_bytes=sum(x['bytes'] for x in tot.values())
    summary={'version':'universal_factor_zoo_v14_core_factor_scale_v1','research_only':True,'strategy_outcomes_read':False,'future_return_labels_read':False,'final_holdout_files_read':False,'development_months':[LO,HI],'symbols_inspected':len(syms),'sources':tot,'total_bytes':total_bytes,'total_gib':total_bytes/(1024**3),'interpretation':'Compressed public-archive envelope only; builders should stream by month/source and retain derived anchor-level factors, not raw archives.'}
    OUT.mkdir(parents=True,exist_ok=True);(OUT/'summary.json').write_text(json.dumps(summary,indent=2,sort_keys=True),encoding='utf-8')
    print(json.dumps(summary,indent=2,sort_keys=True),flush=True)
if __name__=='__main__':main()
