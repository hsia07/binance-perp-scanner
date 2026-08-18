"""Independent throttle + per-run request budget for this package's own
candidate-level Binance calls (Part Q). Mirrors the pattern proven by
scanner_v2/calibration/outcome_filler.py after that module's own testing
triggered a real Binance HTTP 418 IP ban - but is a fully separate
implementation, since the outcome filler is a frozen, real-data-validated
experiment this milestone must not touch.

No shared cross-package rate-limit coordinator exists yet (see the Part A
audit) - Stage1 V1/Deep Scan/Stage1 V2/the outcome filler each pace
themselves independently today. Building a single unified budget across
all four is real future work, not attempted here; this module only
guarantees THIS package cannot repeat the same mistake, and stays a
reusable, generic seam (no ai_market_context-specific logic in it) so a
future unification effort has something to consolidate onto.
"""

import os
import time
from dataclasses import dataclass, field
from typing import Callable, TypeVar

T = TypeVar("T")

DEFAULT_THROTTLE_SECONDS = float(os.getenv("AMC_FETCH_THROTTLE_SECONDS", "0.2"))
DEFAULT_MAX_FETCHES_PER_RUN = int(os.getenv("AMC_MAX_FETCHES_PER_RUN", "50"))


@dataclass
class RequestBudget:
    """One instance per snapshot-build run (or per small batch of
    candidates in live verification) - never shared across unrelated runs,
    so a budget exhausted building one candidate's context cannot silently
    starve another."""

    throttle_seconds: float = DEFAULT_THROTTLE_SECONDS
    max_fetches: int = DEFAULT_MAX_FETCHES_PER_RUN
    fetches_used: int = field(default=0, init=False)

    def remaining(self) -> int:
        return max(0, self.max_fetches - self.fetches_used)

    def call(self, fn: Callable[..., T], *args, **kwargs) -> T:
        """Runs fn(*args, **kwargs) as one budgeted network call. Raises
        BudgetExhausted before making the call if the cap is already hit -
        callers must treat that as MISSING data, never retry past it."""
        if self.fetches_used >= self.max_fetches:
            raise BudgetExhausted(f"request budget exhausted ({self.max_fetches} calls)")
        if self.fetches_used > 0:
            time.sleep(self.throttle_seconds)
        self.fetches_used += 1
        return fn(*args, **kwargs)


class BudgetExhausted(Exception):
    pass
