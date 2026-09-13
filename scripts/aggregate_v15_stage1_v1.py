#!/usr/bin/env python3
from __future__ import annotations
import argparse, json, statistics
from pathlib import Path

def med(xs):
    xs=[float(x) for x in xs if x is not None]
    return statistics.median(xs) if xs else None

def main():
    ap=argparse.ArgumentParser(); ap.add_argument("--parts",required=True); ap.add_argument("--out",required=True)
    a=ap.parse_args(); worlds=[]
    for p in Path(a.parts).glob("*/result"):
        worlds.extend(json.loads(p.read_text())["worlds"])
    real=[x for x in worlds if x["world_type"]=="real"]
    rnd=[x for x in worlds if x["world_type"]=="random"]
    nul=[x for x in worlds if x["world_type"]=="null"]
    assert (len(real),len(rnd),len(nul))==(8,8,40),(len(real),len(rnd),len(nul))
    rm,qm,nm=med([x["best_validation_score"] for x in real]),med([x["best_validation_score"] for x in rnd]),med([x["best_validation_score"] for x in nul])
    passes=sum(int(x["validation_pass_count"])>0 for x in real)
    continue_ok=bool(passes and rm is not None and qm is not None and nm is not None and rm>qm and rm>nm)
    fam={}
    for name in ("symbolwise_circular_outcome_shift","within_month_outcome_permutation"):
        z=[x for x in nul if x.get("null_family")==name]
        fam[name]={"worlds":len(z),"median_best_validation_score":med([x["best_validation_score"] for x in z]),"validation_pass_worlds":sum(int(x["validation_pass_count"])>0 for x in z)}
    out={"status":"PASS_STAGE1_COMPUTE","label":"V15_DISCOVERY_DIAGNOSTIC","real":{"worlds":8,"median_best_validation_score":rm,"validation_pass_worlds":passes},"random":{"worlds":8,"median_best_validation_score":qm},"null":{"worlds":40,"median_best_validation_score":nm,"families":fam},"continue_to_200_plus_nulls":continue_ok,"certified_edge":False,"deployment_certified":False,"final_holdout_read":False,"funding_cashflow_in_outcome":True}
    Path(a.out).write_text(json.dumps(out,indent=2,sort_keys=True))
    print(json.dumps(out,indent=2,sort_keys=True))
if __name__=="__main__": main()
