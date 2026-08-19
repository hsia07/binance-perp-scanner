"""Versioned OpenAI pricing table (Part N) - kept separate from config.py
so a pricing update is a tracked, versioned change, never a silent
constant edit. The API itself does not return a dollar cost, only token
counts, so estimated cost is always a documented estimate, not a billed
truth.

Prices as of this milestone's construction (2026-08), USD per 1,000
tokens, from OpenAI's published pricing. Update PRICING_TABLE_VERSION
whenever this table changes.
"""

from typing import Optional

PRICING_TABLE_VERSION = "v1"

# {model: {"input_per_1k": USD, "output_per_1k": USD}}
PRICING = {
    "gpt-4o-mini": {"input_per_1k": 0.00015, "output_per_1k": 0.0006},
    "gpt-4o": {"input_per_1k": 0.0025, "output_per_1k": 0.01},
    "gpt-4.1-mini": {"input_per_1k": 0.0004, "output_per_1k": 0.0016},
}


def estimate_cost_usd(model: str, input_tokens: Optional[int], output_tokens: Optional[int]) -> Optional[float]:
    """Returns None (never a fabricated 0.0) if the model isn't in the
    priced table or token counts are missing - an unpriced call is
    reported as unknown cost, not silently free."""
    if model not in PRICING or input_tokens is None or output_tokens is None:
        return None
    rates = PRICING[model]
    cost = (input_tokens / 1000.0) * rates["input_per_1k"] + (output_tokens / 1000.0) * rates["output_per_1k"]
    return round(cost, 6)
