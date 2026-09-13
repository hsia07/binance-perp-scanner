#!/usr/bin/env python3
from __future__ import annotations
import argparse, json
from pathlib import Path
import pandas as pd

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--root",required=True)
    ap.add_argument("--contract",required=True)
    ap.add_argument("--audit",required=True)
    a=ap.parse_args()
    root=Path(a.root)
    contract=json.loads(Path(a.contract).read_text())
    audit=json.loads(Path(a.audit).read_text())
    assert contract["status"]=="PREREGISTERED_BEFORE_SEARCH"
    assert contract["search_authorization"]["final_search"] is False
    assert contract["causality"]["final_holdout_read"] is False
    assert audit["status"]=="PASS" and audit["final_holdout_read"] is False
    f=pd.read_csv(root/"causal_factor_panel.csv.gz",nrows=1000)
    p=pd.read_csv(root/"path_outcome_substrate.csv.gz",nrows=1000)
    c=pd.read_csv(root/"funding_cashflow_substrate.csv.gz",nrows=1000)
    assert len(f)==len(p)==len(c)==1000
    keys=f[["anchor_t","symbol"]].astype(str)
    assert keys.equals(p[["anchor_t","symbol"]].astype(str))
    assert keys.equals(c[["anchor_t","symbol"]].astype(str))
    numeric=[x for x in f.columns if x not in ("anchor_t","symbol")]
    assert len(numeric)>=50
    genome={"side":"long","clauses":[{"kind":"unary","template":"U|"+numeric[0]+"|identity","q":0.5,"orientation":"high"},{"kind":"unary","template":"U|"+numeric[1]+"|identity","q":0.5,"orientation":"low"}],"stop_atr":1.0,"tp_atr":1.0,"hold_h":6}
    assert 2 <= len(genome["clauses"]) <= int(contract["engine_contract"]["maximum_clauses"])
    print(json.dumps({"status":"PASS","runner":"v15-contract-runner-smoke","search_started":False,"candidate_schema_valid":True,"factor_numeric_columns":len(numeric),"final_holdout_read":False},indent=2))
if __name__=="__main__": main()
