import unittest

from scripts.gods_overlay_contract_v1 import evaluate


def fixture(anchor="2026-09-13T00:00:00Z", generated="2026-09-13T00:00:01Z"):
    return {
        "candidate_direction": "LONG",
        "breadth_up_fraction": 0.68,
        "realized_vol_z": 0.4,
        "correlation_shock_abs": 0.05,
        "regime_input_age_seconds": 120,
        "structure_direction_score": 0.8,
        "entry_range_position": 0.22,
        "barrier_distance_atr": 1.4,
        "spread_bps": 8.0,
        "depth_usd": 180000.0,
        "volume_confirmation_ratio": 1.3,
        "risk_r": 0.6,
        "stop_distance_atr": 1.1,
        "cost_adjusted_expectancy_r": 0.06,
        "open_risk_r": 1.2,
        "risk_snapshot_age_seconds": 30,
        "funding_rate_8h": 0.0001,
        "oi_change_4h": 0.03,
        "basis_bps": 8.0,
        "positioning_z": 0.4,
        "funding_cost_r": 0.01,
        "genome_hash": "frozen-genome",
        "registered_genome_hash": "frozen-genome",
        "strategy_version": "v16-g1",
        "registered_strategy_version": "v16-g1",
    }, {
        "anchor_ts": anchor,
        "generated_at": generated,
        "input_time_bounds": ["2026-09-12T23:00:00Z", anchor],
    }


class CausalSmokeTests(unittest.TestCase):
    def test_exact_anchor_is_accepted_and_audited(self):
        candidate, context = fixture()
        result = evaluate(candidate, context)
        self.assertEqual(result["decision"], "ALLOW")
        self.assertEqual(len(result["reports"]), 6)
        self.assertEqual(
            {report["input_time_bounds"][1] for report in result["reports"]},
            {context["anchor_ts"]},
        )

    def test_future_feature_is_rejected_before_scoring(self):
        candidate, context = fixture()
        context["input_time_bounds"][1] = "2026-09-13T00:00:01Z"
        with self.assertRaisesRegex(ValueError, "after anchor_ts"):
            evaluate(candidate, context)

    def test_missing_futures_data_fails_closed(self):
        candidate, context = fixture()
        del candidate["basis_bps"]
        result = evaluate(candidate, context)
        self.assertEqual(result["decision"], "NO_TRADE")
        self.assertIn("FuturesPositionAI", result["unknown_agents"])

    def test_same_candidate_at_new_anchor_has_new_input_hashes(self):
        candidate, context = fixture()
        first = evaluate(candidate, context)
        candidate2, context2 = fixture(
            anchor="2026-09-14T00:00:00Z",
            generated="2026-09-14T00:00:01Z",
        )
        second = evaluate(candidate2, context2)
        first_hashes = {report["input_sha256"] for report in first["reports"]}
        second_hashes = {report["input_sha256"] for report in second["reports"]}
        self.assertNotEqual(first_hashes, second_hashes)


if __name__ == "__main__":
    unittest.main()
