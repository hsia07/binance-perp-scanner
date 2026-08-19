"""Deterministic Mock Proposer (Part D). Claims no real market-reading
capability - derives its output purely from fields already present in the
context_snapshot/gate_record it's given, never from any external call.
Used to run the whole pipeline end-to-end without depending on a real LLM
proposer (Anthropic isn't wired up yet - see anthropic_proposer.py).

Six configurable modes cover the required test scenarios (Part D/Q):
valid PROPOSE, ABSTAIN, malformed output, snapshot mismatch, simulated
timeout, simulated provider exception.
"""

import time
from typing import Dict

from .base import ProposerProvider, RawProviderResult
from .. import reason_codes as rc

MODE_VALID_PROPOSE = "VALID_PROPOSE"
MODE_VALID_ABSTAIN = "VALID_ABSTAIN"
MODE_MALFORMED = "MALFORMED"
MODE_SNAPSHOT_MISMATCH = "SNAPSHOT_MISMATCH"
MODE_TIMEOUT_SIMULATED = "TIMEOUT_SIMULATED"
MODE_PROVIDER_EXCEPTION_SIMULATED = "PROVIDER_EXCEPTION_SIMULATED"

_VALID_MODES = {
    MODE_VALID_PROPOSE, MODE_VALID_ABSTAIN, MODE_MALFORMED, MODE_SNAPSHOT_MISMATCH,
    MODE_TIMEOUT_SIMULATED, MODE_PROVIDER_EXCEPTION_SIMULATED,
}


class MockProposer(ProposerProvider):
    def __init__(self, mode: str = MODE_VALID_PROPOSE):
        if mode not in _VALID_MODES:
            raise ValueError(f"unknown MockProposer mode: {mode!r}")
        self.mode = mode
        self.provider_name = "MOCK"
        self.model_name = "mock-proposer-v1"

    def propose(self, *, context_snapshot: Dict, gate_record: Dict, upstream_direction: str) -> RawProviderResult:
        t0 = time.time()

        if self.mode == MODE_TIMEOUT_SIMULATED:
            return RawProviderResult(
                ok=False, payload=None, error_code=rc.PROPOSER_TIMEOUT,
                latency_ms=(time.time() - t0) * 1000, input_tokens=None, output_tokens=None, raw_text=None,
            )
        if self.mode == MODE_PROVIDER_EXCEPTION_SIMULATED:
            raise RuntimeError("simulated MockProposer provider exception")

        snapshot_id = context_snapshot.get("snapshot_id")
        snapshot_hash = context_snapshot.get("snapshot_hash")
        reference_price = (context_snapshot.get("price") or {}).get("reference_price")
        structure_1h = (context_snapshot.get("structure") or {}).get("1h") or {}
        recent_high = structure_1h.get("recent_high")
        recent_low = structure_1h.get("recent_low")

        if self.mode == MODE_VALID_ABSTAIN:
            payload = {
                "verdict": "ABSTAIN", "direction": "NONE",
                "thesis": "Deterministic mock: abstaining - no real capability claimed, this mode exists to exercise the ABSTAIN path.",
                "supporting_evidence": [], "opposing_evidence": [],
                "entry_reference": None, "invalidation_reference": None, "target_references": [],
                "expected_rr": None, "confidence_label": "NONE",
                "missing_data_flags": [], "reason_codes": [],
                "snapshot_id": snapshot_id, "snapshot_hash": snapshot_hash,
            }
        elif self.mode == MODE_MALFORMED:
            # Correct snapshot binding and direction (so this exercises
            # the schema-validation path specifically, not snapshot-
            # mismatch or wrong-direction) but missing thesis/evidence/
            # confidence - a genuinely malformed content shape.
            payload = {
                "verdict": "PROPOSE", "direction": upstream_direction,
                "snapshot_id": snapshot_id, "snapshot_hash": snapshot_hash,
            }
        elif self.mode == MODE_SNAPSHOT_MISMATCH:
            payload = {
                "verdict": "PROPOSE", "direction": upstream_direction,
                "thesis": "Deterministic mock: valid-shaped output but bound to the wrong snapshot on purpose.",
                "supporting_evidence": ["mock evidence"], "opposing_evidence": [],
                "entry_reference": reference_price, "invalidation_reference": recent_low,
                "target_references": [recent_high] if recent_high else [],
                "expected_rr": 2.0, "confidence_label": "MODERATE",
                "missing_data_flags": [], "reason_codes": [],
                "snapshot_id": "snap_deliberately_wrong", "snapshot_hash": "0" * 64,
            }
        else:  # MODE_VALID_PROPOSE
            payload = {
                "verdict": "PROPOSE", "direction": upstream_direction,
                "thesis": (
                    f"Deterministic mock proposal (no real market-reading capability claimed): "
                    f"upstream direction is {upstream_direction}, reference_price={reference_price}."
                ),
                "supporting_evidence": [f"reference_price={reference_price}", f"recent_high={recent_high}", f"recent_low={recent_low}"],
                "opposing_evidence": [],
                "entry_reference": reference_price,
                "invalidation_reference": recent_low if upstream_direction == "LONG" else recent_high,
                "target_references": [recent_high] if upstream_direction == "LONG" and recent_high else ([recent_low] if recent_low else []),
                "expected_rr": 2.0, "confidence_label": "MODERATE",
                "missing_data_flags": [], "reason_codes": [],
                "snapshot_id": snapshot_id, "snapshot_hash": snapshot_hash,
            }

        return RawProviderResult(
            ok=True, payload=payload, error_code=None,
            latency_ms=(time.time() - t0) * 1000, input_tokens=0, output_tokens=0,
            raw_text=None,
        )
