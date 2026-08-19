"""Thin wrappers implementing multi_agent_decision's own ProposerProvider/
CriticProvider ABCs, forwarding every call to a wrapped inner provider
EXACTLY ONCE and stashing the raw RawProviderResult for the caller to read
back after run_multi_agent_decision returns. This is how per-stage cost/
token telemetry is captured without touching orchestrator.py at all - the
orchestrator calls these wrappers completely unaware they're wrappers, and
each wrapper call reaches the real inner provider exactly once, so no API
call is ever duplicated or its cost double-counted.

Never swallow exceptions from the wrapped provider - both OpenAICritic-
Provider and OpenAIProposerProvider already fail closed internally
(return RawProviderResult(ok=False,...) rather than raising), so a
wrapper-level try/except here would be redundant and could mask a real
provider-contract violation instead of surfacing it.
"""

from typing import Dict, Optional

from multi_agent_decision.providers.base import CriticProvider, ProposerProvider, RawProviderResult


class TelemetryProposer(ProposerProvider):
    def __init__(self, inner: ProposerProvider):
        self._inner = inner
        self.provider_name = inner.provider_name
        self.model_name = inner.model_name
        self.call_count = 0
        self.last_result: Optional[RawProviderResult] = None

    def propose(self, *, context_snapshot: Dict, gate_record: Dict, upstream_direction: str) -> RawProviderResult:
        self.call_count += 1
        result = self._inner.propose(context_snapshot=context_snapshot, gate_record=gate_record, upstream_direction=upstream_direction)
        self.last_result = result
        return result


class TelemetryCritic(CriticProvider):
    def __init__(self, inner: CriticProvider):
        self._inner = inner
        self.provider_name = inner.provider_name
        self.model_name = inner.model_name
        self.blind_call_count = 0
        self.review_call_count = 0
        self.last_blind_result: Optional[RawProviderResult] = None
        self.last_review_result: Optional[RawProviderResult] = None

    def blind_review(self, *, context_snapshot: Dict, gate_record: Dict, upstream_direction: str) -> RawProviderResult:
        self.blind_call_count += 1
        result = self._inner.blind_review(context_snapshot=context_snapshot, gate_record=gate_record, upstream_direction=upstream_direction)
        self.last_blind_result = result
        return result

    def proposal_review(self, *, context_snapshot: Dict, gate_record: Dict, proposal: Dict, blind_result: Dict) -> RawProviderResult:
        self.review_call_count += 1
        result = self._inner.proposal_review(context_snapshot=context_snapshot, gate_record=gate_record, proposal=proposal, blind_result=blind_result)
        self.last_review_result = result
        return result
