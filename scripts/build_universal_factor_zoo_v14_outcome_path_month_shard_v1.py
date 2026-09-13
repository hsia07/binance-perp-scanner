#!/usr/bin/env python3
from __future__ import annotations
import argparse,bisect,csv,gzip,io,json,math,time,urllib.error,urllib.request,zipfile
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor,as_completed
from datetime import datetime,timezone
from pathlib import Path

PARENT_DIR=Path('parent_neutral');BASE='https://data.binance.vision/data/futures/um/monthly';UA={'User-Agent':'universal-factor-zoo-v14-outcome-path-shard-v1/2.0'}
M15=15*60*1000;HOUR=3600*1000;DATA_END=int(datetime(2025,9,1,tzinfo=timezone.utc).timestamp()*1000)
HORIZONS=(6,12,24,48,72);MULTS=(0.50,0.75,1.00,1.25,1.50,2.00,2.50,3.00,4.00)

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
    raise RuntimeError(f'{url}: {err!r}')
def f(v):
    try:return float(v)
    except:return None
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
def month_of_ms(t):return datetime.fromtimestamp(int(t)/1000,tz=timezone.utc).strftime('%Y-%m')
def next_month(ym):
    y,m=map(int,ym.split('-'));m+=1
    if m==13:y+=1;m=1
    return f'{y:04d}-{m:02d}'
def unzip_rows(url):
    raw=get(url)
    if raw is None:return [],0,404
    with zipfile.ZipFile(io.BytesIO(raw)) as z:text=z.read(z.namelist()[0]).decode('utf-8-sig',errors='replace')
    return [r for r in csv.DictReader(io.StringIO(text))],len(raw),200
def kline_url(s,ym):return f'{BASE}/klines/{s}/15m/{s}-15m-{ym}.zip'
def funding_url(s,ym):return f'{BASE}/fundingRate/{s}/{s}-fundingRate-{ym}.zip'
def parse_bars(rr):
    out=[]
    for r in rr:
        try:t=int(float(r['open_time']));o=float(r['open']);h=float(r['high']);l=float(r['low']);c=float(r['close'])
        except:continue
        if t<DATA_END:out.append((t,o,h,l,c))
    out.sort();return out
def parse_funding(rr):
    out=[]
    for r in rr:
        try:t=int(float(r['calc_time']));rate=float(r['last_funding_rate'])
        except:continue
        if t<DATA_END:out.append((t,rate))
    out.sort();return out
def mult_name(x):return f'{int(round(x*100)):03d}'
def load_symbol(sym,ym):
    months=[ym] if ym=='2025-08' else [ym,next_month(ym)];bars=[];fund=[];meta=[];fund_status={}
    for m in months:
        rr,b,st=unzip_rows(kline_url(sym,m));meta.append(('klines15m',m,b,st));bars.extend(parse_bars(rr))
        rr,b,st=unzip_rows(funding_url(sym,m));meta.append(('fundingRate',m,b,st));fund.extend(parse_funding(rr));fund_status[m]=st
    bd={x[0]:x for x in bars};fd={x[0]:x[1] for x in fund}
    bars=[bd[t] for t in sorted(bd)];fund=sorted(fd.items())
    return bars,fund,fund_status,meta
def funding_sum(fund,a,end):return sum(v for t,v in fund if a<t<end)
def required_months(a,end):
    # Max horizon is 72h, so at most two calendar months can be touched.
    first=month_of_ms(a);last=month_of_ms(max(a,end-1))
    return {first} if first==last else {first,last}
def build_symbol(sym,parent_rows,ym):
    bars,fund,fund_status,meta=load_symbol(sym,ym);times=[x[0] for x in bars];by_t={x[0]:x for x in bars};out=[]
    for p in parent_rows:
        a=int(p['anchor_t']);atr_pct=float(p['atr14_1h_pct']);entry_bar=by_t.get(a)
        row={'anchor_t':a,'symbol':sym,'entry_price':None,'atr_unit':None,'max_path_bars_available':0}
        for h in HORIZONS:
            row[f'h{h}_available']=0;row[f'h{h}_close_ret']=None;row[f'h{h}_mfe']=None;row[f'h{h}_mae']=None;row[f'h{h}_future_funding_sum']=None;row[f'h{h}_funding_available']=0
        for m in MULTS:row[f'up_hit_idx_atr_{mult_name(m)}']=None;row[f'down_hit_idx_atr_{mult_name(m)}']=None
        if entry_bar is None or not math.isfinite(atr_pct) or atr_pct<=0:
            out.append(row);continue
        entry=entry_bar[1];unit=entry*atr_pct;row['entry_price']=entry;row['atr_unit']=unit
        max_end=min(a+72*HOUR,DATA_END);lo=bisect.bisect_left(times,a);hi=bisect.bisect_left(times,max_end);path=bars[lo:hi];row['max_path_bars_available']=len(path)
        for m in MULTS:
            up=entry+m*unit;down=entry-m*unit;ui=None;di=None
            for bar in path:
                slot=(bar[0]-a)//M15
                if ui is None and bar[2]>=up:ui=int(slot)
                if di is None and bar[3]<=down:di=int(slot)
                if ui is not None and di is not None:break
            row[f'up_hit_idx_atr_{mult_name(m)}']=ui;row[f'down_hit_idx_atr_{mult_name(m)}']=di
        for h in HORIZONS:
            end=a+h*HOUR
            if end>DATA_END:continue
            expected=h*4;hh=bisect.bisect_left(times,end);xs=bars[lo:hh]
            if not xs or xs[0][0]!=a:continue
            last_expected=a+(expected-1)*M15
            complete=(len(xs)/expected)>=0.98 and xs[-1][0]==last_expected
            if not complete:continue
            row[f'h{h}_available']=1;row[f'h{h}_close_ret']=xs[-1][4]/entry-1.0
            row[f'h{h}_mfe']=max(b[2] for b in xs)/entry-1.0;row[f'h{h}_mae']=min(b[3] for b in xs)/entry-1.0
            f_ok=all(fund_status.get(m)==200 for m in required_months(a,end))
            row[f'h{h}_funding_available']=int(f_ok)
            row[f'h{h}_future_funding_sum']=funding_sum(fund,a,end) if f_ok else None
        out.append(row)
    return out,meta
def main():
    ap=argparse.ArgumentParser();ap.add_argument('--month',required=True);args=ap.parse_args();ym=args.month
    rows=month_rows(parent_path(),ym)
    if not rows:raise SystemExit(f'no rows {ym}')
    bysym=defaultdict(list)
    for r in rows:bysym[r['symbol']].append(r)
    allrows=[];manifest=[];errors=[]
    with ThreadPoolExecutor(max_workers=24) as ex:
        futs={ex.submit(build_symbol,s,rr,ym):s for s,rr in bysym.items()}
        for n,fut in enumerate(as_completed(futs),1):
            s=futs[fut]
            try:
                rr,meta=fut.result();allrows.extend(rr)
                for fam,m,b,st in meta:manifest.append({'symbol':s,'family':fam,'month':m,'bytes':b,'status':st})
            except Exception as e:errors.append({'symbol':s,'error':repr(e)})
            if n%50==0:print(f'{ym} symbols {n}/{len(futs)}',flush=True)
    if errors:raise RuntimeError(errors[:5])
    mp={(r['anchor_t'],r['symbol']):r for r in allrows};OUT=Path(f'backtest_results/universal_factor_zoo_v14_outcome_path_shards/{ym}');OUT.mkdir(parents=True,exist_ok=True)
    fields=['anchor_t','symbol','entry_price','atr_unit','max_path_bars_available']
    for h in HORIZONS:fields += [f'h{h}_available',f'h{h}_close_ret',f'h{h}_mfe',f'h{h}_mae',f'h{h}_future_funding_sum',f'h{h}_funding_available']
    for m in MULTS:fields += [f'up_hit_idx_atr_{mult_name(m)}',f'down_hit_idx_atr_{mult_name(m)}']
    counts={h:0 for h in HORIZONS};fund_counts={h:0 for h in HORIZONS}
    with gzip.open(OUT/'outcome_path_sidecar.csv.gz','wt',encoding='utf-8',newline='') as fh:
        w=csv.DictWriter(fh,fieldnames=fields);w.writeheader()
        for p in rows:
            k=(int(p['anchor_t']),p['symbol']);r=mp.get(k,{'anchor_t':k[0],'symbol':k[1]})
            for h in HORIZONS:
                counts[h]+=int(r.get(f'h{h}_available') or 0);fund_counts[h]+=int(r.get(f'h{h}_funding_available') or 0)
            w.writerow({x:r.get(x) for x in fields})
    summary={'version':'universal_factor_zoo_v14_outcome_path_month_shard_v2','month':ym,'rows':len(rows),'symbols':len(bysym),'horizon_available_rows':counts,'horizon_funding_available_rows':fund_counts,'download_bytes':sum(x['bytes'] for x in manifest),'download_200_count':sum(x['status']==200 for x in manifest),'download_404_count':sum(x['status']==404 for x in manifest),'strategy_ranked':False,'final_holdout_read':False,'post_development_boundary_read':False}
    (OUT/'summary.json').write_text(json.dumps(summary,indent=2,sort_keys=True));(OUT/'source_manifest.json').write_text(json.dumps(manifest,indent=2,sort_keys=True));print(json.dumps(summary,indent=2),flush=True)
if __name__=='__main__':main()
