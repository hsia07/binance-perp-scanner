"""Part D - cost model. Every assumption is a named, config'able constant
here - never a bare number buried in outcome_engine.py's math. This is a
conservative RETAIL TAKER baseline, explicitly NOT a claim about real
BingX/Binance execution quality (fees vary by VIP tier/BNB discount,
slippage varies by order size and book depth at the moment of execution).
"""

import os
from typing import Dict, Optional

# Binance USDⓈ-M base-tier taker fee is 0.05% (0.0005) per side as of this
# writing - a standard, published, conservative (no VIP discount, no BNB
# discount) reference point, not a fitted number.
ENTRY_FEE_RATE = float(os.getenv("V2_ENTRY_FEE_RATE", "0.0005"))
EXIT_FEE_RATE = float(os.getenv("V2_EXIT_FEE_RATE", "0.0005"))

# Slippage: a flat conservative assumption, not measured from real fills
# (this scanner has never placed an order). Explicitly a placeholder for
# a future execution-quality study, not a claim of accuracy.
ENTRY_SLIPPAGE_RATE = float(os.getenv("V2_ENTRY_SLIPPAGE_RATE", "0.0005"))
EXIT_SLIPPAGE_RATE = float(os.getenv("V2_EXIT_SLIPPAGE_RATE", "0.0005"))


def compute_cost(
    entry_price: float,
    exit_price: float,
    funding_paid_received: Optional[float] = None,
) -> Dict[str, float]:
    """All rates are fractions of notional (e.g. 0.0005 = 0.05%), applied
    once at entry and once at exit - a standard one-round-trip taker cost
    estimate. funding_paid_received is signed (positive = cost to the
    position, negative = received) and must be supplied by the caller
    (this module does not know direction/holding-period funding settlement
    count - see outcome_engine.py)."""
    entry_cost = ENTRY_FEE_RATE + ENTRY_SLIPPAGE_RATE
    exit_cost = EXIT_FEE_RATE + EXIT_SLIPPAGE_RATE
    total_cost_fraction = entry_cost + exit_cost

    funding = funding_paid_received or 0.0

    return {
        "entry_fee_rate": ENTRY_FEE_RATE,
        "exit_fee_rate": EXIT_FEE_RATE,
        "entry_slippage_rate": ENTRY_SLIPPAGE_RATE,
        "exit_slippage_rate": EXIT_SLIPPAGE_RATE,
        "total_cost_fraction": total_cost_fraction,
        "funding_cost_fraction": funding,
        "all_in_cost_fraction": total_cost_fraction + funding,
    }
