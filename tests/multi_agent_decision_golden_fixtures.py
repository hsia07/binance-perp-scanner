"""Deterministic fixture builders for multi_agent_decision. Reuses
strict_candidate_gate's own proven golden-fixture pattern (same
FakeBinanceClient, same fixed timestamps) to build a real (gate_record,
context_snapshot) bundle - the exact input shape run_multi_agent_decision
expects - without any live network call.
"""

from typing import Dict, Tuple

from ai_market_context import builder as amc_builder
from ai_market_context import identity as amc_identity
from strict_candidate_gate import evaluate_candidate, identity_adapter
from tests.strict_candidate_gate_golden_fixtures import GOLDEN_BUILDERS as SCG_GOLDEN_BUILDERS


def build_bundle(fixture_name: str) -> Tuple[Dict, str]:
    """Returns (bundle, upstream_direction) where bundle =
    {"gate_record":..., "context_snapshot":...} - a real, internally
    consistent, hash-verifiable pair built the same way the real pipeline
    would build one."""
    raw, source_hint, kwargs = SCG_GOLDEN_BUILDERS[fixture_name]()
    gate_record = evaluate_candidate(raw, source_hint, **kwargs)

    identity = identity_adapter.resolve_identity(raw, source_hint)
    if source_hint == identity_adapter.SOURCE_V2_SHADOW:
        origin_trace = amc_identity.extract_v2_trace(raw)
    else:
        origin_trace = amc_identity.extract_v1_trace(raw)
    context_snapshot = amc_builder.build_ai_market_context(
        identity, origin_trace, kwargs["client"],
        budget=kwargs["context_budget"], snapshot_timestamp=kwargs["context_snapshot_timestamp"],
    )
    bundle = {"gate_record": gate_record, "context_snapshot": context_snapshot}
    return bundle, identity.direction


BUNDLE_NAMES = ["v2_long_clean_pass", "v2_short_clean_pass", "v1_long_clean_pass"]
