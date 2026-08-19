"""Anthropic Proposer - interface/stub only this milestone (Part S). Proves
the provider abstraction is swappable (PROPOSER_PROVIDER=ANTHROPIC) without
touching orchestrator.py/reconciliation.py/audit.py/hashing.py/contracts.py.
No `anthropic` package import, no network call, no real capability - the
body immediately returns a not-implemented failure so a caller who
mistakenly selects this provider fails closed rather than silently getting
mock behavior.
"""

import time
from typing import Dict

from .base import ProposerProvider, RawProviderResult


class AnthropicProposer(ProposerProvider):
    def __init__(self, model: str = "claude-not-configured"):
        self.provider_name = "ANTHROPIC"
        self.model_name = model

    def propose(self, *, context_snapshot: Dict, gate_record: Dict, upstream_direction: str) -> RawProviderResult:
        t0 = time.time()
        return RawProviderResult(
            ok=False, payload=None, error_code="PROVIDER_NOT_IMPLEMENTED",
            latency_ms=(time.time() - t0) * 1000, input_tokens=None, output_tokens=None, raw_text=None,
        )
