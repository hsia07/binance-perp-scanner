#!/usr/bin/env python3
"""Causal parser smoke for v14 core derivative factor families.

Fixed historical sample only (LTCUSDT, 2024-01-15 anchors). No strategy outcomes,
future-return labels, or Final Holdout data are read. The goal is to verify that
funding/basis/positioning features can be reconstructed using only observations
strictly known before each 6h anchor.
"""
from __future__ import annotations
import bisect,csv,io,json,math,statistics,time,urllib.error,urllib.request,zipfile
from datetime import datetime,timezone
from pathlib import Path

OUT=Path('backtest_results/universal_factor_zoo_v14_core_factor_smoke')
BASE='https://data.binance.vision/data/futures/um'
S='LTCUSDT';MONTH='2024-01';DAY='2024-01-15';HOUR=3600*1000
UA={'User-Agent':'universal-factor-zoo-v14-core-factor-smoke/1.0'}
ANCHORS=[datetime(2024,1,15,h,tzinfo=timezone.utc) for h in (0,6,12,18)]


def get(url,retries=5):
    err=None
    for i in range(retries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url,headers=UA),timeout=45) as r:return r.read()
        except urllib.error.HTTPError as e:
            if e.code==404:return None
            err=e
        except Exception as e:err=e
        if i<retries-1:time.sleep(min(6,.5*2**i))
    raise RuntimeError(f'{url}: {err!r}')

def zip_rows(url):
    raw=get(url)
    if raw is None:return []
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        text=z.read(z.namelist()[0]).decode('utf-8-sig',errors='replace')
    rr=[r for r in csv.reader(io.StringIO(text)) if r]
    if not rr:return []
    header=rr[0];return [dict(zip(header,r)) for r in rr[1:]]

def ms(v):return int(float(v))
def f(v):
    try:return float(v)
    except:return None

def kline_url(fam):
    return f'{BASE}/monthly/{fam}/{S}/1h/{S}-1h-{MONTH}.zip'
def funding_url():return f'{BASE}/monthly/fundingRate/{S}/{S}-fundingRate-{MONTH}.zip'
def metric_url(day):return f'{BASE}/daily/metrics/{S}/{S}-metrics-{day}.zip'

def parse_dt(s):
    return int(datetime.strptime(s,'%Y-%m-%d %H:%M:%S').replace(tzinfo=timezone.utc).timestamp()*1000)

def latest_before(rows,t,key):
    xs=[r for r in rows if r['_t']<t]
    return xs[-1] if xs else None

def latest_at_or_before_with_age(rows,t,max_age_ms=10*60*1000):
    times=[r['_t'] for r in rows];i=bisect.bisect_right(times,t)-1
    if i<0:return None
    r=rows[i]
    return r if 0<=t-r['_t']<=max_age_ms else None

def mean(xs):return statistics.mean(xs) if xs else None

def stdev(xs):return statistics.stdev(xs) if len(xs)>=2 else None

def z_last(xs):
    sd=stdev(xs)
    return (xs[-1]-mean(xs))/sd if xs and sd and sd>0 else None

def main():
    funding=zip_rows(funding_url())
    for r in funding:r['_t']=ms(r['calc_time']);r['_rate']=f(r['last_funding_rate'])
    funding.sort(key=lambda r:r['_t'])

    fams={}
    for fam in ('premiumIndexKlines','markPriceKlines','indexPriceKlines'):
        rows=zip_rows(kline_url(fam))
        for r in rows:r['_open_t']=ms(r['open_time']);r['_close_t']=ms(r['close_time']);r['_close']=f(r['close'])
        rows.sort(key=lambda r:r['_close_t']);fams[fam]=rows

    metrics=[]
    for day in ('2024-01-12','2024-01-13','2024-01-14','2024-01-15'):
        for r in zip_rows(metric_url(day)):
            r['_t']=parse_dt(r['create_time'])
            r['_oi']=f(r['sum_open_interest']);r['_oi_value']=f(r['sum_open_interest_value'])
            r['_top_ratio']=f(r['sum_toptrader_long_short_ratio']);r['_global_ratio']=f(r['count_long_short_ratio']);r['_taker_ratio']=f(r['sum_taker_long_short_vol_ratio'])
            metrics.append(r)
    metrics.sort(key=lambda r:r['_t'])

    out=[]
    for adt in ANCHORS:
        a=int(adt.timestamp()*1000)
        fr=[r for r in funding if r['_t']<a and r['_rate'] is not None]
        latest_f=fr[-1]['_rate'] if fr else None
        fund24=sum(r['_rate'] for r in fr if a-24*HOUR<=r['_t']<a) if fr else None
        fund72=sum(r['_rate'] for r in fr if a-72*HOUR<=r['_t']<a) if fr else None

        prem=[r for r in fams['premiumIndexKlines'] if r['_close_t']<a and r['_close'] is not None]
        p6=[r['_close'] for r in prem if a-6*HOUR<=r['_close_t']<a]
        p24=[r['_close'] for r in prem if a-24*HOUR<=r['_close_t']<a]
        p7=[r['_close'] for r in prem if a-168*HOUR<=r['_close_t']<a]
        p_last=prem[-1]['_close'] if prem else None

        mark=latest_before([dict(r,_t=r['_close_t']) for r in fams['markPriceKlines']],a,'_t')
        index=latest_before([dict(r,_t=r['_close_t']) for r in fams['indexPriceKlines']],a,'_t')
        mark_index=(mark['_close']/index['_close']-1) if mark and index and index['_close'] else None

        cur=latest_at_or_before_with_age(metrics,a-1)
        def delta(hours,field):
            if cur is None or cur[field] is None:return None
            old=latest_at_or_before_with_age(metrics,a-hours*HOUR)
            if old is None or old[field] in (None,0):return None
            return cur[field]/old[field]-1

        row={
          'anchor_t':a,'anchor_utc':adt.isoformat(),
          'latest_realized_funding':latest_f,'realized_funding_sum_24h':fund24,'realized_funding_sum_72h':fund72,
          'premium_last_completed':p_last,'premium_mean_6h':mean(p6),'premium_mean_24h':mean(p24),'premium_z_7d':z_last(p7),
          'mark_minus_index_pct_last_completed':mark_index,
          'open_interest_change_6h':delta(6,'_oi'),'open_interest_change_24h':delta(24,'_oi'),'open_interest_change_72h':delta(72,'_oi'),
          'open_interest_value_change_24h':delta(24,'_oi_value'),
          'top_trader_long_short_ratio_last':cur['_top_ratio'] if cur else None,
          'global_long_short_ratio_last':cur['_global_ratio'] if cur else None,
          'taker_long_short_ratio_last':cur['_taker_ratio'] if cur else None,
          'funding_basis_available':int(latest_f is not None and p_last is not None and mark_index is not None),
          'open_interest_positioning_available':int(cur is not None),
          'latest_metric_t':cur['_t'] if cur else None,
          'latest_funding_t':fr[-1]['_t'] if fr else None,
          'latest_premium_close_t':prem[-1]['_close_t'] if prem else None,
          'latest_mark_close_t':mark['_close_t'] if mark else None,
          'latest_index_close_t':index['_close_t'] if index else None
        }
        # Explicit causality assertions.
        for k in ('latest_metric_t','latest_funding_t','latest_premium_close_t','latest_mark_close_t','latest_index_close_t'):
            if row[k] is not None and not row[k]<a:raise AssertionError((k,row[k],a))
        out.append(row)

    feature_cols=[k for k in out[0] if k not in ('anchor_t','anchor_utc','latest_metric_t','latest_funding_t','latest_premium_close_t','latest_mark_close_t','latest_index_close_t')]
    missing={k:sum(r[k] is None for r in out) for k in feature_cols}
    summary={'version':'universal_factor_zoo_v14_core_factor_smoke_v1','research_only':True,'symbol':S,'sample_day':DAY,'anchors':len(out),'rows':out,'missing_by_feature':missing,'all_as_known_times_strictly_before_anchor':True,'strategy_outcomes_read':False,'future_return_labels_read':False,'final_holdout_read':False,'metric_baseline_rule':'latest snapshot at or before target time, max age 10 minutes'}
    OUT.mkdir(parents=True,exist_ok=True);(OUT/'summary.json').write_text(json.dumps(summary,indent=2,sort_keys=True),encoding='utf-8')
    with (OUT/'factors.csv').open('w',newline='',encoding='utf-8') as fh:
        w=csv.DictWriter(fh,fieldnames=list(out[0]));w.writeheader();w.writerows(out)
    print(json.dumps({'anchors':len(out),'missing_by_feature':missing,'all_as_known_times_strictly_before_anchor':True,'final_holdout_read':False},indent=2),flush=True)
if __name__=='__main__':main()
