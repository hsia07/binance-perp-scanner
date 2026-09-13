"""Independent full-row integrity audit; no candidate scoring or market network calls."""
import argparse
import gc
import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from v15_integrity_fix1 import (INPUT_FILES, METADATA, require, sha256, keyed_frame,
    timestamp_ms, registry_columns, partition_masks)


def dump(path, data):
    Path(path).write_text(json.dumps(data,indent=2,sort_keys=True,allow_nan=False)+"\n")


def audit_frames(f, p, c, registry, windows, expected_rows, expected_genes):
    f,p,c=(keyed_frame(frame,name) for frame,name in ((f,"factor"),(p,"path"),(c,"funding")))
    require(len(f)==len(p)==len(c)==expected_rows, "row count mismatch")
    keys=["anchor_t","symbol"]
    require(f[keys].equals(p[keys]) and f[keys].equals(c[keys]), "key coverage mismatch")
    for frame in (f,p,c):
        require(not np.isinf(frame.select_dtypes(include="number").to_numpy(dtype=float)).any(), "infinite value")
    cols=registry_columns(registry,f,expected_genes)
    times=f.anchor_t.to_numpy(np.int64)
    require((times % (6*3600000)==0).all(), "off-grid anchor")
    masks,bounds=partition_masks(times,windows,48)
    provenance_columns=[]
    for name in ("input_time_min","input_time_max"):
        if name in f:
            require((timestamp_ms(f[name])<=times).all(), "future causal timestamp")
            provenance_columns.append(name)
    flags=pd.to_numeric(p["full_48h_path_available"],errors="raise")
    require(flags.isin([0,1]).all(), "invalid full-path flag")
    full=flags.to_numpy()==1
    atr=pd.to_numeric(f.atr14_1h_pct,errors="raise").to_numpy(dtype=float)
    liq=pd.to_numeric(f.median_daily_quotevol_7d,errors="raise").to_numpy(dtype=float)
    require(np.isfinite(liq).all() and (liq>=0).all(), "invalid liquidity")
    usable=full & np.isfinite(atr) & (atr>0)
    holds=(1,3,6,12,24,48)
    barriers=(.5,1.,1.5,2.,3.)
    funding_coverage={}
    required_funding=set()
    for h in holds:
        ret=pd.to_numeric(p[f"ret_{h}h"],errors="raise").to_numpy(dtype=float)
        require(np.isfinite(ret[usable]).all(), f"missing return on usable full path: {h}h")
        name=f"funding_rate_sum_hold_{h}h"; required_funding.add(name)
        rate=pd.to_numeric(c[name],errors="raise").to_numpy(dtype=float)
        funding_coverage[name]={"required_rows":int(usable.sum()),
            "missing_required_rows":int((usable & ~np.isfinite(rate)).sum())}
    for side in ("up","down"):
        for barrier in barriers:
            label=f"{side}_{str(barrier).replace('.', 'p')}atr"
            bars=pd.to_numeric(p[f"{label}_first_bar"],errors="raise").to_numpy(dtype=float)
            values=bars[np.isfinite(bars)]
            require(((values>=1)&(values<=192)&(values==np.floor(values))).all(), "invalid first-hit bar")
            require(not (np.isfinite(bars)&~full).any(), "unsafe first hit on incomplete path")
            name=f"funding_rate_sum_{label}_first_hit"; required_funding.add(name)
            rate=pd.to_numeric(c[name],errors="raise").to_numpy(dtype=float)
            needed=usable & np.isfinite(bars)
            funding_coverage[name]={"required_rows":int(needed.sum()),
                "missing_required_rows":int((needed & ~np.isfinite(rate)).sum())}
    require(set(c.columns)==set(keys)|required_funding, "unexpected funding schema")
    parts={}
    for part,mask in masks.items():
        require(np.any(mask & usable), f"no usable rows in {part}")
        hold_covered=usable & np.isfinite(c["funding_rate_sum_hold_48h"].to_numpy(dtype=float))
        require(np.any(mask & hold_covered), f"no funding-covered paths in {part}")
        a,b=bounds[part]
        raw=(times>=a)&(times<b)
        parts[part]={"raw_rows":int(raw.sum()),"eligible_rows_after_48h_purge":int(mask.sum()),
                     "purged_rows":int((raw & ~mask).sum()),"usable_rows":int((mask & usable).sum()),
                     "effective_anchors_available":int(f.loc[mask & usable,"anchor_t"].nunique())}
    coverage={col:{part:float(np.isfinite(f.loc[mask,col].to_numpy(dtype=float)).mean())
                   for part,mask in masks.items()} for col in cols}
    return {"status":"PASS","scope":"FULL_ROW_INPUT_INTEGRITY_NOT_STRATEGY_CERTIFICATION",
        "rows":len(f),"symbols":int(f.symbol.nunique()),"anchors":int(f.anchor_t.nunique()),
        "min_anchor_ms":int(times.min()),"max_anchor_ms":int(times.max()),
        "gene_count":len(cols),"gene_columns":cols,"excluded_metadata":sorted(set(f.columns)&METADATA-set(keys)),
        "key_unique":True,"key_coverage_equal":True,"partitions":parts,
        "full_48h_rows":int(full.sum()),"quarantined_incomplete_path_rows":int((~full).sum()),
        "invalid_atr_on_full_path_rows":int((full & ~(np.isfinite(atr)&(atr>0))).sum()),
        "funding_endpoint_coverage":funding_coverage,"gene_finite_coverage":coverage,
        "missing_funding_policy":"fail_closed_in_outcome_never_zero_fill",
        "input_timestamp_columns_checked":provenance_columns,
        "point_in_time_lineage_independently_revalidated":False,
        "development_path_labels_read_for_integrity":True,"candidate_scoring_performed":False,
        "search_started":False,"search_authorized":False,"final_holdout_read":False,
        "certified_edge":False,"deployment_certified":False}


def main():
    ap=argparse.ArgumentParser()
    for name in ("root","out","parent","impl","repair","audit-spec"): ap.add_argument("--"+name,required=True)
    args=ap.parse_args(); root=Path(args.root); out=Path(args.out); out.mkdir(parents=True,exist_ok=False)
    spec=json.loads(Path(args.audit_spec).read_text()); parent=json.loads(Path(args.parent).read_text())
    repair=json.loads(Path(args.repair).read_text())
    require(spec["status"]=="LOCKED_BEFORE_INPUT_AUDIT" and spec["final_holdout_read"] is False
            and repair["search_authorized"] is False, "invalid audit authorization")
    provenance=json.loads((root/"archive_provenance.json").read_text())
    require(provenance["spec_sha256"]==sha256(args.audit_spec), "download/audit spec mismatch")
    require(len(provenance["artifacts"])==len(spec["artifacts"]), "artifact count mismatch")
    for actual,expected in zip(provenance["artifacts"],spec["artifacts"]):
        require(all(actual[k]==v for k,v in expected.items()), "artifact provenance mismatch")
        require(sha256(root/f"{expected['id']}.zip")==expected["sha256"], "archive changed after download")
    frames=[pd.read_csv(root/name,low_memory=False) for name in INPUT_FILES[:3]]
    registry=pd.read_csv(root/"gene_registry.csv")
    windows={name:[value["start"],value["end"]] for name,value in parent["windows"]["development"].items()}
    report=audit_frames(*frames,registry,windows,spec["expected_rows"],spec["expected_gene_count"])
    report["audit_spec_sha256"]=sha256(args.audit_spec)
    report["archive_provenance"]=provenance
    legacy=json.loads((root/"legacy_environment_audit_summary.json").read_text())
    require(legacy["status"]=="PASS" and legacy["rows"]==report["rows"] and legacy["final_holdout_read"] is False,
            "legacy audit mismatch (not used as substitute for current checks)")
    audit_path=out/"environment_audit_summary.json"; dump(audit_path,report)
    manifest={"status":"LOCKED_DEVELOPMENT_INPUTS","files":{name:sha256(root/name) for name in INPUT_FILES},
              "audit_sha256":sha256(audit_path),"final_holdout_read":False,
              "archive_provenance":provenance,"review_state":"AWAITING_COMMIT_REVIEW_NO_SEARCH"}
    manifest_path=out/"input_manifest.json"; dump(manifest_path,manifest)
    # Only a proposed lock is created in this job. Search remains false.
    repair["input_manifest_sha256"]=sha256(manifest_path)
    repair["next_action"]="REVIEW_INPUT_AUDIT_NO_SEARCH_NO_FINAL"
    repair_path=out/"proposed_inputs_locked_spec.json"; dump(repair_path,repair)
    del frames,registry; gc.collect()
    subprocess.run([sys.executable,"scripts/run_universal_factor_zoo_v15_stage1_fix1.py",
        "--mode","preflight","--root",str(root),"--parent",args.parent,"--impl",args.impl,
        "--audit",str(audit_path),"--repair",str(repair_path),"--manifest",str(manifest_path),
        "--out",str(out/"preflight.json")],check=True)
    preflight=json.loads((out/"preflight.json").read_text())
    require(preflight["status"]=="PASS_INPUT_INTEGRITY" and preflight["search_started"] is False, "invalid preflight")
    for part,stats in report["partitions"].items():
        require(preflight["eligible_partition_rows"][part]==stats["eligible_rows_after_48h_purge"], "audit/runner partition mismatch")
    print("REAL_INPUT_AUDIT_PASS "+json.dumps({k:report[k] for k in ("rows","symbols","gene_count","partitions",
        "quarantined_incomplete_path_rows","invalid_atr_on_full_path_rows","final_holdout_read","search_started")}),flush=True)
    print("INPUT_MANIFEST_SHA256 "+sha256(manifest_path),flush=True)


if __name__=="__main__": main()
