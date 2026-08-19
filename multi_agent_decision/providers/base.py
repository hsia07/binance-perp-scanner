"""Provider-agnostic interface (Part S). Every Proposer/Critic
implementation satisfies this, so PROPOSER_PROVIDER/CRITIC_PROVIDER can be
swapped by adding one adapter file - never by rewriting orchestrator.py,
reconciliation.py, audit.py, hashing.py, or contracts.py.

Providers never raise past this boundary - any failure (timeout, HTTP
error, malformed output, exception) comes back as a RawProviderResult with
ok=False and an error_code, never an uncaught exception.
"""

from abc import ABC, abstractmethod
from typing import Dict, NamedTuple, Optional


class RawProviderResult(NamedTuple):
    ok: bool
    payload: Optional[Dict]     # parsed+validated response dict, or None if ok=False
    error_code: Optional[str]   # a reason_codes.* constant, or None if ok=True
    latency_ms: float
    input_tokens: Optional[int]
    output_tokens: Optional[int]
    raw_text: Optional[str]     # raw provider response text, for audit/replay - never includes the API key


class ProposerProvider(ABC):
    @abstractmethod
    def propose(self, *, context_snapshot: Dict, gate_record: Dict, upstream_direction: str) -> RawProviderResult:
        """Must never raise. Must never itself fetch market data, browse,
        call Binance/BingX, or decide position size/leverage."""
        raise NotImplementedError


class CriticProvider(ABC):
    @abstractmethod
    def blind_review(self, *, context_snapshot: Dict, gate_record: Dict, upstream_direction: str) -> RawProviderResult:
        """Phase 1 - structurally must not receive a proposal argument at
        all (the function signature has none), so it is impossible for a
        caller to accidentally leak one in here."""
        raise NotImplementedError

    @abstractmethod
    def proposal_review(self, *, context_snapshot: Dict, gate_record: Dict, proposal: Dict, blind_result: Dict) -> RawProviderResult:
        """Phase 2 - now has access to the proposal and the phase-1 blind
        result."""
        raise NotImplementedError
