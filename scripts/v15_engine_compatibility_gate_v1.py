#!/usr/bin/env python3
from __future__ import annotations
import argparse, json, hashlib
from pathlib import Path
import pandas as pd

DEV_START = pd.Timestamp("2023-09-13T00:00:00Z")
DEV_END = pd.Timestamp("2025-09-01T00:00:00Z")
REQUIRED_FACTOR = {"anchor_t", "symbol", "atr14_1h_pct", "full_48h_path_available"}
REQUIRED_PATH = {"anchor_t", "symbol", "path_future_ret_1h", "path_future_ret_48h"}
REQUIRED_FUNDING = {"anchor_t", "symbol", "funding_rate_sum_hold_1h", "funding_rate_sum_hold_48h"}

def read_json(p):
    return json.loads(Path(p).read_text(encoding="utf-8"))

def parse_time(s):
    x = pd.to_numeric(s, errors="coerce")
    if x.notna().all():
        unit = "ms" if abs(float(x.max())) > 1e11 else "s"
        return pd.to_datetime(x, unit=unit, utc=True)
    return pd.to_datetime(s, utc=True, errors="raise")

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True)
    ap.add_argument("--contract", required=True)
    ap.add_argument("--audit", required=True)
    args = ap.parse_args()
    root = Path(args.root)
    contract = read_json(args.contract)
    audit = read_json(args.audit)
    assert contract["status"] == "PREREGISTERED_BEFORE_SEARCH"
    assert contract["locked_inputs"]["final_holdout_read"] is False
    assert contract["search_authorization"]["final_search"] is False
    assert audit["status"] == "PASS"
    assert audit["final_holdout_read"] is False
    f = pd.read_csv(root / "causal_factor_panel.csv.gz", nrows=5)
    p = pd.read_csv(root / "path_outcome_substrate.csv.gz", nrows=5)
    c = pd.read_csv(root / "funding_cashflow_substrate.csv.gz", nrows=5)
    assert REQUIRED_FACTOR <= set(f.columns), sorted(REQUIRED_FACTOR - set(f.columns))
    assert REQUIRED_PATH <= set(p.columns), sorted(REQUIRED_PATH - set(p.columns))
    assert REQUIRED_FUNDING <= set(c.columns), sorted(REQUIRED_FUNDING - set(c.columns))
    for frame in (f, p, c):
        assert "final" not in " ".join(map(str, frame.columns)).lower()
    full_factor = pd.read_csv(root / "causal_factor_panel.csv.gz", usecols=["anchor_t", "symbol"])
    ts = parse_time(full_factor["anchor_t"])
    assert ts.min() >= DEV_START and ts.max() < DEV_END
    expected = int(contract["evolution"]["evaluations_per_world"])
    assert expected == 1536
    print(json.dumps({
        "status": "PASS",
        "search_authorized": True,
        "stage1_ready": True,
        "rows": int(len(full_factor)),
        "development_window": [ts.min().isoformat(), ts.max().isoformat()],
        "final_holdout_read": False,
        "evaluations_per_world": expected,
        "real_worlds": int(contract["evolution"]["real_worlds"]),
        "random_worlds": int(contract["evolution"]["random_worlds"]),
        "discovery_null_worlds": int(contract["evolution"]["discovery_null_worlds"])
    }, indent=2))

if __name__ == "__main__":
    main()
