"""multi_agent_decision - a provider-agnostic Proposer -> Blind Critic ->
Reconciliation pipeline for AI_READY/SHADOW_AI_READY candidates.

Answers "should this candidate's proposal survive independent scrutiny?"
- never places an order, sizes a position, sets leverage, or connects to
BingX/a Risk Engine. PASS here never means edge; it only certifies the
pipeline itself ran deterministically, safely, and auditably.

Never modifies scanner_v2/* scoring, strict_candidate_gate/* semantics,
or ai_market_context/* schema - only imports/reads their already-produced
frozen dicts and hash-verify functions. Never imports an LLM SDK outside
providers/, never imports BingX/Binance trading endpoints, never enables
tool calls to the OpenAI API.
"""

from .orchestrator import run_multi_agent_decision
from .hashing import SCHEMA_VERSION
from . import reason_codes

__all__ = ["run_multi_agent_decision", "SCHEMA_VERSION", "reason_codes"]
