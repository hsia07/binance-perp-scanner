"""real_proposer_shadow - wires the real OpenAI Proposer + real OpenAI
Blind Critic (multi_agent_decision) into the hourly production scanner as
an isolated, budget-bounded, failure-safe research shadow step.

Never modifies multi_agent_decision's orchestrator/contracts/
reconciliation/audit schema, strict_candidate_gate/*, or
ai_market_context/* - only imports/reads their frozen dicts and
hash-verify functions.

Hard invariant: this package can NEVER produce anything execution-
eligible. Every recorded decision's is_execution_eligible is hardcoded
False, unconditionally, in exactly one place (safety.enforce_shadow_only).
No BingX, no order placement, no position sizing, no Risk Engine
connection, no promotion of Stage1 V2 to production.
"""

from .pipeline import run_shadow_step

__all__ = ["run_shadow_step"]
