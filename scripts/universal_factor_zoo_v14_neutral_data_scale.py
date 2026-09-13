#!/usr/bin/env python3
"""Estimate neutral v14 historical 15m archive scale from Binance Vision S3 metadata.

No strategy outcomes are computed. No Final Holdout files are listed or read.
The purpose is to determine whether the preregistered point-in-time neutral
market environment is practical on GitHub-hosted compute.
"""
from __future__ import annotations

import json
import re
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

OUT = Path("backtest_results/universal_factor_zoo_v14_neutral_data_scale")
S3 = "https://s3-ap-northeast-1.amazonaws.com/data.binance.vision"
ROOT = "data/futures/um/monthly/klines/"
NS = {"s3": "http://s3.amazonaws.com/doc/2006-03-01/"}
UA = {"User-Agent": "universal-factor-zoo-v14-neutral-scale/1.0"}
RE15 = re.compile(r"-15m-(\d{4})-(\d{2})\.zip$")
START = "2023-09"
END = "2025-08"


def get(url, retries=5):
    err = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.read()
        except Exception as e:
            err = e
            if attempt == retries - 1: break
            time.sleep(min(8, .5 * 2**attempt))
    raise RuntimeError(f"GET failed {url}: {err!r}")


def pages(prefix, delimiter="/"):
    token = None
    while True:
        q = {"list-type":"2","max-keys":"1000","prefix":prefix,"delimiter":delimiter}
        if token: q["continuation-token"] = token
        root = ET.fromstring(get(S3 + "?" + urllib.parse.urlencode(q)))
        yield root
        if root.findtext("s3:IsTruncated", "false", NS) != "true": break
        token = root.findtext("s3:NextContinuationToken", None, NS)
        if not token: break


def prefixes(prefix):
    out=[]
    for r in pages(prefix): out += [e.text or "" for e in r.findall("s3:CommonPrefixes/s3:Prefix", NS)]
    return out


def stable_perp(sym):
    return "_" not in sym and (sym.endswith("USDT") or sym.endswith("USDC") or sym.endswith("BUSD"))


def inspect(sym):
    pref=f"{ROOT}{sym}/15m/"
    files=[]
    for r in pages(pref, delimiter=""):
        for c in r.findall("s3:Contents", NS):
            k=c.findtext("s3:Key", "", NS); sz=int(c.findtext("s3:Size", "0", NS) or 0)
            if k.endswith(".CHECKSUM"): continue
            m=RE15.search(k)
            if not m: continue
            ym=f"{m.group(1)}-{m.group(2)}"
            if START <= ym <= END: files.append((ym, sz))
    return sym, files


def main():
    syms=sorted({p.rstrip("/").split("/")[-1] for p in prefixes(ROOT)})
    syms=[s for s in syms if stable_perp(s)]
    rec=[];errors=[]
    with ThreadPoolExecutor(max_workers=24) as ex:
        futs={ex.submit(inspect,s):s for s in syms}
        for n,fut in enumerate(as_completed(futs),1):
            s=futs[fut]
            try: rec.append(fut.result())
            except Exception as e: errors.append({"symbol":s,"error":repr(e)})
            if n%100==0: print(f"inspected {n}/{len(syms)}",flush=True)
    monthly_count=Counter();monthly_bytes=Counter();sym_bytes=Counter();sym_files=Counter()
    for s,files in rec:
        for ym,sz in files:
            monthly_count[ym]+=1;monthly_bytes[ym]+=sz;sym_bytes[s]+=sz;sym_files[s]+=1
    total_files=sum(monthly_count.values());total_bytes=sum(monthly_bytes.values())
    # 15m monthly rows are about 96 bars/day. This is an upper-order estimate only.
    approx_rows=sum(c*30.4375*96 for c in monthly_count.values())
    summary={
      "version":"universal_factor_zoo_v14_neutral_data_scale_v1",
      "research_only":True,
      "final_holdout_files_listed_or_read":False,
      "development_month_range":[START,END],
      "stable_perpetual_prefixes_inspected":len(syms),
      "symbols_with_development_15m_files":sum(1 for s in sym_files if sym_files[s]>0),
      "symbol_month_zip_files":total_files,
      "compressed_zip_bytes":total_bytes,
      "compressed_zip_gib":total_bytes/(1024**3),
      "approx_15m_rows":int(approx_rows),
      "approx_rows_millions":approx_rows/1e6,
      "min_symbol_months_per_calendar_month":min(monthly_count.values()) if monthly_count else 0,
      "max_symbol_months_per_calendar_month":max(monthly_count.values()) if monthly_count else 0,
      "errors":errors,
      "interpretation":"This is the full historical archive envelope before causal trailing-liquidity top-300 filtering; actual neutral-environment compute can stream month-by-month and need not retain all raw bars in memory or artifacts."
    }
    OUT.mkdir(parents=True,exist_ok=True)
    (OUT/"summary.json").write_text(json.dumps(summary,indent=2,sort_keys=True),encoding="utf-8")
    with (OUT/"monthly_scale.csv").open("w",encoding="utf-8") as fh:
        fh.write("month,symbol_files,compressed_bytes\n")
        for m in sorted(monthly_count): fh.write(f"{m},{monthly_count[m]},{monthly_bytes[m]}\n")
    print(json.dumps(summary,indent=2,sort_keys=True),flush=True)
    if errors or not total_files: raise SystemExit(2)

if __name__=="__main__": main()
