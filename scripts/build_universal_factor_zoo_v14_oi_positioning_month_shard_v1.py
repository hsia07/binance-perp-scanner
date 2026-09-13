#!/usr/bin/env python3
from __future__ import annotations
import argparse,bisect,csv,gzip,io,json,math,time,urllib.error,urllib.request,zipfile
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor,as_completed
from datetime import datetime,timedelta,timezone
from pathlib import Path

PARENT_DIR=Path('parent_neutral');BASE='https://data.binance.vision/data/futures/um/daily/metrics'
UA={'User-Agent':'universal-factor-zoo-v14-oi-positioning-shard-v1/1.0'};HOUR=3600*1000

def get(url,retries=5):
    err=None
    for i in range(retries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url,headers=UA),timeout=45) as r:return r.read()
        except urllib.error.HTTPError as e:
            if e.code==404:return None
            err=e
        except Exception as e:err=e
        if i<retries-1:time.sleep(min(8,.5*2**i))
    raise RuntimeError(f'{url}: {err!r}')
def f(v):
    try:return float(v)
    except:return None
def parse_dt(s):return int(datetime.strptime(s,'%Y-%m-%d %H:%M:%S').replace(tzinfo=timezone.utc).timestamp()*1000)
def parent_path():
    xs=list(PARENT_DIR.rglob('neutral_factor_panel.csv.gz'))
    if len(xs)!=1:raise RuntimeError(xs)
    return xs[0]
def month_rows(path,ym):
    out=[]
    with gzip.open(path,'rt',encoding='utf-8',newline='') as fh:
        rd=csv.DictReader(fh)
        for r in rd:
            m=datetime.fromtimestamp(int(r['anchor_t'])/1000,tz=timezone.utc).strftime('%Y-%m')
            if m==ym:out.append(r)
            elif out and m>ym:break
    return out
def date_range(ym):
    y,m=map(int,ym.split('-'));start=datetime(y,m,1,tzinfo=timezone.utc)-timedelta(days=4)
    end=datetime(y+1,1,1,tzinfo=timezone.utc) if m==12 else datetime(y,m+1,1,tzinfo=timezone.utc)
    cur=start
    while cur<end:
        yield cur.strftime('%Y-%m-%d');cur+=timedelta(days=1)
def read_day(sym,day):
    url=f'{BASE}/{sym}/{sym}-metrics-{day}.zip';raw=get(url)
    if raw is None:return [],0,404
    with zipfile.ZipFile(io.BytesIO(raw)) as z:text=z.read(z.namelist()[0]).decode('utf-8-sig',errors='replace')
    rr=[r for r in csv.DictReader(io.StringIO(text))]
    out=[]
    for r in rr:
        try:t=parse_dt(r['create_time'])
        except:continue
        out.append((t,f(r.get('sum_open_interest')),f(r.get('sum_open_interest_value')),f(r.get('count_toptrader_long_short_ratio')),f(r.get('sum_toptrader_long_short_ratio')),f(r.get('count_long_short_ratio')),f(r.get('sum_taker_long_short_vol_ratio'))))
    return out,len(raw),200
def latest(times,rows,target,max_age=10*60*1000):
    i=bisect.bisect_right(times,target)-1
    if i<0:return None
    r=rows[i]
    return r if 0<=target-r[0]<=max_age else None
def delta(cur,old,idx):
    if cur is None or old is None or cur[idx] is None or old[idx] in (None,0):return None
    return cur[idx]/old[idx]-1.0
def build_symbol(sym,anchors,days):
    raw=[];meta=[]
    for day in days:
        rr,b,st=read_day(sym,day);raw.extend(rr);meta.append((day,b,st))
    raw.sort(key=lambda x:x[0]);times=[x[0] for x in raw];out=[]
    for a in anchors:
        cur=latest(times,raw,a-1);o6=latest(times,raw,a-6*HOUR);o24=latest(times,raw,a-24*HOUR);o72=latest(times,raw,a-72*HOUR)
        d6=delta(cur,o6,1);d24=delta(cur,o24,1);d72=delta(cur,o72,1);dv24=delta(cur,o24,2)
        ratios=(cur[3],cur[4],cur[5],cur[6]) if cur else (None,None,None,None)
        feature_values=(d6,d24,d72,dv24,*ratios)
        row={'anchor_t':a,'symbol':sym,
             'open_interest_change_6h':d6,'open_interest_change_24h':d24,'open_interest_change_72h':d72,
             'open_interest_value_change_24h':dv24,
             'top_trader_account_long_short_ratio_last':ratios[0],
             'top_trader_position_long_short_ratio_last':ratios[1],
             'global_account_long_short_ratio_last':ratios[2],
             'taker_buy_sell_volume_ratio_last':ratios[3],
             'oi_change_24h_percentile':None,
             'open_interest_positioning_available':int(all(v is not None and math.isfinite(float(v)) for v in feature_values)),
             'latest_metric_t':cur[0] if cur else None,'metric_6h_baseline_t':o6[0] if o6 else None,'metric_24h_baseline_t':o24[0] if o24 else None,'metric_72h_baseline_t':o72[0] if o72 else None}
        if row['latest_metric_t'] is not None and not row['latest_metric_t']<a:raise AssertionError((sym,a,row['latest_metric_t']))
        out.append(row)
    return out,meta
def percentile(rows):
    pairs=[(float(r['open_interest_change_24h']),i) for i,r in enumerate(rows) if r['open_interest_change_24h'] is not None and math.isfinite(float(r['open_interest_change_24h']))];pairs.sort();n=len(pairs)
    j=0
    while j<n:
        k=j+1
        while k<n and pairs[k][0]==pairs[j][0]:k+=1
        rank=.5 if n==1 else ((j+k-1)/2)/(n-1)
        for z in range(j,k):rows[pairs[z][1]]['oi_change_24h_percentile']=rank
        j=k
def main():
    ap=argparse.ArgumentParser();ap.add_argument('--month',required=True);args=ap.parse_args();ym=args.month
    rows=month_rows(parent_path(),ym)
    if not rows:raise SystemExit(f'no parent rows {ym}')
    bysym=defaultdict(list)
    for r in rows:bysym[r['symbol']].append(int(r['anchor_t']))
    days=list(date_range(ym));allrows=[];manifest=[];errors=[]
    with ThreadPoolExecutor(max_workers=32) as ex:
        futs={ex.submit(build_symbol,s,sorted(set(anchors)),days):s for s,anchors in bysym.items()}
        for n,fut in enumerate(as_completed(futs),1):
            s=futs[fut]
            try:
                rr,meta=fut.result();allrows.extend(rr)
                for day,b,st in meta:manifest.append({'symbol':s,'day':day,'bytes':b,'status':st})
            except Exception as e:errors.append({'symbol':s,'error':repr(e)})
            if n%50==0:print(f'{ym} symbols {n}/{len(futs)}',flush=True)
    if errors:raise RuntimeError(errors[:5])
    bya=defaultdict(list)
    for r in allrows:bya[r['anchor_t']].append(r)
    for a in bya:percentile(bya[a])
    mp={(r['anchor_t'],r['symbol']):r for r in allrows};OUT=Path(f'backtest_results/universal_factor_zoo_v14_oi_positioning_shards/{ym}');OUT.mkdir(parents=True,exist_ok=True)
    fields=['anchor_t','symbol','open_interest_change_6h','open_interest_change_24h','open_interest_change_72h','open_interest_value_change_24h','top_trader_account_long_short_ratio_last','top_trader_position_long_short_ratio_last','global_account_long_short_ratio_last','taker_buy_sell_volume_ratio_last','oi_change_24h_percentile','open_interest_positioning_available','latest_metric_t','metric_6h_baseline_t','metric_24h_baseline_t','metric_72h_baseline_t']
    avail=0
    with gzip.open(OUT/'oi_positioning_sidecar.csv.gz','wt',encoding='utf-8',newline='') as fh:
        w=csv.DictWriter(fh,fieldnames=fields);w.writeheader()
        for p in rows:
            k=(int(p['anchor_t']),p['symbol']);r=mp.get(k)
            if r is None:r={'anchor_t':k[0],'symbol':k[1],'open_interest_positioning_available':0}
            avail+=int(r.get('open_interest_positioning_available') or 0);w.writerow({x:r.get(x) for x in fields})
    summary={'version':'universal_factor_zoo_v14_oi_positioning_month_shard_v1','month':ym,'rows':len(rows),'symbols':len(bysym),'available_rows':avail,'available_fraction':avail/len(rows),'download_bytes':sum(x['bytes'] for x in manifest),'download_200_count':sum(x['status']==200 for x in manifest),'download_404_count':sum(x['status']==404 for x in manifest),'strategy_outcomes_read':False,'future_return_labels_read':False,'final_holdout_read':False}
    (OUT/'summary.json').write_text(json.dumps(summary,indent=2,sort_keys=True));print(json.dumps(summary,indent=2),flush=True)
if __name__=='__main__':main()
