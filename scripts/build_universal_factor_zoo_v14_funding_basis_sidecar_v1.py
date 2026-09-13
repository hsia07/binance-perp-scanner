#!/usr/bin/env python3
from __future__ import annotations

import bisect, csv, gzip, io, json, math, statistics, time, urllib.error, urllib.request, zipfile
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

SPEC=Path('research_specs/universal_factor_zoo_v14_funding_basis_sidecar_v1.json')
PARENT_DIR=Path('parent_neutral')
OUT=Path('backtest_results/universal_factor_zoo_v14_funding_basis_sidecar_v1')
BASE='https://data.binance.vision/data/futures/um/monthly'
UA={'User-Agent':'universal-factor-zoo-v14-funding-basis-sidecar-v1/1.0'}
HOUR=3600*1000
DAY=24*HOUR
FAMS=('premiumIndexKlines','markPriceKlines','indexPriceKlines')


def get(url,retries=6):
    err=None
    for i in range(retries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url,headers=UA),timeout=60) as r:return r.read()
        except urllib.error.HTTPError as e:
            if e.code==404:return None
            err=e
        except Exception as e:err=e
        if i<retries-1:time.sleep(min(10,.5*2**i))
    raise RuntimeError(f'GET failed {url}: {err!r}')


def rows_from_zip(url):
    raw=get(url)
    if raw is None:return [],0,404
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        text=z.read(z.namelist()[0]).decode('utf-8-sig',errors='replace')
    rr=[r for r in csv.reader(io.StringIO(text)) if r]
    if not rr:return [],len(raw),200
    header=rr[0]
    return [dict(zip(header,r)) for r in rr[1:]],len(raw),200


def funding_url(s,ym):return f'{BASE}/fundingRate/{s}/{s}-fundingRate-{ym}.zip'
def kline_url(fam,s,ym):return f'{BASE}/{fam}/{s}/1h/{s}-1h-{ym}.zip'

def f(v):
    try:return float(v)
    except:return None

def month_of_ms(t):return datetime.fromtimestamp(int(t)/1000,tz=timezone.utc).strftime('%Y-%m')

def month_end_ms(ym):
    y,m=map(int,ym.split('-'))
    if m==12:d=datetime(y+1,1,1,tzinfo=timezone.utc)
    else:d=datetime(y,m+1,1,tzinfo=timezone.utc)
    return int(d.timestamp()*1000)

def neutral_path():
    hits=list(PARENT_DIR.rglob('neutral_factor_panel.csv.gz'))
    if len(hits)!=1:raise RuntimeError(f'expected one neutral panel, found {hits}')
    return hits[0]

def iter_neutral_months(path):
    with gzip.open(path,'rt',encoding='utf-8',newline='') as fh:
        rd=csv.DictReader(fh);cur=None;buf=[]
        for r in rd:
            ym=month_of_ms(r['anchor_t'])
            if cur is None:cur=ym
            if ym!=cur:
                yield cur,buf;cur=ym;buf=[]
            buf.append(r)
        if buf:yield cur,buf

def parse_funding(rr):
    out=[]
    for r in rr:
        try:t=int(float(r['calc_time']));rate=float(r['last_funding_rate'])
        except:continue
        out.append((t,rate))
    out.sort();return out

def parse_kline(rr):
    out=[]
    for r in rr:
        try:t=int(float(r['close_time']));close=float(r['close'])
        except:continue
        out.append((t,close))
    out.sort();return out

def dedupe(xs):
    d={t:v for t,v in xs};return sorted(d.items())

def latest_before(xs,a,max_age_h):
    if not xs:return None
    ts=[x[0] for x in xs];i=bisect.bisect_left(ts,a)-1
    if i<0:return None
    t,v=xs[i]
    return (t,v) if 0<a-t<=max_age_h*HOUR else None

def vals_window(xs,a,h):
    ts=[x[0] for x in xs];lo=bisect.bisect_left(ts,a-h*HOUR);hi=bisect.bisect_left(ts,a)
    return [v for _,v in xs[lo:hi] if v is not None and math.isfinite(v)]
def sum_window(xs,a,h):
    vs=vals_window(xs,a,h);return sum(vs) if vs else None

def mean_if(vs,n):return statistics.mean(vs) if len(vs)>=n else None
def z_if(vs,n):
    if len(vs)<n:return None
    sd=statistics.stdev(vs) if len(vs)>=2 else 0
    return (vs[-1]-statistics.mean(vs))/sd if sd>0 else None

def percentile(rows,key,outkey):
    pairs=[(float(r[key]),i) for i,r in enumerate(rows) if r.get(key) not in (None,'') and math.isfinite(float(r[key]))]
    pairs.sort();n=len(pairs)
    if n==0:return
    j=0
    while j<n:
        k=j+1
        while k<n and pairs[k][0]==pairs[j][0]:k+=1
        rank=.5 if n==1 else ((j+k-1)/2)/(n-1)
        for z in range(j,k):rows[pairs[z][1]][outkey]=rank
        j=k

def fetch_symbol_month(sym,ym):
    meta=[]
    rr,b,st=rows_from_zip(funding_url(sym,ym));meta.append(('fundingRate',b,st));fund=parse_funding(rr)
    ks={}
    for fam in FAMS:
        rr,b,st=rows_from_zip(kline_url(fam,sym,ym));meta.append((fam,b,st));ks[fam]=parse_kline(rr)
    return sym,fund,ks,meta

def main():
    spec=json.loads(SPEC.read_text())
    parent=neutral_path();OUT.mkdir(parents=True,exist_ok=True)
    outp=OUT/'funding_basis_sidecar.csv.gz'
    fields=['anchor_t','symbol','latest_realized_funding','realized_funding_sum_24h','realized_funding_sum_72h','premium_last_completed','premium_mean_6h','premium_mean_24h','premium_z_7d','mark_minus_index_pct_last_completed','funding_percentile','premium_percentile','funding_basis_available','latest_funding_t','latest_premium_close_t','latest_mark_close_t','latest_index_close_t']
    tails=defaultdict(lambda:defaultdict(list));monthly=[];manifest=[];total=0;available=0;errors=[]
    with gzip.open(outp,'wt',encoding='utf-8',newline='') as ofh:
        wr=csv.DictWriter(ofh,fieldnames=fields);wr.writeheader()
        for ym,nrows in iter_neutral_months(parent):
            syms=sorted({r['symbol'] for r in nrows});cur={}
            with ThreadPoolExecutor(max_workers=24) as ex:
                futs={ex.submit(fetch_symbol_month,s,ym):s for s in syms}
                for fut in as_completed(futs):
                    s=futs[fut]
                    try:
                        sym,fund,ks,meta=fut.result();cur[sym]={'fundingRate':fund,**ks}
                        for fam,b,st in meta:manifest.append({'month':ym,'symbol':sym,'family':fam,'bytes':b,'status':st})
                    except Exception as e:errors.append({'month':ym,'symbol':s,'error':repr(e)})
            if errors:raise RuntimeError(errors[:5])
            combined={}
            for s in syms:
                combined[s]={}
                for fam in ('fundingRate',)+FAMS:
                    combined[s][fam]=dedupe(tails[s][fam]+cur.get(s,{}).get(fam,[]))
            by_anchor=defaultdict(list)
            for nr in nrows:
                a=int(nr['anchor_t']);s=nr['symbol'];d=combined.get(s,{})
                fund=d.get('fundingRate',[]);prem=d.get('premiumIndexKlines',[]);mark=d.get('markPriceKlines',[]);idx=d.get('indexPriceKlines',[])
                lf=latest_before(fund,a,9);lp=latest_before(prem,a,2);lm=latest_before(mark,a,2);li=latest_before(idx,a,2)
                p6=vals_window(prem,a,6);p24=vals_window(prem,a,24);p7=vals_window(prem,a,168)
                fund24=sum_window(fund,a,24);fund72=sum_window(fund,a,72)
                pm6=mean_if(p6,6);pm24=mean_if(p24,23);pz=z_if(p7,160)
                basis=(lm[1]/li[1]-1.0) if lm and li and li[1]!=0 else None
                primitive_values=(lf[1] if lf else None,fund24,fund72,lp[1] if lp else None,pm6,pm24,pz,basis)
                family_available=int(all(v is not None and math.isfinite(float(v)) for v in primitive_values))
                row={'anchor_t':a,'symbol':s,
                     'latest_realized_funding':lf[1] if lf else None,
                     'realized_funding_sum_24h':fund24,
                     'realized_funding_sum_72h':fund72,
                     'premium_last_completed':lp[1] if lp else None,
                     'premium_mean_6h':pm6,'premium_mean_24h':pm24,'premium_z_7d':pz,
                     'mark_minus_index_pct_last_completed':basis,
                     'funding_percentile':None,'premium_percentile':None,
                     'funding_basis_available':family_available,
                     'latest_funding_t':lf[0] if lf else None,'latest_premium_close_t':lp[0] if lp else None,'latest_mark_close_t':lm[0] if lm else None,'latest_index_close_t':li[0] if li else None}
                for k in ('latest_funding_t','latest_premium_close_t','latest_mark_close_t','latest_index_close_t'):
                    if row[k] is not None and not row[k]<a:raise AssertionError((k,row[k],a,s))
                by_anchor[a].append(row)
            month_av=0
            for a in sorted(by_anchor):
                rows=by_anchor[a];percentile(rows,'latest_realized_funding','funding_percentile');percentile(rows,'premium_last_completed','premium_percentile')
                for row in rows:
                    wr.writerow({k:row.get(k) for k in fields});total+=1;available+=row['funding_basis_available'];month_av+=row['funding_basis_available']
            monthly.append({'month':ym,'rows':len(nrows),'symbols':len(syms),'available_rows':month_av,'available_fraction':month_av/len(nrows) if nrows else None})
            cutoff=month_end_ms(ym)-8*DAY
            for s in syms:
                for fam in ('fundingRate',)+FAMS:tails[s][fam]=[(t,v) for t,v in combined[s][fam] if t>=cutoff]
            print(json.dumps(monthly[-1]),flush=True)
    overall=available/total if total else 0.0
    summary={'version':spec['version'],'research_only':True,'strategy_use_enabled':False,'parent_rows':total,'sidecar_rows':total,'funding_basis_available_rows':available,'funding_basis_available_fraction':overall,'monthly':monthly,'download_bytes':sum(x['bytes'] for x in manifest),'download_file_200_count':sum(x['status']==200 for x in manifest),'download_file_404_count':sum(x['status']==404 for x in manifest),'strategy_outcomes_read':False,'future_return_labels_read':False,'final_holdout_read':False}
    (OUT/'summary.json').write_text(json.dumps(summary,indent=2,sort_keys=True))
    (OUT/'source_manifest.json').write_text(json.dumps(manifest,indent=2,sort_keys=True))
    if total!=806043:raise SystemExit(f'parent row mismatch {total}')
    if overall<float(spec['availability_gate']['overall_min_fraction']):raise SystemExit(f'overall availability gate failed {overall}')
    bad=[x for x in monthly if x['available_fraction'] is not None and x['available_fraction']<float(spec['availability_gate']['monthly_min_fraction'])]
    if bad:raise SystemExit(f'monthly availability gate failed {bad}')
    print(json.dumps(summary,indent=2),flush=True)

if __name__=='__main__':main()
