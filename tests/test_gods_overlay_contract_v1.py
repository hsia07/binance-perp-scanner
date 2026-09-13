import unittest

from scripts.gods_overlay_contract_v1 import evaluate


BASE = {
    "candidate_direction": "LONG",
    "breadth_up_fraction": 0.65,
    "realized_vol_z": 0.5,
    "correlation_shock_abs": 0.05,
    "regime_input_age_seconds": 60,
    "structure_direction_score": 1.0,
    "entry_range_position": 0.20,
    "barrier_distance_atr": 1.5,
    "spread_bps": 5.0,
    "depth_usd": 250000.0,
    "volume_confirmation_ratio": 1.5,
    "risk_r": 0.5,
    "stop_distance_atr": 1.2,
    "cost_adjusted_expectancy_r": 0.08,
    "open_risk_r": 1.0,
    "risk_snapshot_age_seconds": 30,
    "funding_rate_8h": 0.0002,
    "oi_change_4h": 0.05,
    "basis_bps": 10.0,
    "positioning_z": 0.5,
    "funding_cost_r": 0.01,
    "genome_hash": "abc123",
    "registered_genome_hash": "abc123",
    "strategy_version": "v16-g1",
    "registered_strategy_version": "v16-g1",
}

CTX = {
    "anchor_ts": "2026-09-13T00:00:00Z",
    "generated_at": "2026-09-13T00:00:01Z",
    "input_time_bounds": ["2026-09-12T23:00:00Z", "2026-09-13T00:00:00Z"],
}


class GodsContractTests(unittest.TestCase):
    def test_all_allow(self):
        result = evaluate(BASE, CTX)
        self.assertEqual(result["decision"], "ALLOW")
        self.assertEqual(result["action"], "ALLOW")
        self.assertEqual(result["rule"], "all_allow")

    def test_bear_allows_short_but_blocks_long(self):
        short = dict(BASE, candidate_direction="SHORT", breadth_up_fraction=0.30, structure_direction_score=-1.0)
        self.assertEqual(evaluate(short, CTX)["decision"], "ALLOW")
        long = dict(BASE, breadth_up_fraction=0.30)
        result = evaluate(long, CTX)
        self.assertEqual(result["decision"], "NO_TRADE")
        self.assertIn("MarketRegimeAI", [r["agent"] for r in result["reports"] if r["decision"] == "VETO"])

    def test_regime_neutral_is_review_only_soft_veto(self):
        result = evaluate(dict(BASE, breadth_up_fraction=0.50), CTX)
        self.assertEqual(result["decision"], "NO_TRADE")
        self.assertEqual(result["action"], "NO_TRADE_IN_RESEARCH_BASELINE")
        self.assertEqual(result["rule"], "one_soft_veto_review_only")

    def test_unknown_blocks(self):
        result = evaluate({key: value for key, value in BASE.items() if key != "funding_rate_8h"}, CTX)
        self.assertEqual(result["decision"], "NO_TRADE")
        self.assertIn("FuturesPositionAI", result["unknown_agents"])

    def test_hard_veto_cannot_be_overridden(self):
        result = evaluate(dict(BASE, cost_adjusted_expectancy_r=-0.01), CTX)
        self.assertEqual(result["decision"], "NO_TRADE")
        self.assertEqual(result["rule"], "any_hard_veto")
        self.assertIn("RiskGuardAI", result["hard_veto_agents"])

    def test_strategy_review_derives_identity(self):
        result = evaluate(dict(BASE, genome_hash="tampered"), CTX)
        self.assertEqual(result["decision"], "NO_TRADE")
        self.assertEqual(result["rule"], "any_hard_veto")
        self.assertIn("StrategyReviewAI", result["hard_veto_agents"])

    def test_future_input_window_is_rejected(self):
        future_ctx = dict(CTX, input_time_bounds=["2026-09-13T00:00:00Z", "2026-09-13T00:00:01Z"])
        with self.assertRaises(ValueError):
            evaluate(BASE, future_ctx)

    def test_non_finite_numeric_input_is_unknown(self):
        result = evaluate(dict(BASE, depth_usd=float("nan")), CTX)
        self.assertEqual(result["decision"], "NO_TRADE")
        self.assertIn("LiquidityFlowAI", result["unknown_agents"])

    def test_reports_are_auditable(self):
        result = evaluate(BASE, CTX)
        self.assertEqual(len(result["reports"]), 6)
        for report in result["reports"]:
            self.assertEqual(report["spec_version"], "universal_factor_zoo_v16_gods_overlay_prereg_v2")
            self.assertTrue(report["input_sha256"])
            self.assertEqual(tuple(report["input_time_bounds"]), tuple(CTX["input_time_bounds"]))


if __name__ == "__main__":
    unittest.main()
