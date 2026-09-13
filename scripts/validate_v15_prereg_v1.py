#!/usr/bin/env python3
import json
from pathlib import Path

SPEC = Path("research_specs/universal_factor_zoo_v15_prereg_v1.json")
required = [
    "spec_id", "status", "windows", "causal_contract", "feature_families",
    "genome", "evolution", "cost_and_outcome", "gates", "final_rules"
]
forbidden_status = {"DRAFT", "UNREGISTERED", "POST_HOC"}

spec = json.loads(SPEC.read_text())
missing = [k for k in required if k not in spec]
if missing:
    raise SystemExit(f"missing required prereg keys: {missing}")
if spec["status"] != "PREREGISTERED_BEFORE_SEARCH":
    raise SystemExit(f"invalid prereg status: {spec['status']}")
if spec["status"] in forbidden_status:
    raise SystemExit("prereg status is not frozen")
if spec["parent"]["v14_final_reusable_as_v15_holdout"] is not False:
    raise SystemExit("v14 Final incorrectly reusable as v15 holdout")
if spec["final_rules"]["second_final_after_failure"] is not False:
    raise SystemExit("second Final rule is not locked false")
if spec["final_rules"]["search_on_final"] is not False:
    raise SystemExit("search_on_final must be false")
if spec["final_rules"]["reranking_on_final"] is not False:
    raise SystemExit("reranking_on_final must be false")
if spec["final_rules"]["threshold_refit_on_final"] is not False:
    raise SystemExit("threshold_refit_on_final must be false")
if spec["cost_and_outcome"]["funding_cashflow_in_outcome"] is not True:
    raise SystemExit("funding cashflow is not included in outcome")
if spec["gates"]["null"]["worlds_per_family"] != 100:
    raise SystemExit("Certification Null count is not 100 per family")
print("V15_PREREG_SMOKE_PASS")
