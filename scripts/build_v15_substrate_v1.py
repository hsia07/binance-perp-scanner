#!/usr/bin/env python3
import argparse, gzip, json
from pathlib import Path
import pandas as pd

KEY_CANDIDATES = [("anchor_t", "symbol"), ("timestamp", "symbol")]
FORBIDDEN_EXACT = {"outcome", "pnl", "profit", "win", "loss", "mfe", "mae", "exit_label", "tp_hit", "sl_hit", "realized_r"}
FORBIDDEN_PREFIXES = ("future_", "forward_", "outcome_")

def parse_time(values):\n    if pd.api.types.is_numeric_dtype(values):\n        nums = pd.to_numeric(values, errors="raise")\n        unit = "ms" if nums.abs().max() > 1e11 else "s"\n        return pd.to_datetime(nums, unit=unit, utc=True, errors="raise")\n    return pd.to_datetime(values, utc=True, errors="raise")\n\ndef normalize(df, name):
    if "anchor_t" not in df.columns:
        if "timestamp" not in df.columns:
            raise ValueError(f"{name}: missing anchor_t/timestamp")
        df = df.rename(columns={"timestamp": "anchor_t"})
    if "symbol" not in df.columns:
        raise ValueError(f"{name}: missing symbol")
    df["anchor_t"] = parse_time(df["anchor_t"])
    if df[["anchor_t", "symbol"]].duplicated().any():
        raise ValueError(f"{name}: duplicate anchor_t/symbol")
    return df

def read_csv(path):
    return pd.read_csv(path, compression="infer", low_memory=False)

def read_path_dir(path_dir):
    files = sorted(Path(path_dir).glob("*.csv.gz"))
    if not files:
        raise ValueError("path: no csv.gz shards")
    return pd.concat([read_csv(p) for p in files], ignore_index=True)

def check_causal_factor(df, start, end):
    bad = [c for c in df.columns if c in FORBIDDEN_EXACT or c.startswith(FORBIDDEN_PREFIXES)]
    if bad:
        raise ValueError(f"factor: forbidden causal columns {bad}")
    for c in ("input_time_min", "input_time_max"):
        if c in df.columns:
            t = parse_time(df[c])
            if c == "input_time_min":
                if (t > df["anchor_t"]).any():
                    raise ValueError("factor: future input_time_min")
            else:
                if (t > df["anchor_t"]).any():
                    raise ValueError("factor: future input_time_max")
    if (df["anchor_t"] < start).any() or (df["anchor_t"] >= end).any():
        raise ValueError("factor: anchor outside development window")

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--factor", required=True)
    ap.add_argument("--path-dir", required=True)
    ap.add_argument("--funding", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    start = pd.Timestamp("2023-09-13T00:00:00Z")
    end = pd.Timestamp("2025-09-01T00:00:00Z")

    factor = normalize(read_csv(a.factor), "factor")
    path = normalize(read_path_dir(a.path_dir), "path")
    funding = normalize(read_csv(a.funding), "funding")
    print("FACTOR_RANGE", factor["anchor_t"].min(), factor["anchor_t"].max(), "ROWS", len(factor))
    print("FACTOR_OUTSIDE", int(((factor["anchor_t"] < start) | (factor["anchor_t"] >= end)).sum()))
    check_causal_factor(factor, start, end)

    fkeys = factor[["anchor_t", "symbol"]]
    pkeys = path[["anchor_t", "symbol"]]
    ckeys = funding[["anchor_t", "symbol"]]
    if len(fkeys) != len(pkeys) or len(fkeys) != len(ckeys):
        raise ValueError(f"row count mismatch factor={len(fkeys)} path={len(pkeys)} funding={len(ckeys)}")
    if not fkeys.equals(pkeys) or not fkeys.equals(ckeys):
        raise ValueError("key ordering/content mismatch across factor/path/funding")

    factor.to_csv(out / "causal_factor_panel.csv.gz", index=False, compression="gzip")
    path.to_csv(out / "path_outcome_substrate.csv.gz", index=False, compression="gzip")
    funding.to_csv(out / "funding_cashflow_substrate.csv.gz", index=False, compression="gzip")
    report = {
        "status": "PASS",
        "final_holdout_read": False,
        "rows": len(factor),
        "symbols": int(factor["symbol"].nunique()),
        "causal_columns": len(factor.columns),
        "path_columns": len(path.columns),
        "funding_columns": len(funding.columns),
        "key_unique": True,
        "development_window": [str(start), str(end)],
        "outputs": ["causal_factor_panel.csv.gz", "path_outcome_substrate.csv.gz", "funding_cashflow_substrate.csv.gz"]
    }
    (out / "summary.json").write_text(json.dumps(report, indent=2) + "\n")
    (out / "REPORT.md").write_text("# v15 substrate build\n\n" + json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))

if __name__ == "__main__":
    main()
