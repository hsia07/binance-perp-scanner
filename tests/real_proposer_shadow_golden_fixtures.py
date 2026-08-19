"""Deterministic fixture builders for real_proposer_shadow. Reuses
strict_candidate_gate's own proven golden-fixture pattern (same
FakeBinanceClient, same fixed timestamps) to build raw V2 shadow-record
inputs shaped exactly like scanner_v2.shadow.run_shadow()'s own
shadow_records - the same ingredients scanner/runner.py's Step 8b passes
to real_proposer_shadow.pipeline.run_shadow_step.
"""

from typing import Dict, Tuple

from tests.strict_candidate_gate_golden_fixtures import FIXED_TS, _client_for_v2

BTC_REGIME = 1.0


def build_v2_shadow_record(symbol: str, direction: str, candidate_status: str = "CANDIDATE", candidate_timestamp: str = "2026-08-18T11:58:00Z") -> Dict:
    """Shape matches what scanner_v2.calibration.event_log.build_event
    reads from a raw shadow_record (record["symbol"], record.get(
    "data_quality",{}).get("mark_price"), etc.) - the same shape
    scanner_v2.shadow.run_shadow()'s own shadow_records have."""
    long_score = 22.5 if direction == "LONG" else 0.5
    short_score = 0.5 if direction == "LONG" else 19.0
    v2_direction = direction if candidate_status == "CANDIDATE" else None
    return {
        "symbol": symbol,
        "v2_direction": v2_direction,
        "v2_long_score": long_score,
        "v2_short_score": short_score,
        "candidate_status": candidate_status,
        "setup_family": "BREAKOUT_LONG" if direction == "LONG" else "BREAKDOWN_SHORT",
        "v2_feature_components": {},
        "execution_gate": "EXECUTION_PASS",
        "candidate_timestamp": candidate_timestamp,
        "data_quality": {"mark_price": 98.4 if direction == "LONG" else 103.6},
    }


def build_run_shadow_step_inputs(symbol: str, direction: str, scan_id: str = "scan-fixture-1") -> Tuple[str, list, float, object, str]:
    """Returns (scan_id, shadow_records, btc_regime, client, evaluated_at)
    ready to feed directly into real_proposer_shadow.pipeline.
    run_shadow_step - a clean, geometry-passing AI_READY-capable case."""
    client = _client_for_v2(symbol, direction)
    record = build_v2_shadow_record(symbol, direction)
    return scan_id, [record], BTC_REGIME, client, FIXED_TS


def build_reject_shadow_step_inputs(symbol: str, scan_id: str = "scan-fixture-reject") -> Tuple[str, list, float, object, str]:
    """A candidate that fails strict_candidate_gate's POST_CONTEXT_GATE
    (huge spread) - never reaches the AI stage at all."""
    client = _client_for_v2(symbol, "LONG", spread_bps=500.0)
    record = build_v2_shadow_record(symbol, "LONG")
    return scan_id, [record], BTC_REGIME, client, FIXED_TS


def build_non_candidate_shadow_record(symbol: str, status: str, scan_id: str = "scan-fixture-noncand") -> Tuple[str, list, float, object, str]:
    """A VETO/NO_CANDIDATE-status V2 record - rejected at PRE_CONTEXT_GATE
    before any AI involvement or context build."""
    client = _client_for_v2(symbol, "LONG")
    record = build_v2_shadow_record(symbol, "LONG", candidate_status=status)
    return scan_id, [record], BTC_REGIME, client, FIXED_TS
