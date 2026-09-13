#!/usr/bin/env python3
import argparse, json, math, re
from pathlib import Path
import pandas as pd

def validate(path, spec_path):
    spec=json.loads(Path(spec_path).read_text())
    df=pd.read_csv(path)
    required=set(spec["required_columns"])
    missing=sorted(required-set(df.columns))
    if missing:
        raise ValueError(f"missing required columns: {missing}")
    exact=set(spec["forbidden_exact_columns"])
    prefixes=tuple(spec["forbidden_prefixes"])
    forbidden=[c for c in df.columns if c in exact or c.startswith(prefixes)]
    if forbidden:
        raise ValueError(f"forbidden outcome/future columns: {forbidden}")
    if df[["anchor_t","symbol"]].duplicated().any():
        raise ValueError("duplicate anchor_t/symbol")
    anchors=pd.to_datetime(df["anchor_t"],utc=True,errors="raise")
    start=pd.Timestamp(spec["anchor_window"]["start"])
    end=pd.Timestamp(spec["anchor_window"]["end"])
    if (anchors<start).any() or (anchors>=end).any():
        raise ValueError("anchor outside locked development window")
    mins=pd.to_datetime(df["input_time_min"],utc=True,errors="raise")
    maxs=pd.to_datetime(df["input_time_max"],utc=True,errors="raise")
    if (mins>anchors).any() or (maxs>anchors).any():
        raise ValueError("future feature timestamp")
    if (mins>maxs).any():
        raise ValueError("input_time_min after input_time_max")
    if df["feature_availability_mask"].astype(str).str.strip().eq("").any():
        raise ValueError("empty availability mask")
    numeric=[c for c in df.columns if c not in {"anchor_t","symbol","input_time_min","input_time_max","feature_availability_mask"}]
    for c in numeric:
        vals=pd.to_numeric(df[c],errors="coerce")
        if (vals.notna() & ~vals.map(math.isfinite)).any():
            raise ValueError(f"nonfinite values in {c}")
    return {"status":"PASS","rows":len(df),"columns":list(df.columns)}

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("csv")
    ap.add_argument("--spec",default="research_specs/universal_factor_zoo_v15_substrate_prereg_v1.json")
    a=ap.parse_args()
    print(json.dumps(validate(a.csv,a.spec),indent=2))

if __name__=="__main__":
    main()
