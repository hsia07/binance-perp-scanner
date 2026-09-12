"""Strategy 4 BTC Z-score Extreme Reversion v1 — exploratory, research only.

Causal next-bar study on BTCUSDT.  Sweeps pre-registered families rather than
selecting a winner in code.  No exchange/order code is imported.
"""
from __future__ import annotations
import json, math, time, urllib.request
from pathlib import Path
import numpy as np
import pandas as pd

OUT=Path('backtest_results/strategy4_btc_zscore_reversion_v1'); OUT.mkdir(parents=True,exist_ok=True)
BASE='https://fapi.binance.com/fapi/v1/klines'
START=pd.Timestamp('2020-01-01',tz='UTC'); END=pd.Timestamp('2026-09-12',tz='UTC')
COST=0.001

def fetch(interval):
    step={'1h':3600000,'4h':14400000}[interval]; cur=int(START.timestamp()*1000); end=int(END.timestamp()*1000); rows=[]
    while cur<end:
        url=f'{BASE}?symbol=BTCUSDT&interval={interval}&startTime={cur}&endTime={end-1}&limit=1500'
        with urllib.request.urlopen(url,timeout=30) as r: x=json.load(r)
        if not x: break
        rows += x; nxt=int(x[-1][0])+step
        if nxt<=cur: break
        cur=nxt; time.sleep(.03)
    d=pd.DataFrame(rows,columns=['ot','o','h','l','c','v','ct','q','n','tb','tq','ig'])
    for c in ['o','h','l','c','v']: d[c]=pd.to_numeric(d[c])
    d['t']=pd.to_datetime(d.ot,unit='ms',utc=True); return d.drop_duplicates('t').sort_values('t').reset_index(drop=True)

def metrics(rs):
    a=np.asarray(rs,float); n=len(a)
    if not n:return {'n':0,'avg_r':None,'pf':None,'sum_r':0,'win_rate':None,'max_dd':None}
    gp=a[a>0].sum(); gl=-a[a<0].sum(); eq=np.cumsum(a); peak=np.maximum.accumulate(np.r_[0,eq]); dd=peak[1:]-eq
    return {'n':n,'avg_r':float(a.mean()),'pf':float(gp/gl) if gl>0 else None,'sum_r':float(a.sum()),'win_rate':float((a>0).mean()),'max_dd':float(dd.max()) if n else 0}

def run(d,look,zthr,mode,target,horizon):
    c=d.c; mu=c.rolling(look).mean(); sd=c.rolling(look).std(ddof=0); z=(c-mu)/sd
    ema20=c.ewm(span=20,adjust=False).mean(); ema50=c.ewm(span=50,adjust=False).mean()
    tr=pd.concat([(d.h-d.l),(d.h-c.shift()).abs(),(d.l-c.shift()).abs()],axis=1).max(axis=1); atr=tr.rolling(14).mean()
    rs=[]; times=[]; i=max(look,50)+2
    while i<len(d)-horizon-2:
        prev=float(z.iloc[i-1]); now=float(z.iloc[i]); side=0
        if mode=='DIRECT':
            if now>=zthr: side=-1
            elif now<=-zthr: side=1
        elif mode=='REENTER':
            if prev>=zthr and now<zthr: side=-1
            elif prev<=-zthr and now>-zthr: side=1
        else: # REENTER_STRUCT: require momentum/EMA confirmation
            if prev>=zthr and now<zthr and c.iloc[i]<d.o.iloc[i] and c.iloc[i]<ema20.iloc[i]: side=-1
            elif prev<=-zthr and now>-zthr and c.iloc[i]>d.o.iloc[i] and c.iloc[i]>ema20.iloc[i]: side=1
        if not side: i+=1; continue
        entry=float(d.o.iloc[i+1]); risk=float(atr.iloc[i]);
        if not math.isfinite(risk) or risk<=0: i+=1; continue
        stop=entry-side*risk; exitp=float(d.c.iloc[min(i+1+horizon,len(d)-1)])
        for j in range(i+1,min(i+2+horizon,len(d))):
            # adverse first
            if (side==1 and d.l.iloc[j]<=stop) or (side==-1 and d.h.iloc[j]>=stop): exitp=stop; break
            zj=float(z.iloc[j])
            hit = (target=='Z0' and ((side==1 and zj>=0) or (side==-1 and zj<=0))) or (target=='Z05' and ((side==1 and zj>=-.5) or (side==-1 and zj<=.5)))
            if hit: exitp=float(d.c.iloc[j]); break
        r=side*(exitp-entry)/risk - COST*entry/risk
        rs.append(r); times.append(d.t.iloc[i+1]); i+=2
    return rs,times

allrows=[]
for tf in ['1h','4h']:
 d=fetch(tf)
 for look in [24,48,72,168]:
  for zt in [1.5,2.0,2.5,3.0]:
   for mode in ['DIRECT','REENTER','REENTER_STRUCT']:
    for target in ['Z05','Z0']:
     for hours in [12,24,48]:
      bars=max(1,hours//(1 if tf=='1h' else 4)); rs,ts=run(d,look,zt,mode,target,bars)
      for seg,a,b in [('DISC','2020-01-01','2022-06-30'),('VAL','2022-07-01','2024-06-30'),('FINAL','2024-07-01','2026-09-12')]:
       rr=[r for r,t in zip(rs,ts) if pd.Timestamp(a,tz='UTC')<=t<=pd.Timestamp(b,tz='UTC')+pd.Timedelta(days=1)]
       allrows.append({'tf':tf,'lookback':look,'z_threshold':zt,'mode':mode,'target':target,'hours':hours,'segment':seg,**metrics(rr)})
pd.DataFrame(allrows).to_csv(OUT/'summary.csv',index=False)
json.dump({'strategy':'Strategy 4 BTC Z-score Extreme Reversion v1','research_only':True,'order_placement':False,'cost_rate':COST,'rows':len(allrows),'warning':'Exploratory multiple-comparison sweep. Any candidate must be frozen and independently validated.'},open(OUT/'meta.json','w'),indent=2)
print(json.dumps({'rows':len(allrows),'out':str(OUT),'research_only':True}))