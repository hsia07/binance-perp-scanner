#!/usr/bin/env python3
"""Inventory Binance Vision USD-M public archive families for future factor panels.

Data-source discovery only. No strategy outcomes are read or scored. The script
lists archive namespaces and samples historical file coverage strictly before the
locked Final Holdout. This prevents factor-source choices from being made after
seeing strategy performance.
"""
from __future__ import annotations

import json
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

OUT=Path("backtest_results/universal_factor_zoo_v14_archive_family_inventory")
S3="https://s3-ap-northeast-1.amazonaws.com/data.binance.vision"
NS={"s3":"http://s3.amazonaws.com/doc/2006-03-01/"}
UA={"User-Agent":"universal-factor-zoo-v14-archive-family-inventory/1.0"}
MONTHLY="data/futures/um/monthly/"
DAILY="data/futures/um/daily/"


def get(url,retries=5):
    err=None
    for a in range(retries):
        try:
            req=urllib.request.Request(url,headers=UA)
            with urllib.request.urlopen(req,timeout=60) as r:return r.read()
        except Exception as e:
            err=e
            if a==retries-1:break
            time.sleep(min(8,.5*2**a))
    raise RuntimeError(f"GET failed {url}: {err!r}")


def page(prefix,delimiter="/",max_keys=1000):
    q=urllib.parse.urlencode({"list-type":"2","max-keys":str(max_keys),"prefix":prefix,"delimiter":delimiter})
    return ET.fromstring(get(S3+"?"+q))


def prefixes(prefix):
    root=page(prefix,"/")
    return [e.text or "" for e in root.findall("s3:CommonPrefixes/s3:Prefix",NS)]


def sample_keys(prefix,limit=20):
    root=page(prefix,"",max_keys=limit)
    out=[]
    for c in root.findall("s3:Contents",NS):
        out.append({"key":c.findtext("s3:Key","",NS),"size":int(c.findtext("s3:Size","0",NS) or 0)})
    return out


def child_name(prefix,parent):
    return prefix[len(parent):].strip("/")


def inspect_tree(parent):
    fams=[]
    for p in prefixes(parent):
        name=child_name(p,parent)
        second=prefixes(p)
        fam={"family":name,"prefix":p,"child_prefix_count_first_page":len(second),"child_prefix_examples":[x[len(p):].strip("/") for x in second[:15]]}
        # Sample from family or first child to expose filename/time granularity.
        sample_prefix=p
        if second: sample_prefix=second[0]
        third=prefixes(sample_prefix)
        if third: sample_prefix=third[0]
        fam["sample_prefix"]=sample_prefix
        fam["sample_keys"]=sample_keys(sample_prefix,10)
        fams.append(fam)
    return fams


def main():
    monthly=inspect_tree(MONTHLY)
    daily=inspect_tree(DAILY)
    names=sorted(set(x["family"] for x in monthly)|set(x["family"] for x in daily))
    derivative_hints=[n for n in names if any(k in n.lower() for k in ("fund","premium","mark","index","metric","oi","openinterest","book","trade"))]
    summary={
      "version":"universal_factor_zoo_v14_archive_family_inventory_v1",
      "research_only":True,
      "strategy_outcomes_read":False,
      "final_holdout_outcomes_read":False,
      "monthly_family_count":len(monthly),
      "daily_family_count":len(daily),
      "all_family_names":names,
      "derivative_or_microstructure_candidate_families":derivative_hints,
      "monthly":monthly,
      "daily":daily,
      "note":"Presence in the public archive only establishes source availability. Every candidate family still requires an as-known timestamp audit before it may enter the factor zoo."
    }
    OUT.mkdir(parents=True,exist_ok=True)
    (OUT/"summary.json").write_text(json.dumps(summary,indent=2,sort_keys=True),encoding="utf-8")
    print(json.dumps({k:summary[k] for k in ("monthly_family_count","daily_family_count","all_family_names","derivative_or_microstructure_candidate_families","note")},indent=2),flush=True)

if __name__=="__main__":main()
