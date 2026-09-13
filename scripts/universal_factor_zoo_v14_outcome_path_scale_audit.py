#!/usr/bin/env python3
from __future__ import annotations
import json,re,time,urllib.parse,urllib.request,xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor,as_completed
from pathlib import Path

OUT=Path('backtest_results/universal_factor_zoo_v14_outcome_path_scale_audit')
S3='https://s3-ap-northeast-1.amazonaws.com/data.binance.vision';NS={'s3':'http://s3.amazonaws.com/doc/2006-03-01/'}
UA={'User-Agent':'universal-factor-zoo-v14-outcome-path-scale-audit/2.0'}
START='2023-09';END='2025-08';ROOT='data/futures/um/monthly/klines/'

def get(url,retries=5):
    err=None
    for i in range(retries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url,headers=UA),timeout=45) as r:return r.read()
        except Exception as e:err=e
        if i<retries-1:time.sleep(min(8,.4*2**i))
    raise RuntimeError(f'{url}: {err!r}')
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
def stable(s):return '_' not in s and (s.endswith('USDT') or s.endswith('USDC') or s.endswith('BUSD'))
def symbols():
    out=set()
    for root in pages(ROOT,'/'):
        for e in root.findall('s3:CommonPrefixes/s3:Prefix',NS):
            s=(e.text or '').rstrip('/').split('/')[-1]
            if stable(s):out.add(s)
    return sorted(out)
def list_objects(prefix):
    out=[]
    for root in pages(prefix,''):
        for c in root.findall('s3:Contents',NS):
            k=c.findtext('s3:Key','',NS);sz=int(c.findtext('s3:Size','0',NS) or 0)
            if k.endswith('.zip') and not k.endswith('.CHECKSUM'):out.append((k,sz))
    return out
def dev_month(k):
    ms=re.findall(r'(20\d\d)-(\d\d)',k)
    if not ms:return None
    return f'{ms[-1][0]}-{ms[-1][1]}'
def inspect(s):
    kl=[x for x in list_objects(f'data/futures/um/monthly/klines/{s}/15m/') if (dev_month(x[0]) or '')>=START and (dev_month(x[0]) or '')<=END]
    fr=[x for x in list_objects(f'data/futures/um/monthly/fundingRate/{s}/') if (dev_month(x[0]) or '')>=START and (dev_month(x[0]) or '')<=END]
    return s,{'klines15m':{'files':len(kl),'bytes':sum(z for _,z in kl)},'fundingRate':{'files':len(fr),'bytes':sum(z for _,z in fr)}}
def main():
    syms=symbols();tot={k:{'files':0,'bytes':0,'symbols':0} for k in ('klines15m','fundingRate')};errs=[]
    with ThreadPoolExecutor(max_workers=32) as ex:
        futs={ex.submit(inspect,s):s for s in syms}
        for n,fut in enumerate(as_completed(futs),1):
            s=futs[fut]
            try:
                _,d=fut.result()
                for fam,x in d.items():
                    tot[fam]['files']+=x['files'];tot[fam]['bytes']+=x['bytes'];tot[fam]['symbols']+=int(x['files']>0)
            except Exception as e:errs.append({'symbol':s,'error':repr(e)})
            if n%100==0:print(f'inspected {n}/{len(syms)}',flush=True)
    if errs:raise RuntimeError(str(errs[:10]))
    for x in tot.values():x['gib']=x['bytes']/(1024**3)
    total=sum(x['bytes'] for x in tot.values())
    summary={'version':'universal_factor_zoo_v14_outcome_path_scale_audit_v2','research_only':True,'development_months':[START,END],'symbols_inspected':len(syms),'sources':tot,'total_bytes':total,'total_gib':total/(1024**3),'strategy_outcomes_read':False,'future_return_labels_read':False,'final_holdout_read':False,'note':'S3 object metadata only. Each symbol is inspected only at its 15m kline prefix and fundingRate prefix; no payload is downloaded.'}
    OUT.mkdir(parents=True,exist_ok=True);(OUT/'summary.json').write_text(json.dumps(summary,indent=2,sort_keys=True));print(json.dumps(summary,indent=2,sort_keys=True),flush=True)
if __name__=='__main__':main()
