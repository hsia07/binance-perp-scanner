#!/usr/bin/env python3
import json
from pathlib import Path

parent = json.loads(Path("research_specs/universal_factor_zoo_v15_prereg_v1.json").read_text())
child = json.loads(Path("research_specs/universal_factor_zoo_v15_evolution_contract_v1.json").read_text())

if child["parent_spec"] != "research_specs/universal_factor_zoo_v15_prereg_v1.json":
    raise SystemExit("child contract is not bound to v15 umbrella prereg")
if child["status"] != "PREREGISTERED_BEFORE_SEARCH":
    raise SystemExit("child contract is not preregistered")
if child["locked_inputs"]["final_holdout_read"] is not False:
    raise SystemExit("child contract permits Final read")
if child["search_authorization"]["final_search"] is not False:
    raise SystemExit("child contract permits Final search")
if child["causality"]["final_holdout_read"] is not False:
    raise SystemExit("causality contract permits Final read")
if child["engine_contract"]["funding_cashflow_in_outcome"] is not True:
    raise SystemExit("funding cashflow is not in child outcome contract")
if child["engine_contract"]["same_bar_rule"] != "adverse_first":
    raise SystemExit("same-bar rule mismatch")
if child["engine_contract"]["incomplete_path_rule"] != "fail_closed":
    raise SystemExit("incomplete path rule mismatch")
if child["evolution"]["evaluations_per_world"] != parent["evolution"]["evaluations_per_world"]:
    raise SystemExit("evaluation budget differs from umbrella prereg")
if child["gates"]["validation"] != {
    "minimum_trades": 100,
    "minimum_effective_anchors": 60,
    "minimum_expectancy_r": 0.03,
    "minimum_profit_factor": 1.10,
    "maximum_drawdown_r": 20.0,
    "minimum_positive_month_fraction": 0.55,
    "maximum_symbol_trade_share": 0.20,
    "noise_gene_count": 0,
}:
    raise SystemExit("validation gate mismatch")
for path in [
    "scripts/run_universal_factor_zoo_v14_funding_aware_evolution_v2.py",
    "scripts/universal_evolution_v14_funding_aware_core_v2.py",
]:
    if not Path(path).exists():
        raise SystemExit(f"expected legacy engine file missing: {path}")
print("V15_ENGINE_CONTRACT_SMOKE_PASS")
print("SEARCH_AUTHORIZED: false (substrate artifacts and audit still required)")
