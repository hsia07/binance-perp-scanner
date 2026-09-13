#!/usr/bin/env python3
"""Audit Binance Vision derivative/microstructure archive schemas and causal timestamps.

Research/data-engineering only. This script does not read strategy outcomes or future
returns. It discovers representative pre-holdout USD-M archive files, downloads a
small sample, inspects headers/time columns, and assigns a conservative causal-use
rule before any derivative factor is admitted to the v14 factor zoo.
"""
from __future__ import annotations

import csv, io, json, re, time, urllib.parse, urllib.request, zipfile
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

OUT=Path("backtest_results/universal_factor_zoo_v14_derivative_timestamp_audit")
S3="https://s3-ap-northeast-1.amazonaws.com/data.binance.vision"
BASE="https://data.binance.vision/"
NS={"s3":"http://s3.amazonaws.com/doc/2006-03-01/"}
UA={"User-Agent":"universal-factor-zoo-v14-derivative-timestamp-audit/1.0"}
FAMILIES=["fundingRate","indexPriceKlines","markPriceKlines","metrics","premiumIndexKlines","aggTrades","trades","bookDepth","bookTicker"]
FINAL_DATE=datetime(2025,9,13,tzinfo=timezone.utc)
PREFERRED_DATE_TOKENS=["2024-01","2024-02","2024-03","2023-12","2024-06"]

TIME_HINTS=("time","timestamp","date")


def get(url,retries=6):
    err=None
    for a in range(retries):
        try:
            req=urllib.request.Request(url,headers=UA)
            with urllib.request.urlopen(req,timeout=60) as r:return r.read()
        except Exception as e:
            err=e
            if a==retries-1:break
            time.sleep(min(12,.5*(2**a)))
    raise RuntimeError(f"GET failed {url}: {err!r}")


def list_page(prefix,delimiter="/",continuation=None,max_keys=1000):
    q={"list-type":"2","max-keys":str(max_keys),"prefix":prefix,"delimiter":delimiter}
    if continuation:q["continuation-token"]=continuation
    root=ET.fromstring(get(S3+"?"+urllib.parse.urlencode(q)))
    prefixes=[e.text or "" for e in root.findall("s3:CommonPrefixes/s3:Prefix",NS)]
    keys=[c.findtext("s3:Key","",NS) for c in root.findall("s3:Contents",NS)]
    nxt=root.findtext("s3:NextContinuationToken",None,NS)
    return prefixes,keys,nxt


def all_keys(prefix,limit=6000):
    out=[];token=None
    while len(out)<limit:
        _,keys,token=list_page(prefix,"",token,max_keys=min(1000,limit-len(out)))
        out.extend(keys)
        if not token:break
    return out


def find_sample_key(family):
    roots=[f"data/futures/um/monthly/{family}/",f"data/futures/um/daily/{family}/"]
    candidates=[]
    for root in roots:
        fam_children,_,_=list_page(root,"/")
        # Prefer BTCUSDT if family is symbol-scoped, otherwise inspect first few children.
        ordered=sorted(fam_children,key=lambda x:("BTCUSDT" not in x,x))[:8]
        if not ordered:
            keys=all_keys(root,3000)
            candidates.extend(keys)
            continue
        for child in ordered:
            grandchildren,keys,_=list_page(child,"/")
            if grandchildren:
                gc_ordered=sorted(grandchildren,key=lambda x:("1h" not in x and "5m" not in x,x))[:6]
                for gc in gc_ordered:
                    candidates.extend(all_keys(gc,2000))
            candidates.extend(keys)
            if len(candidates)>3000:break
        if candidates:break
    z=[k for k in candidates if k.endswith(".zip")]
    if not z:return None
    for tok in PREFERRED_DATE_TOKENS:
        for k in z:
            if tok in k:return k
    # Conservative fallback: only files clearly before Final boundary.
    dated=[]
    for k in z:
        m=re.findall(r"(20\d\d)-(\d\d)(?:-(\d\d))?",k)
        if not m:continue
        y,mo,dd=m[-1];d=datetime(int(y),int(mo),int(dd or 1),tzinfo=timezone.utc)
        if d<FINAL_DATE:dated.append((d,k))
    return sorted(dated)[0][1] if dated else None


def parse_zip(key):
    raw=get(BASE+key)
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        names=zf.namelist()
        if not names:raise RuntimeError("empty zip")
        text=zf.read(names[0]).decode("utf-8-sig",errors="replace")
    rows=list(csv.reader(io.StringIO(text)))
    rows=[r for r in rows if r]
    if not rows:return {"zip_bytes":len(raw),"member":names[0],"header":[],"sample_rows":[]}
    first=rows[0]
    has_header=any(not re.fullmatch(r"[-+]?\d+(?:\.\d+)?",x.strip()) for x in first)
    header=[x.strip() for x in first] if has_header else [f"col_{i}" for i in range(len(first))]
    data=rows[1:8] if has_header else rows[:7]
    return {"zip_bytes":len(raw),"member":names[0],"header":header,"sample_rows":data}


def norm(s):return re.sub(r"[^a-z0-9]+","_",s.lower()).strip("_")


def infer_time_columns(header,rows):
    cols=[]
    for j,h in enumerate(header):
        nh=norm(h)
        vals=[r[j] for r in rows if j<len(r)]
        numeric=[]
        for v in vals:
            try:numeric.append(float(v))
            except:pass
        looks_epoch=False;unit=None
        if numeric:
            med=sorted(numeric)[len(numeric)//2]
            if 1e12<=med<1e15:looks_epoch=True;unit="ms"
            elif 1e9<=med<1e11:looks_epoch=True;unit="s"
            elif 1e15<=med<1e18:looks_epoch=True;unit="us"
        if any(k in nh for k in TIME_HINTS) or looks_epoch:
            cols.append({"index":j,"name":h,"normalized":nh,"looks_epoch":looks_epoch,"unit":unit,"sample":vals[:3]})
    return cols


def conservative_rule(family,time_cols):
    names=[x["normalized"] for x in time_cols]
    if family in ("indexPriceKlines","markPriceKlines","premiumIndexKlines"):
        if any("close_time" in n for n in names):
            return {"admit":"YES","rule":"Only use rows with close_time < anchor_t; never use the currently forming bar."}
        if any("open_time" in n or n=="col_0" for n in names):
            return {"admit":"YES_WITH_DERIVED_CLOSE","rule":"Derive bar close from interval; only use a bar after its full interval has elapsed before anchor_t."}
    if family=="fundingRate":
        if time_cols:return {"admit":"YES","rule":"Use only realized funding observations whose explicit funding/calc timestamp is strictly < anchor_t; no next-funding value."}
    if family=="metrics":
        if time_cols:return {"admit":"YES","rule":"Use only metric snapshots whose explicit create/timestamp is strictly < anchor_t; lag one snapshot if timestamp semantics are ambiguous."}
    if family in ("aggTrades","trades","bookTicker","bookDepth"):
        if time_cols:return {"admit":"YES_BUT_EXPENSIVE","rule":"Aggregate only records with event/transaction timestamp strictly < anchor_t; use trailing windows only."}
    return {"admit":"HOLD","rule":"Do not use until timestamp semantics are resolved."}


def main():
    results=[]
    for fam in FAMILIES:
        rec={"family":fam}
        try:
            key=find_sample_key(fam);rec["sample_key"]=key
            if not key:
                rec.update({"status":"NO_SAMPLE","admission":{"admit":"HOLD","rule":"No representative pre-holdout sample found."}});results.append(rec);continue
            parsed=parse_zip(key);rec.update({k:parsed[k] for k in ("zip_bytes","member","header")})
            rec["sample_rows"]=parsed["sample_rows"][:3]
            rec["time_columns"]=infer_time_columns(parsed["header"],parsed["sample_rows"])
            rec["admission"]=conservative_rule(fam,rec["time_columns"])
            rec["status"]="OK"
        except Exception as e:
            rec.update({"status":"ERROR","error":repr(e),"admission":{"admit":"HOLD","rule":"Audit failed."}})
        results.append(rec)
        print(json.dumps({"family":fam,"status":rec["status"],"sample_key":rec.get("sample_key"),"time_columns":[x["name"] for x in rec.get("time_columns",[])],"admit":rec.get("admission",{}).get("admit")}),flush=True)
    summary={
      "version":"universal_factor_zoo_v14_derivative_timestamp_audit_v1",
      "research_only":True,"strategy_outcomes_read":False,"future_returns_read":False,"final_holdout_read":False,
      "audit_scope":"Representative pre-holdout Binance Vision USD-M public archive samples only.",
      "families":results,
      "admitted":[x["family"] for x in results if x.get("admission",{}).get("admit","").startswith("YES")],
      "held":[x["family"] for x in results if not x.get("admission",{}).get("admit","").startswith("YES")],
      "principle":"Availability is timestamp-causal, not merely file-available. Every feature builder must enforce the family-specific cutoff rule."
    }
    OUT.mkdir(parents=True,exist_ok=True)
    (OUT/"summary.json").write_text(json.dumps(summary,indent=2,sort_keys=True),encoding="utf-8")
    print(json.dumps({"admitted":summary["admitted"],"held":summary["held"],"final_holdout_read":False},indent=2),flush=True)

if __name__=="__main__":main()
