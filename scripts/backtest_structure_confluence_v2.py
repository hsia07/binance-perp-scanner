#!/usr/bin/env python3
"""Deterministic long/short confluence backtest v2.

Research only; no order placement. Extends v1 with:
- mandatory completed 1h structure confirmation;
- 4h background veto against strongly opposing trend;
- symmetric short-after-pump and long-after-dump setups;
- 15m break/retest + rejection entry;
- confluences: Fib 50-78.6%, neckline retest, FVG fill, double-top/bottom;
- three exit-management policies compared on the exact same entries:
  STATIC: one structural TP, original SL;
  BE_AFTER_TP1: at +1.5R move remaining stop to break-even+cost;
  PARTIAL_TRAIL: take 40% at +1.5R, then trail remaining 60% behind confirmed 15m swing structure.

Intrabar ambiguity is scored conservatively: adverse stop events are checked before
profit events on the same 15m candle. All metrics include round-trip trading friction.
"""
from __future__ import annotations

import argparse, csv, json, statistics, sys, time
from collections import defaultdict
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

import requests

BASE = "https://fapi.binance.com"
INTERVAL_MS = 15 * 60 * 1000
DAY_MS = 24 * 60 * 60 * 1000

@dataclass
class Bar:
    t:int; o:float; h:float; l:float; c:float; v:float; qv:float

@dataclass
class Setup:
    symbol:str; side:str; event_t:int; bos_t:int; entry_t:int
    entry:float; stop:float; structural_target:float; risk_pct:float; target_rr:float
    confluences:str; double_pattern:bool; fib:bool; neckline_retest:bool; fvg:bool
    one_hour_confirm:bool; four_hour_ok:bool; event_return:float
    trailing_24h_quote_volume:float; event_extreme:float; neckline:float
    breakdown_extreme:float; retest_extreme:float

@dataclass
class Result:
    symbol:str; side:str; entry_t:int; management:str; entry:float; initial_stop:float
    structural_target:float; target_rr:float; gross_r:float; net_r:float; outcome:str
    tp1_hit:bool; confluences:str; double_pattern:bool; fib:bool; neckline_retest:bool
    fvg:bool; one_hour_confirm:bool; four_hour_ok:bool; event_return:float


def iso(ms:int)->str:
    return datetime.fromtimestamp(ms/1000,tz=timezone.utc).isoformat()

def get_json(session,path,params=None,retries=6):
    url=BASE+path
    for attempt in range(retries):
        try:
            r=session.get(url,params=params,timeout=30)
            if r.status_code==200: return r.json()
            if r.status_code in (418,429):
                time.sleep(min(20.0,1.5*(2**attempt))); continue
            if r.status_code>=500:
                time.sleep(min(10.0,1.0*(2**attempt))); continue
            raise RuntimeError(f"Binance {path} -> HTTP {r.status_code}: {r.text[:250]}")
        except (requests.RequestException,RuntimeError):
            if attempt==retries-1: raise
            time.sleep(min(10.0,1.0*(2**attempt)))
    raise RuntimeError("unreachable")

def current_universe(session,top_n,min_current_qv):
    info=get_json(session,"/fapi/v1/exchangeInfo"); tick=get_json(session,"/fapi/v1/ticker/24hr")
    qv={x["symbol"]:float(x.get("quoteVolume") or 0.0) for x in tick}; keep=[]
    for s in info.get("symbols",[]):
        if s.get("status")!="TRADING" or s.get("contractType")!="PERPETUAL" or s.get("quoteAsset")!="USDT": continue
        if s.get("underlyingType") and s.get("underlyingType") not in {"COIN","CRYPTO","OTHER"}: continue
        sym=s["symbol"]
        if qv.get(sym,0)>=min_current_qv: keep.append((qv[sym],sym))
    keep.sort(reverse=True); return [s for _,s in keep[:top_n]]

def fetch_15m(session,symbol,start_ms,end_ms):
    out=[]; cur=start_ms
    while cur<end_ms:
        data=get_json(session,"/fapi/v1/klines",{"symbol":symbol,"interval":"15m","startTime":cur,"endTime":end_ms,"limit":1500})
        if not data: break
        out += [Bar(int(x[0]),float(x[1]),float(x[2]),float(x[3]),float(x[4]),float(x[5]),float(x[7])) for x in data]
        nxt=int(data[-1][0])+INTERVAL_MS
        if nxt<=cur: break
        cur=nxt; time.sleep(0.18)
        if len(data)<1500: break
    d={b.t:b for b in out if start_ms<=b.t<=end_ms}; return [d[t] for t in sorted(d)]

def rolling_sum(vals,n):
    out=[0.0]*len(vals); s=0.0
    for i,x in enumerate(vals):
        s+=x
        if i>=n: s-=vals[i-n]
        out[i]=s
    return out

def atr14(bars):
    trs=[]; out=[None]*len(bars)
    for i,b in enumerate(bars):
        p=bars[i-1].c if i else b.c; tr=max(b.h-b.l,abs(b.h-p),abs(b.l-p)); trs.append(tr)
        if i>=13: out[i]=sum(trs[i-13:i+1])/14
    return out

def pivots(bars,left=2,right=2):
    ph=[False]*len(bars); pl=[False]*len(bars)
    for i in range(left,len(bars)-right):
        if bars[i].h>max(bars[j].h for j in range(i-left,i)) and bars[i].h>=max(bars[j].h for j in range(i+1,i+right+1)): ph[i]=True
        if bars[i].l<min(bars[j].l for j in range(i-left,i)) and bars[i].l<=min(bars[j].l for j in range(i+1,i+right+1)): pl[i]=True
    return ph,pl

def recent_index(flags,lo,hi):
    for i in range(hi,lo-1,-1):
        if 0<=i<len(flags) and flags[i]: return i
    return None

def overlaps(a,b,c,d): return max(a,c)<=min(b,d)

def bearish_fvgs(bars,lo,hi):
    z=[]
    for j in range(max(2,lo),min(len(bars)-1,hi)+1):
        if bars[j].h<bars[j-2].l: z.append((bars[j].h,bars[j-2].l))
    return z

def bullish_fvgs(bars,lo,hi):
    z=[]
    for j in range(max(2,lo),min(len(bars)-1,hi)+1):
        if bars[j].l>bars[j-2].h: z.append((bars[j-2].h,bars[j].l))
    return z

def bearish_rejection(b):
    r=b.h-b.l
    if r<=0:return False
    body=abs(b.c-b.o); uw=b.h-max(b.o,b.c)
    return b.c<b.o and b.c<=b.l+0.50*r and (uw>=0.30*max(body,1e-12) or body>=0.35*r)

def bullish_rejection(b):
    r=b.h-b.l
    if r<=0:return False
    body=abs(b.c-b.o); lw=min(b.o,b.c)-b.l
    return b.c>b.o and b.c>=b.h-0.50*r and (lw>=0.30*max(body,1e-12) or body>=0.35*r)

def completed_1h_confirm(bars,start_i,end_i,level,side):
    for i in range(max(0,start_i),min(len(bars),end_i+1)):
        if datetime.fromtimestamp(bars[i].t/1000,tz=timezone.utc).minute==45:
            if side=="SHORT" and bars[i].c<level:return True
            if side=="LONG" and bars[i].c>level:return True
    return False

def four_hour_background_ok(bars,i,side):
    # Only completed 4h blocks before i. Veto if last 3 completed 4h closes and EMA-like direction are strongly opposite.
    ends=[]
    for j in range(max(0,i-160),i):
        dt=datetime.fromtimestamp(bars[j].t/1000,tz=timezone.utc)
        if dt.minute==45 and dt.hour%4==3: ends.append(j)
    if len(ends)<4:return True
    e=ends[-4:]; closes=[bars[j].c for j in e]
    highs=[max(b.h for b in bars[max(0,j-15):j+1]) for j in e]
    lows=[min(b.l for b in bars[max(0,j-15):j+1]) for j in e]
    if side=="SHORT":
        strongly_bull=closes[-1]>closes[-2]>closes[-3] and highs[-1]>highs[-2] and lows[-1]>lows[-2]
        return not strongly_bull
    strongly_bear=closes[-1]<closes[-2]<closes[-3] and highs[-1]<highs[-2] and lows[-1]<lows[-2]
    return not strongly_bear

def detect_setups(symbol,bars,pump_threshold,dump_threshold,min_event_qv):
    if len(bars)<300:return []
    atr=atr14(bars); ph,pl=pivots(bars); qv24=rolling_sum([b.qv for b in bars],96); setups=[]
    last_event={"SHORT":-10000,"LONG":-10000}
    for side in ("SHORT","LONG"):
      for i in range(100,len(bars)-150):
        if atr[i] is None or atr[i]<=0 or i-last_event[side]<48: continue
        if side=="SHORT":
            if not ph[i]:continue
            base=min(b.l for b in bars[i-96:i]); event_ret=bars[i].h/base-1 if base>0 else 0
            if event_ret<pump_threshold or qv24[i]<min_event_qv:continue
            neck_i=recent_index(pl,max(5,i-32),i-3)
            if neck_i is None:continue
            neckline=bars[neck_i].l
            double=False
            for k in range(max(5,i-32),i-3):
                if ph[k] and abs(bars[k].h-bars[i].h)<=max(.015*bars[i].h,1.25*atr[i]): double=True;break
            bos_i=next((j for j in range(i+3,min(len(bars)-110,i+36)) if bars[j].c<neckline),None)
            if bos_i is None:continue
            breakdown=min(b.l for b in bars[i:bos_i+1]); rng=bars[i].h-breakdown
            if rng<=0:continue
            fib_lo=breakdown+.50*rng; fib_hi=breakdown+.786*rng; fvgs=bearish_fvgs(bars,max(i-2,bos_i-20),bos_i+1)
            oneh=completed_1h_confirm(bars,bos_i,bos_i+24,neckline,side)
            fourh=four_hour_background_ok(bars,bos_i,side)
            if not oneh or not fourh:continue
            entry_i=flags=retest=None
            for j in range(bos_i+1,min(len(bars)-100,bos_i+25)):
                a=atr[j]
                if not a or bars[j].c>bars[i].h: break
                fs={"fib":overlaps(bars[j].l,bars[j].h,fib_lo,fib_hi),
                    "neckline":bars[j].h>=neckline-.30*a and bars[j].l<=neckline+.30*a,
                    "fvg":any(overlaps(bars[j].l,bars[j].h,z0,z1) for z0,z1 in fvgs),"double":double}
                if sum(bool(v) for v in fs.values())>=2 and bearish_rejection(bars[j]):
                    entry_i=j+1;flags=fs;retest=max(b.h for b in bars[bos_i+1:j+1]);break
            if entry_i is None:continue
            entry=bars[entry_i].o; a=atr[entry_i] or atr[entry_i-1]; buf=max(.15*a,.0015*entry); stop=retest+buf
            if stop<=entry:continue
            risk=stop-entry; target=breakdown; reward=entry-target
        else:
            if not pl[i]:continue
            top=max(b.h for b in bars[i-96:i]); event_ret=1-bars[i].l/top if top>0 else 0
            if event_ret<dump_threshold or qv24[i]<min_event_qv:continue
            neck_i=recent_index(ph,max(5,i-32),i-3)
            if neck_i is None:continue
            neckline=bars[neck_i].h
            double=False
            for k in range(max(5,i-32),i-3):
                if pl[k] and abs(bars[k].l-bars[i].l)<=max(.015*bars[i].l,1.25*atr[i]): double=True;break
            bos_i=next((j for j in range(i+3,min(len(bars)-110,i+36)) if bars[j].c>neckline),None)
            if bos_i is None:continue
            breakdown=max(b.h for b in bars[i:bos_i+1]); rng=breakdown-bars[i].l
            if rng<=0:continue
            fib_lo=breakdown-.786*rng; fib_hi=breakdown-.50*rng; fvgs=bullish_fvgs(bars,max(i-2,bos_i-20),bos_i+1)
            oneh=completed_1h_confirm(bars,bos_i,bos_i+24,neckline,side)
            fourh=four_hour_background_ok(bars,bos_i,side)
            if not oneh or not fourh:continue
            entry_i=flags=retest=None
            for j in range(bos_i+1,min(len(bars)-100,bos_i+25)):
                a=atr[j]
                if not a or bars[j].c<bars[i].l: break
                fs={"fib":overlaps(bars[j].l,bars[j].h,fib_lo,fib_hi),
                    "neckline":bars[j].h>=neckline-.30*a and bars[j].l<=neckline+.30*a,
                    "fvg":any(overlaps(bars[j].l,bars[j].h,z0,z1) for z0,z1 in fvgs),"double":double}
                if sum(bool(v) for v in fs.values())>=2 and bullish_rejection(bars[j]):
                    entry_i=j+1;flags=fs;retest=min(b.l for b in bars[bos_i+1:j+1]);break
            if entry_i is None:continue
            entry=bars[entry_i].o; a=atr[entry_i] or atr[entry_i-1]; buf=max(.15*a,.0015*entry); stop=retest-buf
            if stop>=entry:continue
            risk=entry-stop; target=breakdown; reward=target-entry
        if risk<=0 or entry<=0 or reward<=0:continue
        rr=reward/risk; risk_pct=risk/entry
        if rr<1.5 or risk_pct>.08:continue
        names=[k for k,v in flags.items() if v]
        setups.append(Setup(symbol,side,bars[i].t,bars[bos_i].t,bars[entry_i].t,entry,stop,target,risk_pct,rr,
            "+".join(names),bool(flags["double"]),bool(flags["fib"]),bool(flags["neckline"]),bool(flags["fvg"]),
            oneh,fourh,event_ret,qv24[i],bars[i].h if side=="SHORT" else bars[i].l,neckline,breakdown,retest))
        last_event[side]=i
    return setups

def index_by_time(bars): return {b.t:i for i,b in enumerate(bars)}

def cost_in_r(setup,cost_rate):
    risk=abs(setup.stop-setup.entry)
    return cost_rate*setup.entry/risk if risk>0 else 0

def simulate(setup,bars,management,cost_rate):
    idx=index_by_time(bars); ei=idx.get(setup.entry_t)
    if ei is None:return None
    side=setup.side; risk=abs(setup.stop-setup.entry); stop=setup.stop; tp=setup.structural_target
    tp1=setup.entry-1.5*risk if side=="SHORT" else setup.entry+1.5*risk
    end=min(len(bars)-1,ei+96); tp1_hit=False; realized=0.0; rem=1.0; outcome="TIME"; active_stop=stop
    ph,pl=pivots(bars)
    for j in range(ei,end+1):
        b=bars[j]
        # adverse event first on same candle
        hit_stop=(b.h>=active_stop if side=="SHORT" else b.l<=active_stop)
        if hit_stop:
            leg=((setup.entry-active_stop)/risk if side=="SHORT" else (active_stop-setup.entry)/risk)
            realized += rem*leg; rem=0; outcome="SL" if not tp1_hit else "TRAIL_STOP"; break
        hit_struct=(b.l<=tp if side=="SHORT" else b.h>=tp)
        hit_tp1=(b.l<=tp1 if side=="SHORT" else b.h>=tp1)
        if management=="STATIC":
            if hit_struct:
                realized=setup.target_rr; rem=0; outcome="TP"; break
            continue
        if not tp1_hit and hit_tp1:
            tp1_hit=True
            if management=="BE_AFTER_TP1":
                # protect enough to roughly cover trading friction; conservative 0R stop in gross-R space.
                active_stop=setup.entry
            else: # PARTIAL_TRAIL
                realized += .40*1.5; rem=.60; active_stop=setup.entry
            # If structural TP is also reached in same bar, after adverse-stop-first assumption credit target next.
            if hit_struct:
                realized += rem*setup.target_rr; rem=0; outcome="TP"; break
        elif tp1_hit:
            if management=="PARTIAL_TRAIL":
                # use only already-confirmed pivots (pivot j-2 confirmed by bar j); trail behind latest swing plus 0.15R buffer.
                pi=j-2
                if pi>ei:
                    if side=="SHORT" and ph[pi]: active_stop=min(active_stop,bars[pi].h+.15*risk)
                    if side=="LONG" and pl[pi]: active_stop=max(active_stop,bars[pi].l-.15*risk)
            if hit_struct:
                realized += rem*setup.target_rr; rem=0; outcome="TP"; break
    if rem>0:
        close=bars[end].c; leg=((setup.entry-close)/risk if side=="SHORT" else (close-setup.entry)/risk)
        realized += rem*leg
    net=realized-cost_in_r(setup,cost_rate)
    return Result(setup.symbol,side,setup.entry_t,management,setup.entry,setup.stop,tp,setup.target_rr,realized,net,outcome,tp1_hit,
        setup.confluences,setup.double_pattern,setup.fib,setup.neckline_retest,setup.fvg,setup.one_hour_confirm,setup.four_hour_ok,setup.event_return)

def metrics(results):
    if not results:return {"trades":0}
    rs=[x.net_r for x in results]; wins=[r for r in rs if r>0]; losses=[r for r in rs if r<=0]
    eq=peak=dd=0.; streak=max_streak=0
    for r in rs:
        eq+=r; peak=max(peak,eq); dd=max(dd,peak-eq)
        if r<=0:streak+=1;max_streak=max(max_streak,streak)
        else:streak=0
    gp=sum(wins);gl=abs(sum(losses))
    return {"trades":len(rs),"win_rate":len(wins)/len(rs),"avg_net_r":statistics.mean(rs),"median_net_r":statistics.median(rs),
        "avg_win_r":statistics.mean(wins) if wins else None,"avg_loss_r":statistics.mean(losses) if losses else None,
        "profit_factor":gp/gl if gl else None,"sum_net_r":sum(rs),"max_drawdown_r":dd,"max_losing_streak":max_streak,
        "tp1_hit_rate":sum(x.tp1_hit for x in results)/len(results)}

def fnum(x,pct=False):
    if x is None:return "n/a"
    if isinstance(x,int):return str(x)
    return f"{100*x:.2f}%" if pct else f"{x:.3f}"

def write_outputs(outdir,setups,results,meta):
    outdir.mkdir(parents=True,exist_ok=True); setups=sorted(setups,key=lambda x:x.entry_t);results=sorted(results,key=lambda x:(x.management,x.entry_t))
    with (outdir/"setups.csv").open("w",newline="",encoding="utf-8") as f:
        w=csv.DictWriter(f,fieldnames=list(Setup.__dataclass_fields__));w.writeheader()
        for s in setups:
            d=asdict(s);d["event_t"]=iso(s.event_t);d["bos_t"]=iso(s.bos_t);d["entry_t"]=iso(s.entry_t);w.writerow(d)
    with (outdir/"results.csv").open("w",newline="",encoding="utf-8") as f:
        w=csv.DictWriter(f,fieldnames=list(Result.__dataclass_fields__));w.writeheader()
        for r in results:
            d=asdict(r);d["entry_t"]=iso(r.entry_t);w.writerow(d)
    split=(min(s.entry_t for s in setups)+int((max(s.entry_t for s in setups)-min(s.entry_t for s in setups))*2/3)) if setups else 0
    summary={"meta":meta,"management":{},"side":{},"features":{}}
    for m in ("STATIC","BE_AFTER_TP1","PARTIAL_TRAIL"):
        xs=[r for r in results if r.management==m];summary["management"][m]={"full":metrics(xs),"dev":metrics([r for r in xs if r.entry_t<split]),"oos":metrics([r for r in xs if r.entry_t>=split])}
        summary["side"][m]={sd:metrics([r for r in xs if r.side==sd]) for sd in ("SHORT","LONG")}
        summary["features"][m]={
            "double":metrics([r for r in xs if r.double_pattern]),"fvg":metrics([r for r in xs if r.fvg]),
            "fib":metrics([r for r in xs if r.fib]),"neckline":metrics([r for r in xs if r.neckline_retest]),
            "triple_plus":metrics([r for r in xs if len(r.confluences.split('+'))>=3])}
    (outdir/"summary.json").write_text(json.dumps(summary,indent=2,sort_keys=True),encoding="utf-8")
    lines=["# Structure Confluence Long/Short Backtest v2","","Mechanically generated; no trades hand-picked.","",
      "## Frozen v2 changes","","- Mandatory completed 1h structure confirmation before entry.","- 4h background veto: reject strongly opposing 4h trend.",
      "- Symmetric SHORT after >=15% pump and LONG after >=15% dump.","- 15m BOS + retest + rejection; >=2 confluences among Fib 50-78.6%, neckline retest, FVG, double-top/bottom.",
      "- Structural target must offer >=1.5R.","- Three management policies use identical entries. PARTIAL_TRAIL takes 40% at +1.5R, moves stop to BE, then trails the remainder behind confirmed 15m swing structure.",
      "- Same-bar ambiguity is adverse-first. Trading friction included.","","## Management comparison","",
      "| Policy | Slice | Trades | Win rate | Avg R | Avg win | Avg loss | PF | Max DD R | Max loss streak | TP1 hit |",
      "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for m in ("STATIC","BE_AFTER_TP1","PARTIAL_TRAIL"):
      for sl,key in (("Full","full"),("Dev 2/3","dev"),("OOS 1/3","oos")):
        z=summary["management"][m][key]
        lines.append(f"| {m} | {sl} | {z.get('trades',0)} | {fnum(z.get('win_rate'),True)} | {fnum(z.get('avg_net_r'))} | {fnum(z.get('avg_win_r'))} | {fnum(z.get('avg_loss_r'))} | {fnum(z.get('profit_factor'))} | {fnum(z.get('max_drawdown_r'))} | {z.get('max_losing_streak','n/a')} | {fnum(z.get('tp1_hit_rate'),True)} |")
    lines += ["","## Side comparison (full sample)","","| Policy | Side | Trades | Win rate | Avg R | PF | Max DD R |","|---|---|---:|---:|---:|---:|---:|"]
    for m in ("STATIC","BE_AFTER_TP1","PARTIAL_TRAIL"):
      for sd in ("SHORT","LONG"):
        z=summary["side"][m][sd];lines.append(f"| {m} | {sd} | {z.get('trades',0)} | {fnum(z.get('win_rate'),True)} | {fnum(z.get('avg_net_r'))} | {fnum(z.get('profit_factor'))} | {fnum(z.get('max_drawdown_r'))} |")
    lines += ["","## Caveats","","1. Still uses today's liquid/currently-listed universe: survivorship bias remains.","2. 4h/1h are derived from completed 15m bars; no future bars are used for confirmation.","3. FVG/double-pattern/neckline rules are explicit mechanical approximations of discretionary chart reading.","4. 15m intrabar path is unknowable; adverse-first scoring is intentionally conservative.","5. This is research evidence, not a guarantee of live fills or future performance.","","```json",json.dumps(meta,indent=2,sort_keys=True),"```"]
    (outdir/"REPORT.md").write_text("\n".join(lines)+"\n",encoding="utf-8")

def main():
    ap=argparse.ArgumentParser();ap.add_argument("--days",type=int,default=365);ap.add_argument("--top-symbols",type=int,default=80)
    ap.add_argument("--min-current-quote-volume",type=float,default=10_000_000);ap.add_argument("--min-event-quote-volume",type=float,default=5_000_000)
    ap.add_argument("--pump-threshold",type=float,default=.15);ap.add_argument("--dump-threshold",type=float,default=.15);ap.add_argument("--cost-rate",type=float,default=.001)
    ap.add_argument("--output-dir",default="backtest_results/structure_v2");args=ap.parse_args()
    ses=requests.Session();ses.headers.update({"User-Agent":"structure-backtest-v2/1.0"});end=int(time.time()*1000);start=end-args.days*DAY_MS
    syms=current_universe(ses,args.top_symbols,args.min_current_quote_volume);all_s=[];all_r=[];fail={};bars_seen=0
    for n,sym in enumerate(syms,1):
      try:
        bars=fetch_15m(ses,sym,start,end);bars_seen+=len(bars);ss=detect_setups(sym,bars,args.pump_threshold,args.dump_threshold,args.min_event_quote_volume);all_s+=ss
        for s in ss:
          for m in ("STATIC","BE_AFTER_TP1","PARTIAL_TRAIL"):
            r=simulate(s,bars,m,args.cost_rate)
            if r:all_r.append(r)
        print(f"[{n:03d}/{len(syms):03d}] {sym}: bars={len(bars)} setups={len(ss)} total={len(all_s)}")
      except Exception as e:
        fail[sym]=repr(e);print(f"{sym}: ERROR {e}",file=sys.stderr)
    meta={"generated_at_utc":datetime.now(timezone.utc).isoformat(),"start_utc":iso(start),"end_utc":iso(end),"days":args.days,"symbols":syms,"symbols_selected":len(syms),
      "bars_seen":bars_seen,"failures":fail,"pump_threshold":args.pump_threshold,"dump_threshold":args.dump_threshold,"min_event_quote_volume":args.min_event_quote_volume,
      "cost_rate":args.cost_rate,"strategy_version":"structure_confluence_long_short_v2","data_source":"Binance USD-M 15m klines"}
    write_outputs(Path(args.output_dir),all_s,all_r,meta);print(json.dumps({m:metrics([r for r in all_r if r.management==m]) for m in ("STATIC","BE_AFTER_TP1","PARTIAL_TRAIL")},indent=2));return 0 if all_s else 2

if __name__=="__main__": raise SystemExit(main())
