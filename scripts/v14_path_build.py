#!/usr/bin/env python3
from __future__ import annotations
import csv,gzip,io,json,math,os,time,urllib.error,urllib.request,zipfile
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor,as_completed
from datetime import datetime,timedelta,timezone
from pathlib import Path

PARENT=Path('parent/oi_positioning_factor_panel.csv.gz')
OUT=Path('backtest_results/v14_path_substrate_v1')
MONTHLY='https://data.binance.vision/data/futures/um/monthly/klines'
DAILY='https://data.binance.vision/data/futures/um/daily/klines'
UA={'User-Agent':'v14-path-substrate-v1/1.0'}
STEP=15*60*1000
HORIZONS=(1,3,6,12,24,48)
# Must match the preregistered barrier grid exactly.
MULTS=(0.5,1.0,1.5,2.0,3.0)
SHARDS={
  0:('2023-09-13T00:00:00+00:00','2024-03-01T00:00:00+00:00'),
  1:('2024-03-01T00:00:00+00:00','2024-09-01T00:00:00+00:00'),
  2:('2024-09-01T00:00:00+00:00','2025-03-01T00:00:00+00:00'),
  3:('2025-03-01T00:00:00+00:00','2025-09-01T00:00:00+00:00'),
}
FINAL_START=int(datetime(2025,9,13,tzinfo=timezone.utc).timestamp()*1000)

def ms(s): return int(datetime.fromisoformat(s).timestamp()*1000)
def ym(t): return datetime.fromtimestamp(t/1000,tz=timezone.utc).strftime('%Y-%m')
def day(t): return datetime.fromtimestamp(t/1000,tz=timezone.utc).strftime('%Y-%m-%d')

def months_between(a,b):
    d=datetime.fromtimestamp(a/1000,tz=timezone.utc).replace(day=1,hour=0,minute=0,second=0,microsecond=0)
    end=datetime.fromtimestamp((b-1)/1000,tz=timezone.utc).replace(day=1,hour=0,minute=0,second=0,microsecond=0)
    out=[]
    while d<=end:
        out.append(d.strftime('%Y-%m'))
        d=(d.replace(day=28)+timedelta(days=4)).replace(day=1)
    return out

def get(url,retries=6):
    err=None
    for i in range(retries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url,headers=UA),timeout=60) as r:return r.read()
        except urllib.error.HTTPError as e:
            if e.code==404:return None
            err=e
        except Exception as e:err=e
        if i<retries-1:time.sleep(min(8,0.5*(2**i)))
    raise RuntimeError(f'GET failed: {url}: {err!r}')

def parse_zip(raw):
    if raw is None:return []
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        names=[n for n in z.namelist() if not n.endswith('/')]
        if not names:return []
        rr=list(csv.reader(io.StringIO(z.read(names[0]).decode('utf-8-sig',errors='replace'))))
    if rr and rr[0] and not rr[0][0].replace('.','',1).isdigit():rr=rr[1:]
    out=[]
    for r in rr:
        if len(r)<5:continue
        try:out.append((int(float(r[0])),float(r[1]),float(r[2]),float(r[3]),float(r[4])))
        except Exception:pass
    return out

def load_symbol(sym,start_t,end_t):
    rows=[]; hits=miss=0
    for m in months_between(start_t,min(end_t,ms('2025-09-01T00:00:00+00:00'))):
        fn=f'{sym}-15m-{m}.zip'; raw=get(f'{MONTHLY}/{sym}/15m/{fn}')
        hits+=raw is not None; miss+=raw is None; rows+=parse_zip(raw)
    if end_t>ms('2025-09-01T00:00:00+00:00'):
        for d in ('2025-09-01','2025-09-02'):
            fn=f'{sym}-15m-{d}.zip'; raw=get(f'{DAILY}/{sym}/15m/{fn}')
            hits+=raw is not None; miss+=raw is None; rows+=parse_zip(raw)
    rows={r[0]:r for r in rows if r[0]<FINAL_START}
    return sym,rows,hits,miss

def num(v):
    try:
        x=float(v);return x if math.isfinite(x) else None
    except Exception:return None

def features(parent,bar_by_t):
    a=int(parent['anchor_t']); atr=num(parent.get('atr14_1h_pct'))
    seq=[bar_by_t.get(a+i*STEP) for i in range(48*4)]
    entry=seq[0][1] if seq[0] else None
    full=int(all(x is not None for x in seq))
    out={'anchor_t':a,'symbol':parent['symbol'],'entry_open':entry,'path_bars_available':sum(x is not None for x in seq),'full_48h_path_available':full}
    for h in HORIZONS:
        n=h*4; xs=seq[:n]
        ok=entry is not None and all(x is not None for x in xs)
        out[f'ret_{h}h']=xs[-1][4]/entry-1 if ok else None
        out[f'mfe_{h}h']=max(x[2] for x in xs)/entry-1 if ok else None
        out[f'mae_{h}h']=min(x[3] for x in xs)/entry-1 if ok else None
    for m in MULTS:
        tag=str(m).replace('.','p'); up=dn=None
        # First-hit ordering is only knowable when the full 48h path is complete.
        # Missing bars are never skipped to infer a later first hit.
        if full and entry is not None and atr is not None and atr>0:
            up_px=entry*(1+m*atr); dn_px=entry*(1-m*atr)
            for i,b in enumerate(seq,1):
                if up is None and b[2]>=up_px:up=i
                if dn is None and b[3]<=dn_px:dn=i
                if up is not None and dn is not None:break
        out[f'up_{tag}atr_first_bar']=up
        out[f'down_{tag}atr_first_bar']=dn
        out[f'{tag}atr_same_bar_tie']=(int(up is not None and up==dn) if full else None)
    return out

def main():
    shard=int(os.environ.get('SHARD','0')); start,end=map(ms,SHARDS[shard]); forward_end=end+48*3600*1000
    rows=[]; bysym=defaultdict(list)
    with gzip.open(PARENT,'rt',encoding='utf-8',newline='') as f:
        for r in csv.DictReader(f):
            t=int(r['anchor_t'])
            if start<=t<end:rows.append(r);bysym[r['symbol']].append(r)
    print(json.dumps({'shard':shard,'rows':len(rows),'symbols':len(bysym)}),flush=True)
    data={};hits=miss=0
    with ThreadPoolExecutor(max_workers=24) as ex:
        futs={ex.submit(load_symbol,s,start,forward_end):s for s in bysym}
        for n,fut in enumerate(as_completed(futs),1):
            s,d,h,m=fut.result();data[s]=d;hits+=h;miss+=m
            if n%50==0 or n==len(futs):print(f'loaded {n}/{len(futs)} symbols hits={hits} miss={miss}',flush=True)
    OUT.mkdir(parents=True,exist_ok=True)
    fields=['anchor_t','symbol','entry_open','path_bars_available','full_48h_path_available']
    for h in HORIZONS:fields += [f'ret_{h}h',f'mfe_{h}h',f'mae_{h}h']
    for m in MULTS:
        tag=str(m).replace('.','p');fields += [f'up_{tag}atr_first_bar',f'down_{tag}atr_first_bar',f'{tag}atr_same_bar_tie']
    p=OUT/f'path_shard_{shard}.csv.gz'; complete=0
    with gzip.open(p,'wt',encoding='utf-8',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields);w.writeheader()
        for r in rows:
            z=features(r,data.get(r['symbol'],{}));complete+=z['full_48h_path_available'];w.writerow(z)
    summary={'version':'v14_path_substrate_v1_fix1','shard':shard,'rows':len(rows),'symbols':len(bysym),'complete_48h_rows':complete,'complete_48h_fraction':complete/len(rows) if rows else 0,'archive_hits':hits,'archive_404':miss,'final_holdout_read':False,'strategy_selection_performed':False,'parent_artifact_id':10310887804,'parent_artifact_digest':'sha256:3e9e8f85dc520bafe4fec7cd5b8dd9eb1473928733eff9df8918f7017bd46eef','implementation_fix_only':True,'preregistered_barrier_grid':[0.5,1.0,1.5,2.0,3.0],'incomplete_barrier_rows_quarantined':True}
    (OUT/f'summary_shard_{shard}.json').write_text(json.dumps(summary,indent=2,sort_keys=True))
    print(json.dumps(summary,indent=2,sort_keys=True),flush=True)

if __name__=='__main__':main()
