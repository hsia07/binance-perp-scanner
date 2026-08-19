"""Replay providers (Part P) - reconstruct a reconciliation result from
previously-saved raw provider responses, without calling any API again.
Fit the same provider-agnostic interface as every other provider (built
the same way, passed into the same orchestrator entry point) rather than
being a separate code path bolted onto orchestrator.py.
"""

import time
from typing import Dict

from .base import CriticProvider, ProposerProvider, RawProviderResult


def _to_result(recorded) -> RawProviderResult:
    """recorded may already be a RawProviderResult, or a plain dict with
    the same fields (e.g. loaded back from a saved artifact)."""
    if isinstance(recorded, RawProviderResult):
        return recorded
    return RawProviderResult(
        ok=recorded.get("ok", True),
        payload=recorded.get("payload"),
        error_code=recorded.get("error_code"),
        latency_ms=recorded.get("latency_ms", 0.0),
        input_tokens=recorded.get("input_tokens"),
        output_tokens=recorded.get("output_tokens"),
        raw_text=recorded.get("raw_text"),
    )


class ReplayProposer(ProposerProvider):
    def __init__(self, recorded_response):
        self.provider_name = "REPLAY"
        self.model_name = "replay"
        self._recorded = recorded_response

    def propose(self, *, context_snapshot: Dict, gate_record: Dict, upstream_direction: str) -> RawProviderResult:
        return _to_result(self._recorded)


class ReplayCritic(CriticProvider):
    def __init__(self, recorded_blind, recorded_review):
        self.provider_name = "REPLAY"
        self.model_name = "replay"
        self._recorded_blind = recorded_blind
        self._recorded_review = recorded_review

    def blind_review(self, *, context_snapshot: Dict, gate_record: Dict, upstream_direction: str) -> RawProviderResult:
        return _to_result(self._recorded_blind)

    def proposal_review(self, *, context_snapshot: Dict, gate_record: Dict, proposal: Dict, blind_result: Dict) -> RawProviderResult:
        return _to_result(self._recorded_review)
