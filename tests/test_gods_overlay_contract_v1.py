import unittest
from scripts.gods_overlay_contract_v1 import evaluate

BASE={
 "breadth_up_fraction":.65,
 "structure_direction_ok":True,"entry_not_range_middle":True,"barrier_clear":True,
 "liquidity_ok":True,"slippage_ok":True,"volume_confirmed":True,
 "risk_budget_ok":True,"stop_valid":True,"cost_expectancy_positive":True,"portfolio_capacity_ok":True,"risk_snapshot_fresh":True,
 "funding_present":True,"oi_basis_present":True,"positioning_ok":True,"funding_budget_ok":True,
 "genome_hash_valid":True,"registered_rule":True,"reports_complete":True,"timestamps_causal":True,"input_hashes_valid":True}
CTX={"generated_at":"2026-09-13T00:00:00Z","input_time_bounds":["2026-09-12T23:00:00Z","2026-09-13T00:00:00Z"]}

class GodsContractTests(unittest.TestCase):
 def test_all_allow(self):
  r=evaluate(BASE,CTX); self.assertEqual(r["decision"],"ALLOW"); self.assertEqual(r["rule"],"all_allow")
 def test_regime_neutral_blocks(self):
  x=dict(BASE,breadth_up_fraction=.50); r=evaluate(x,CTX)
  self.assertEqual(r["decision"],"NO_TRADE"); self.assertEqual(r["rule"],"one_soft_veto_review_only")
 def test_unknown_blocks(self):
  x=dict(BASE); del x["funding_present"]; r=evaluate(x,CTX)
  self.assertEqual(r["decision"],"NO_TRADE"); self.assertIn("FuturesPositionAI",r["unknown_agents"])
 def test_hard_veto_cannot_be_overridden(self):
  x=dict(BASE,cost_expectancy_positive=False); r=evaluate(x,CTX)
  self.assertEqual(r["decision"],"NO_TRADE"); self.assertEqual(r["rule"],"any_hard_veto")
  self.assertIn("RiskGuardAI",r["hard_veto_agents"])
 def test_reports_are_auditable(self):
  r=evaluate(BASE,CTX); self.assertEqual(len(r["reports"]),6)
  for z in r["reports"]:
   self.assertEqual(z["spec_version"],"universal_factor_zoo_v16_gods_overlay_prereg_v1")
   self.assertTrue(z["input_sha256"])

if __name__=="__main__": unittest.main()
