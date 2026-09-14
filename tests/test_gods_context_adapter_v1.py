import json
from pathlib import Path

from scripts.gods_context_adapter_v1 import REQUIRED_FIELDS, adapt


ROOT = Path(__file__).parents[1]
FIXTURE = ROOT / "artifacts" / "ai_market_context_golden_fixtures" / "long.json"


def test_existing_context_is_reported_unready_without_invention():
    report = adapt(json.loads(FIXTURE.read_text(encoding="utf-8")))
    assert report["ready"] is False
    assert report["coverage"] == {"required": 25, "direct": 5, "derived": 4, "unwired": 16}
    assert "breadth_up_fraction" in report["missing_fields"]
    assert "risk_r" in report["missing_fields"]
    assert "genome_hash" in report["missing_fields"]
    assert None not in report["partial_evaluator_input"].values()


def test_causal_derivations_are_explicit_and_reproducible():
    snapshot = json.loads(FIXTURE.read_text(encoding="utf-8"))
    one, two = adapt(snapshot), adapt(snapshot)
    assert one == two
    assert one["fields"]["basis_bps"]["status"] == "DERIVED"
    assert one["fields"]["depth_usd"]["value"] == 2478.0
    assert one["fields"]["entry_range_position"]["value"] > 1.0
    assert len(one["report_sha256"]) == 64


def test_frozen_strategy_and_portfolio_inputs_reduce_only_their_gaps():
    snapshot = json.loads(FIXTURE.read_text(encoding="utf-8"))
    identity = {"_source_sha256": "1" * 64,
                "genome_hash": "a" * 64, "registered_genome_hash": "a" * 64,
                "strategy_version": "v17", "registered_strategy_version": "v17"}
    portfolio = {"_source_sha256": "2" * 64, "_as_of": "2026-08-18T12:00:00Z",
                 "risk_r": 1.0, "stop_distance_atr": 1.5,
                 "cost_adjusted_expectancy_r": 0.04, "open_risk_r": 2.0,
                 "risk_snapshot_age_seconds": 1.0, "funding_cost_r": 0.01}
    report = adapt(snapshot, strategy_identity=identity, portfolio_state=portfolio)
    assert report["coverage"] == {"required": len(REQUIRED_FIELDS), "direct": 15,
                                  "derived": 4, "unwired": 6}
    assert report["ready"] is False
    assert set(report["missing_fields"]) == {
        "breadth_up_fraction", "realized_vol_z", "correlation_shock_abs",
        "regime_input_age_seconds", "structure_direction_score", "positioning_z",
    }


def test_unhashed_or_future_supplements_cannot_claim_coverage():
    snapshot = json.loads(FIXTURE.read_text(encoding="utf-8"))
    identity = {"genome_hash": "a" * 64, "registered_genome_hash": "a" * 64,
                "strategy_version": "v17", "registered_strategy_version": "v17"}
    future = {"_source_sha256": "2" * 64, "_as_of": "2026-08-18T12:00:01Z",
              "risk_r": 1.0}
    report = adapt(snapshot, strategy_identity=identity, portfolio_state=future)
    assert report["fields"]["genome_hash"]["status"] == "UNWIRED"
    assert report["fields"]["risk_r"]["status"] == "UNWIRED"
