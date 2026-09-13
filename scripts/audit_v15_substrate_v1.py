#!/usr/bin/env python3
import argparse
import json
import math
from pathlib import Path
import pandas as pd

def parse_time(s):
    if pd.api.types.is_numeric_dtype(s):
        nums = pd.to_numeric(s, errors="raise")
        unit = "ms" if nums.abs().max() > 1e11 else "s"
        return pd.to_datetime(nums, unit=unit, utc=True, errors="raise")
    return pd.to_datetime(s, utc=True, errors="raise")

def load(path, name):
    df = pd.read_csv(path, compression="infer", low_memory=False)
    if "anchor_t" not in df.columns or "symbol" not in df.columns:
        raise ValueError(f"{name}: missing key columns")
    df["anchor_t"] = parse_time(df["anchor_t"])
    if df[["anchor_t", "symbol"]].duplicated().any():
        raise ValueError(f"{name}: duplicate keys")
    return df

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--root",required=True)
    a=ap.parse_args()
    root=Path(a.root)
    factor=load(root/"causal_factor_panel.csv.gz","factor")
    path=load(root/"path_outcome_substrate.csv.gz","path")
    funding=load(root/"funding_cashflow_substrate.csv.gz","funding")
    start=pd.Timestamp("2023-09-13T00:00:00Z")
    end=pd.Timestamp("2025-09-01T00:00:00Z")
    if (factor.anchor_t<start).any() or (factor.anchor_t>=end).any():
        raise ValueError("factor outside development window")
    for c in ("input_time_min","input_time_max"):
        if c in factor.columns:
            t=parse_time(factor[c])
            if (t>factor.anchor_t).any():
                raise ValueError(f"factor future timestamp in {c}")
    for name,df in (("factor",factor),("path",path),("funding",funding)):
        numeric=df.select_dtypes(include="number")
        if numeric.size and (~numeric.isna() & ~numeric.map(math.isfinite)).any().any():
            raise ValueError(f"{name}: nonfinite numeric value")
    fk=set(map(tuple,factor[["anchor_t","symbol"]].itertuples(index=False,name=None)))
    pk=set(map(tuple,path[["anchor_t","symbol"]].itertuples(index=False,name=None)))
    ck=set(map(tuple,funding[["anchor_t","symbol"]].itertuples(index=False,name=None)))
    if fk != pk or fk != ck:
        raise ValueError(f"key coverage mismatch factor_path={len(fk^pk)} factor_funding={len(fk^ck)}")
    report={
        "status":"PASS",
        "final_holdout_read":False,
        "rows":len(factor),
        "symbols":int(factor.symbol.nunique()),
        "factor_columns":len(factor.columns),
        "path_columns":len(path.columns),
        "funding_columns":len(funding.columns),
        "key_unique":True,
        "key_coverage_equal":True,
        "future_timestamp_violations":0,
        "development_window":[str(start),str(end)]
    }
    (root/"environment_audit_summary.json").write_text(json.dumps(report,indent=2)+"\n")
    print(json.dumps(report,indent=2))
if __name__=="__main__":
    main()
