#!/usr/bin/env python3
"""Build Universal Factor Zoo v14 neutral point-in-time factor panel v1.

Research/data construction only. No future outcomes, no strategy ranking, no
orders. The panel ends before 2025-09-01 and therefore does not download or read
the locked Final Holdout beginning 2025-09-13.

The universe is reconstructed from Binance Vision historical USD-M archive
membership, then filtered at each 6h anchor using only trailing bars/liquidity.
Raw bars are streamed month by month and never written to the artifact.
"""
from __future__ import annotations

import bisect
import csv
import gzip
import io
import json
import math
import statistics
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

SPEC_PATH = Path("research_specs/universal_factor_zoo_v14_neutral_panel_v1.json")
OUT = Path("backtest_results/universal_factor_zoo_v14_neutral_panel_v1")
S3 = "https://s3-ap-northeast-1.amazonaws.com/data.binance.vision"
DATA_BASE = "https://data.binance.vision/data/futures/um/monthly/klines"
ROOT = "data/futures/um/monthly/klines/"
NS = {"s3": "http://s3.amazonaws.com/doc/2006-03-01/"}
UA = "universal-factor-zoo-v14-neutral-panel-v1/1.0"
HOUR_MS = 3600 * 1000
DAY_MS = 24 * HOUR_MS
START_MS = int(datetime(2023, 9, 13, tzinfo=timezone.utc).timestamp() * 1000)
END_MS = int(datetime(2025, 9, 1, tzinfo=timezone.utc).timestamp() * 1000)
MONTH_START = "2023-09"
MONTH_END = "2025-08"


class Bar:
    __slots__ = ("t", "o", "h", "l", "c", "qv")
    def __init__(self, t, o, h, l, c, qv):
        self.t = int(t); self.o = float(o); self.h = float(h); self.l = float(l); self.c = float(c); self.qv = float(qv)


def safe_mean(xs):
    xs = [x for x in xs if x is not None and math.isfinite(x)]
    return statistics.mean(xs) if xs else None


def safe_median(xs):
    xs = [x for x in xs if x is not None and math.isfinite(x)]
    return statistics.median(xs) if xs else None


def safe_stdev(xs):
    xs = [x for x in xs if x is not None and math.isfinite(x)]
    return statistics.stdev(xs) if len(xs) >= 2 else None


def month_keys():
    y, m = 2023, 9
    while (y, m) <= (2025, 8):
        yield f"{y:04d}-{m:02d}"
        m += 1
        if m == 13: y += 1; m = 1


def stable_perp(sym):
    return "_" not in sym and (sym.endswith("USDT") or sym.endswith("USDC") or sym.endswith("BUSD"))


def http_get(url, retries=7):
    err = None
    for attempt in range(retries):
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            err = e
            if e.code == 404: return None
            if e.code < 500 and e.code not in (408, 429): raise
        except (urllib.error.URLError, TimeoutError) as e:
            err = e
        if attempt == retries - 1: break
        time.sleep(min(12.0, 0.5 * (2 ** attempt)))
    raise RuntimeError(f"GET failed after retries: {url}: {err!r}")


def s3_pages(prefix, delimiter="/"):
    token = None
    while True:
        q = {"list-type":"2", "max-keys":"1000", "prefix":prefix, "delimiter":delimiter}
        if token: q["continuation-token"] = token
        raw = http_get(S3 + "?" + urllib.parse.urlencode(q))
        root = ET.fromstring(raw)
        yield root
        if root.findtext("s3:IsTruncated", "false", NS) != "true": break
        token = root.findtext("s3:NextContinuationToken", None, NS)
        if not token: break


def list_symbol_prefixes():
    out=[]
    for root in s3_pages(ROOT):
        out += [e.text or "" for e in root.findall("s3:CommonPrefixes/s3:Prefix", NS)]
    syms=sorted({p.rstrip("/").split("/")[-1] for p in out})
    return [s for s in syms if stable_perp(s)]


def list_1h_months(sym):
    pref=f"{ROOT}{sym}/1h/"
    months=set()
    for root in s3_pages(pref, delimiter=""):
        for c in root.findall("s3:Contents", NS):
            k=c.findtext("s3:Key", "", NS)
            if k.endswith(".CHECKSUM") or not k.endswith(".zip"): continue
            fn=k.rsplit("/",1)[-1]
            marker=f"{sym}-1h-"
            if not fn.startswith(marker): continue
            ym=fn[len(marker):len(marker)+7]
            if MONTH_START <= ym <= MONTH_END: months.add(ym)
    return sym, months


def build_availability():
    syms=list_symbol_prefixes()
    by_month=defaultdict(set); errors=[]
    with ThreadPoolExecutor(max_workers=24) as ex:
        futs={ex.submit(list_1h_months,s):s for s in syms}
        for n,fut in enumerate(as_completed(futs),1):
            s=futs[fut]
            try:
                sym,months=fut.result()
                for m in months: by_month[m].add(sym)
            except Exception as e:
                errors.append({"symbol":s,"error":repr(e)})
            if n%100==0: print(f"availability {n}/{len(syms)}",flush=True)
    return syms, by_month, errors


def download_month(sym, ym):
    fn=f"{sym}-1h-{ym}.zip"
    url=f"{DATA_BASE}/{sym}/1h/{fn}"
    raw=http_get(url)
    if raw is None: return sym, ym, [], {"symbol":sym,"month":ym,"status":404,"bytes":0}
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        members=zf.namelist()
        if len(members)!=1: raise RuntimeError(f"unexpected members {url}: {members}")
        text=zf.read(members[0]).decode("utf-8")
    rr=list(csv.reader(io.StringIO(text)))
    if rr and rr[0] and not rr[0][0].replace(".","",1).isdigit(): rr=rr[1:]
    bars=[]
    for x in rr:
        if len(x)<8: continue
        try:
            t=int(float(x[0]))
            if t>=END_MS: continue
            bars.append(Bar(t,x[1],x[2],x[3],x[4],x[7]))
        except (ValueError,TypeError): continue
    return sym,ym,bars,{"symbol":sym,"month":ym,"status":200,"bytes":len(raw),"rows":len(bars)}


def anchors_for_month(ym):
    y,m=map(int,ym.split("-"))
    a=datetime(y,m,1,tzinfo=timezone.utc)
    if m==12: b=datetime(y+1,1,1,tzinfo=timezone.utc)
    else: b=datetime(y,m+1,1,tzinfo=timezone.utc)
    cur=max(a,datetime.fromtimestamp(START_MS/1000,tz=timezone.utc))
    # snap upward to next 6h UTC boundary
    h=((cur.hour+5)//6)*6
    if h>=24:
        cur=datetime(cur.year,cur.month,cur.day,tzinfo=timezone.utc)+timedelta(days=1)
    else:
        cur=datetime(cur.year,cur.month,cur.day,h,tzinfo=timezone.utc)
    end=min(b,datetime.fromtimestamp(END_MS/1000,tz=timezone.utc))
    while cur<end:
        if cur.hour in (0,6,12,18): yield int(cur.timestamp()*1000)
        cur+=timedelta(hours=6)


def window(bars,times,anchor,hours):
    lo=anchor-hours*HOUR_MS
    a=bisect.bisect_left(times,lo); b=bisect.bisect_left(times,anchor)
    return bars[a:b]


def exact_close_before(bars_by_t,anchor,hours_ago=0):
    # Latest completed 1h bar before anchor has open time anchor-1h.
    t=anchor-(hours_ago+1)*HOUR_MS
    b=bars_by_t.get(t)
    return b.c if b else None


def ret_feature(bars_by_t,anchor,hours):
    now=exact_close_before(bars_by_t,anchor,0)
    old=exact_close_before(bars_by_t,anchor,hours)
    if now is None or old is None or old<=0: return None
    return now/old-1.0


def true_range(cur,prev_close):
    return max(cur.h-cur.l,abs(cur.h-prev_close),abs(cur.l-prev_close))


def atr14_pct(bars_by_t,anchor):
    vals=[]
    for ago in range(13,-1,-1):
        t=anchor-(ago+1)*HOUR_MS
        p=t-HOUR_MS
        b=bars_by_t.get(t); pb=bars_by_t.get(p)
        if b is None or pb is None: return None
        vals.append(true_range(b,pb.c))
    last=bars_by_t.get(anchor-HOUR_MS)
    if not last or last.c<=0: return None
    return (sum(vals)/len(vals))/last.c


def daily_liquidity(bars,anchor):
    ad=datetime.fromtimestamp(anchor/1000,tz=timezone.utc).date()
    sums=[]
    for days_ago in range(1,8):
        d=ad-timedelta(days=days_ago)
        lo=int(datetime(d.year,d.month,d.day,tzinfo=timezone.utc).timestamp()*1000)
        hi=lo+DAY_MS
        xs=[b for b in bars if lo<=b.t<hi]
        # A completed day must be nearly complete; otherwise keep missing explicit.
        if len(xs)<23: return None
        sums.append(sum(b.qv for b in xs))
    return statistics.median(sums) if len(sums)==7 else None


def primitive_row(sym,bars,anchor):
    times=[b.t for b in bars]
    w7=window(bars,times,anchor,168)
    if len(w7)<160: return None
    if not w7 or w7[0].t>anchor-168*HOUR_MS+HOUR_MS: return None
    liq=daily_liquidity(bars,anchor)
    if liq is None: return None
    by_t={b.t:b for b in w7}
    last=by_t.get(anchor-HOUR_MS)
    if last is None or last.c<=0: return None

    def ww(h): return window(bars,times,anchor,h)
    def range_ret(xs):
        if not xs: return None
        lo=min(x.l for x in xs); hi=max(x.h for x in xs)
        return hi/lo-1.0 if lo>0 else None
    def dist_high(xs):
        if not xs: return None
        hi=max(x.h for x in xs); return last.c/hi-1.0 if hi>0 else None
    def dist_low(xs):
        if not xs: return None
        lo=min(x.l for x in xs); return last.c/lo-1.0 if lo>0 else None
    def qv(h): return sum(x.qv for x in ww(h))
    def rv(h):
        xs=ww(h); rets=[]
        for a,b in zip(xs,xs[1:]):
            if a.c>0 and b.c>0: rets.append(math.log(b.c/a.c))
        sd=safe_stdev(rets)
        return sd*math.sqrt(24) if sd is not None else None

    q6=qv(6); q24=qv(24); q7=qv(168)
    return {
      "anchor_t":anchor,"symbol":sym,"median_daily_quotevol_7d":liq,
      "ret_1h":ret_feature(by_t,anchor,1),"ret_6h":ret_feature(by_t,anchor,6),"ret_24h":ret_feature(by_t,anchor,24),
      "ret_72h":ret_feature(by_t,anchor,72),"ret_7d":ret_feature(by_t,anchor,168),
      "realized_vol_24h":rv(24),"realized_vol_7d":rv(168),
      "range_24h":range_ret(ww(24)),"range_7d":range_ret(ww(168)),
      "distance_to_24h_high":dist_high(ww(24)),"distance_to_24h_low":dist_low(ww(24)),
      "distance_to_7d_high":dist_high(ww(168)),"distance_to_7d_low":dist_low(ww(168)),
      "atr14_1h_pct":atr14_pct(by_t,anchor),"quotevol_6h":q6,"quotevol_24h":q24,"quotevol_7d":q7,
      "quotevol_6h_vs_7d_mean6h":(q6/(q7/28.0)) if q7>0 else None,
      "trailing_7d_bar_count":len(w7),
    }


def percentile_ranks(rows,key):
    pairs=[(float(r[key]),idx) for idx,r in enumerate(rows) if r.get(key) is not None and math.isfinite(float(r[key]))]
    pairs.sort()
    out=[None]*len(rows)
    n=len(pairs)
    if n==1: out[pairs[0][1]]=0.5; return out
    j=0
    while j<n:
        k=j+1
        while k<n and pairs[k][0]==pairs[j][0]: k+=1
        rank=((j+k-1)/2)/(n-1)
        for z in range(j,k): out[pairs[z][1]]=rank
        j=k
    return out


def panelize(candidates,anchor,btc_row):
    # First apply preregistered causal liquidity floor and top-300 cap.
    eligible=[r for r in candidates if r["median_daily_quotevol_7d"]>=1_000_000]
    eligible.sort(key=lambda r:r["median_daily_quotevol_7d"],reverse=True)
    selected=eligible[:300]
    eligible_n=len(eligible); selected_n=len(selected)
    if not selected: return [],eligible_n,selected_n

    mappings={
      "liquidity_percentile":"median_daily_quotevol_7d",
      "ret_6h_percentile":"ret_6h",
      "ret_24h_percentile":"ret_24h",
      "ret_7d_percentile":"ret_7d",
      "rv_24h_percentile":"realized_vol_24h",
      "volume_impulse_percentile":"quotevol_6h_vs_7d_mean6h",
    }
    ranks={out:percentile_ranks(selected,src) for out,src in mappings.items()}
    r24=[r.get("ret_24h") for r in selected if r.get("ret_24h") is not None]
    r7=[r.get("ret_7d") for r in selected if r.get("ret_7d") is not None]
    market={
      "eligible_universe_n":eligible_n,"selected_universe_n":selected_n,
      "breadth_24h_positive":sum(x>0 for x in r24)/len(r24) if r24 else None,
      "breadth_24h_gt3pct":sum(x>.03 for x in r24)/len(r24) if r24 else None,
      "breadth_7d_positive":sum(x>0 for x in r7)/len(r7) if r7 else None,
      "median_ret_24h":safe_median(r24),"median_ret_7d":safe_median(r7),"dispersion_ret_24h":safe_stdev(r24),
      "btc_ret_6h":btc_row.get("ret_6h") if btc_row else None,
      "btc_ret_24h":btc_row.get("ret_24h") if btc_row else None,
      "btc_ret_7d":btc_row.get("ret_7d") if btc_row else None,
      "btc_realized_vol_24h":btc_row.get("realized_vol_24h") if btc_row else None,
      "btc_range_7d":btc_row.get("range_7d") if btc_row else None,
    }
    for idx,r in enumerate(selected):
        r.update({k:v[idx] for k,v in ranks.items()}); r.update(market)
    return selected,eligible_n,selected_n


def main():
    spec=json.loads(SPEC_PATH.read_text(encoding="utf-8"))
    OUT.mkdir(parents=True,exist_ok=True)
    stable_syms,by_month,availability_errors=build_availability()
    if availability_errors:
        raise RuntimeError(f"availability errors: {availability_errors[:5]}")

    fields=[
      "anchor_t","symbol","median_daily_quotevol_7d","ret_1h","ret_6h","ret_24h","ret_72h","ret_7d",
      "realized_vol_24h","realized_vol_7d","range_24h","range_7d","distance_to_24h_high","distance_to_24h_low",
      "distance_to_7d_high","distance_to_7d_low","atr14_1h_pct","quotevol_6h","quotevol_24h","quotevol_7d",
      "quotevol_6h_vs_7d_mean6h","trailing_7d_bar_count","liquidity_percentile","ret_6h_percentile","ret_24h_percentile",
      "ret_7d_percentile","rv_24h_percentile","volume_impulse_percentile","eligible_universe_n","selected_universe_n",
      "breadth_24h_positive","breadth_24h_gt3pct","breadth_7d_positive","median_ret_24h","median_ret_7d","dispersion_ret_24h",
      "btc_ret_6h","btc_ret_24h","btc_ret_7d","btc_realized_vol_24h","btc_range_7d"
    ]
    panel_path=OUT/"neutral_factor_panel.csv.gz"
    pfh=gzip.open(panel_path,"wt",newline="",encoding="utf-8")
    writer=csv.DictWriter(pfh,fieldnames=fields); writer.writeheader()

    tails={}; diag=[]; archive_manifest=[]; missing=Counter(); included_symbols=Counter(); errors=[]
    total_rows=0; anchor_total=0; anchor_with_rows=0
    months=list(month_keys())
    for mi,ym in enumerate(months,1):
        active=sorted(by_month.get(ym,set()))
        month_data={}
        with ThreadPoolExecutor(max_workers=24) as ex:
            futs={ex.submit(download_month,s,ym):s for s in active}
            for fut in as_completed(futs):
                s=futs[fut]
                try:
                    sym,_,bars,meta=fut.result(); month_data[sym]=bars; archive_manifest.append(meta)
                except Exception as e:
                    errors.append({"month":ym,"symbol":s,"error":repr(e)})
        if errors:
            print(f"month {ym}: transport errors={len(errors)}",flush=True)
            break

        combined={}
        for s in active:
            prev=tails.get(s,[]); cur=month_data.get(s,[])
            dd={b.t:b for b in prev+cur}; combined[s]=[dd[t] for t in sorted(dd)]

        m_anchors=list(anchors_for_month(ym))
        month_rows=0; eligs=[]; sels=[]
        for anchor in m_anchors:
            anchor_total+=1
            candidates=[]; btc=None
            for s,bars in combined.items():
                r=primitive_row(s,bars,anchor)
                if r is None: continue
                candidates.append(r)
                if s=="BTCUSDT": btc=dict(r)
            selected,en,sn=panelize(candidates,anchor,btc)
            eligs.append(en); sels.append(sn)
            if selected: anchor_with_rows+=1
            for r in selected:
                for k in fields:
                    if r.get(k) is None: missing[k]+=1
                writer.writerow({k:r.get(k) for k in fields})
                included_symbols[r["symbol"]]+=1
            month_rows+=len(selected); total_rows+=len(selected)

        # Keep only ~8d causal tail for the following month.
        month_end=(max((b.t for bars in month_data.values() for b in bars),default=None))
        new_tails={}
        if month_end is not None:
            cutoff=month_end-8*DAY_MS
            for s,bars in combined.items():
                tt=[b for b in bars if b.t>=cutoff]
                if tt: new_tails[s]=tt
        tails=new_tails
        diag.append({
          "month":ym,"archive_symbols":len(active),"anchors":len(m_anchors),"panel_rows":month_rows,
          "eligible_n_median":safe_median(eligs),"selected_n_median":safe_median(sels),"selected_n_min":min(sels) if sels else None,"selected_n_max":max(sels) if sels else None,
        })
        print(f"[{mi:02d}/{len(months)}] {ym}: archive={len(active)} anchors={len(m_anchors)} rows={month_rows} total={total_rows}",flush=True)
    pfh.close()

    if errors:
        raise RuntimeError(f"archive download errors: {errors[:10]}")

    with (OUT/"monthly_diagnostics.csv").open("w",newline="",encoding="utf-8") as fh:
        df=list(diag[0].keys()) if diag else ["month"]
        w=csv.DictWriter(fh,fieldnames=df); w.writeheader(); w.writerows(diag)
    (OUT/"archive_manifest.json").write_text(json.dumps(archive_manifest,indent=2,sort_keys=True),encoding="utf-8")

    # A contract absent by Aug-2025 but represented earlier is evidence that the panel
    # is not restricted to today's/surviving universe.
    aug=set(by_month.get("2025-08",set()))
    historical_in_panel=set(included_symbols)-aug
    total_cells=max(1,total_rows*len(fields))
    summary={
      "version":spec["version"],"research_only":True,"selection_performed":False,"future_outcomes_computed":False,
      "final_holdout_read":False,"panel_start_utc":spec["development_start_utc"],"panel_end_utc_exclusive":spec["panel_end_utc_exclusive"],
      "stable_symbol_prefixes_inspected":len(stable_syms),"archive_symbol_month_downloads":sum(1 for x in archive_manifest if x.get("status")==200),
      "archive_download_bytes":sum(int(x.get("bytes",0) or 0) for x in archive_manifest),"anchors_total":anchor_total,"anchors_with_rows":anchor_with_rows,
      "panel_rows":total_rows,"unique_symbols_in_panel":len(included_symbols),"historical_panel_symbols_absent_2025_08":len(historical_in_panel),
      "historical_absent_examples":sorted(historical_in_panel)[:30],"missing_cells":sum(missing.values()),"missing_cell_fraction":sum(missing.values())/total_cells,
      "missing_by_column":dict(missing),"monthly_diagnostics":diag,"anti_overfit":spec["anti_overfit"]
    }
    (OUT/"summary.json").write_text(json.dumps(summary,indent=2,sort_keys=True),encoding="utf-8")
    report=[
      "# Universal Factor Zoo v14 — Neutral Factor Panel v1","",
      "Feature/membership construction only. No future labels or strategy ranking were computed.","",
      f"- 6h anchors: **{anchor_total}**",f"- Panel rows: **{total_rows:,}**",f"- Unique historical symbols represented: **{len(included_symbols)}**",
      f"- Historical represented symbols absent by 2025-08: **{len(historical_in_panel)}**",f"- Missing-cell fraction: **{summary['missing_cell_fraction']:.6f}**",
      f"- Final Holdout read: **False**","",
      "This panel is a frozen point-in-time factor substrate, not evidence of trading edge."
    ]
    (OUT/"REPORT.md").write_text("\n".join(report)+"\n",encoding="utf-8")
    print(json.dumps(summary,indent=2,sort_keys=True),flush=True)
    if anchor_with_rows < int(.98*anchor_total) or total_rows<=0:
        raise SystemExit(2)

if __name__=="__main__": main()
