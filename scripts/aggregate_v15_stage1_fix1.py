"""Strict, development-only aggregation for the repair revision. No search/I/O to markets."""
import argparse
import json
import math
import statistics
from pathlib import Path

from v15_integrity_fix1 import require

FAMILIES = ("symbolwise_circular_outcome_shift", "within_month_outcome_permutation")


def median_score(worlds):
    # A world with no eligible candidate remains in the denominator as failure.
    return statistics.median(-math.inf if w["best_validation_score"] is None
                             else float(w["best_validation_score"]) for w in worlds)


def aggregate(parts):
    require(len(parts) == 8, "expected eight distinct world groups")
    groups, worlds, identities = set(), [], set()
    for part in parts:
        require(part.get("engine_revision") == "v15-engine-integrity-fix1", "legacy engine result")
        require(part.get("status") == "PASS" and part.get("final_holdout_read") is False, "invalid part status")
        require(part.get("funding_cashflow_in_outcome") is True, "funding not included")
        mode, group = part["mode"], part["group"]
        require(mode in ("real", "random", "null"), "nonproduction mode")
        require(type(group) is int and 0 <= group < (4 if mode == "null" else 2), "invalid group")
        require((mode, group) not in groups, "duplicate world group")
        groups.add((mode, group))
        identity = (part["repair_spec_sha256"], part["input_manifest_sha256"])
        require(all(isinstance(x, str) and len(x) == 64 for x in identity), "invalid provenance")
        identities.add(identity)
        size = 10 if mode == "null" else 4
        rows = part["worlds"]
        require(len(rows) == size, "incomplete world group")
        require({w["run_idx"] for w in rows} == set(range(group*size, (group+1)*size)), "duplicate/missing world index")
        for w in rows:
            idx = w["run_idx"]
            require(w["world_type"] == mode, "wrong world type")
            require(w["seed"] == 150001+idx+({"real":0,"random":50000,"null":100000}[mode]), "seed mismatch")
            require(w["null_family"] == (FAMILIES[idx//20] if mode == "null" else None), "wrong null family")
            require(w["evaluation_budget"] == w["actual_train_metric_calls"] == 1536, "actual compute mismatch")
            require(1 <= w["unique_train_genomes"] <= 1536, "invalid unique genome count")
            score = w["best_validation_score"]
            require(score is None or (not isinstance(score, bool) and math.isfinite(float(score))), "invalid score")
            require(type(w["validation_pass_count"]) is int and 0 <= w["validation_pass_count"] <= 5, "invalid pass count")
            require(score is not None or w["validation_pass_count"] == 0, "missing score for pass")
        worlds.extend(rows)
    require(len(identities) == 1, "mixed input/spec revisions")
    by = {mode:[w for w in worlds if w["world_type"] == mode] for mode in ("real","random","null")}
    medians = {mode:median_score(rows) for mode,rows in by.items()}
    passes = sum(w["validation_pass_count"] > 0 for w in by["real"])
    proceed = bool(passes and math.isfinite(medians["real"]) and
                   medians["real"] > medians["random"] and medians["real"] > medians["null"])
    return {"status":"PASS_STAGE1_COMPUTE", "label":"V15_REPAIR_DISCOVERY_DIAGNOSTIC",
            "median_best_validation_score":{k:v if math.isfinite(v) else None for k,v in medians.items()},
            "missing_candidate_policy":"negative_infinity_in_denominator",
            "no_candidate_worlds":{k:sum(w["best_validation_score"] is None for w in v) for k,v in by.items()},
            "real_validation_pass_worlds":passes, "continue_to_200_plus_nulls":proceed,
            "certified_edge":False,"deployment_certified":False,"final_holdout_read":False,
            "repair_spec_sha256":next(iter(identities))[0],"input_manifest_sha256":next(iter(identities))[1]}


if __name__ == "__main__":
    ap=argparse.ArgumentParser()
    ap.add_argument("--parts",required=True); ap.add_argument("--out",required=True)
    args=ap.parse_args()
    result=aggregate([json.loads(p.read_text()) for p in sorted(Path(args.parts).glob("*/result"))])
    Path(args.out).write_text(json.dumps(result,indent=2,allow_nan=False)+"\n")
