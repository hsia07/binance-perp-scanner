#!/usr/bin/env python3
from __future__ import annotations
import json,time,urllib.parse,urllib.request,xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path

OUT=Path('backtest_results/universal_factor_zoo_v14_outcome_path_scale_audit')
S3='https://s3-ap-northeast-1.amazonaws.com/data.binance.vision';NS={'s3':'http://s3.amazonaws.com/doc/2006-03-01/'}
UA={'User-Agent':'universal-factor-zoo-v14-outcome-path-scale-audit/1.0'}
START='2023-09';END='2025-08'

def get(url,retries=5):
    err=None
    for i in range(retries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url,headers=UA),timeout=60) as r:return r.read()
        except Exception as e:err=e
        if i<retries-1:time.sleep(min(8,.5*2**i))
    raise RuntimeError(f'{url}: {err!r}')
def pages(prefix):
    token=None
    while True:
        q={'list-type':'2','max-keys':'1000','prefix':prefix}
        if token:q['continuation-token']=token
        root=ET.fromstring(get(S3+'?'+urllib.parse.urlencode(q)))
        yield root
        if root.findtext('s3:IsTruncated','false',NS)!='true':break
        token=root.findtext('s3:NextContinuationToken',None,NS)
        if not token:break
def scan(prefix,kind):
    total=0;files=0;symbols=set();months=defaultdict(lambda:[0,0])
    for root in pages(prefix):
        for c in root.findall('s3:Contents',NS):
            k=c.findtext('s3:Key','',NS);size=int(c.findtext('s3:Size','0',NS) or 0)
            if not k.endswith('.zip') or k.endswith('.CHECKSUM'):continue
            fn=k.rsplit('/',1)[-1]
            if kind=='klines15m':
                if '-15m-' not in fn:continue
                ym=fn.rsplit('-15m-',1)[-1][:7]
                sym=k.split('/')[-3]
            else:
                marker='-fundingRate-'
                if marker not in fn:continue
                ym=fn.rsplit(marker,1)[-1][:7]
                sym=k.split('/')[-2]
            if not (START<=ym<=END):continue
            total+=size;files+=1;symbols.add(sym);months[ym][0]+=1;months[ym][1]+=size
    return {'files':files,'bytes':total,'gib':total/(1024**3),'symbols':len(symbols),'monthly':{m:{'files':v[0],'gib':v[1]/(1024**3)} for m,v in sorted(months.items())}}
def main():
    kl=scan('data/futures/um/monthly/klines/','klines15m')
    # The generic klines tree contains all intervals, so filter above keeps 15m only.
    fr=scan('data/futures/um/monthly/fundingRate/','fundingRate')
    summary={'version':'universal_factor_zoo_v14_outcome_path_scale_audit_v1','research_only':True,'development_months':[START,END],'sources':{'klines15m':kl,'fundingRate':fr},'total_gib':kl['gib']+fr['gib'],'strategy_outcomes_read':False,'future_return_labels_read':False,'final_holdout_read':False,'note':'Archive metadata sizes only; no kline or funding payloads are downloaded.'}
    OUT.mkdir(parents=True,exist_ok=True);(OUT/'summary.json').write_text(json.dumps(summary,indent=2,sort_keys=True));print(json.dumps({k:summary[k] for k in ('development_months','sources','total_gib','final_holdout_read')},indent=2),flush=True)
if __name__=='__main__':main()
