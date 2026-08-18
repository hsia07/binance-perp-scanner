"""Per-run routing-admission budget (Part L) - governs how many candidates
this run pays the cost of building an ai_market_context snapshot for.
Deliberately separate from, and layered above, ai_market_context's own
per-build RequestBudget (ai_market_context/rate_limit.py), which keeps
throttling each individual build's own Binance calls exactly as before,
untouched. This module makes zero Binance calls itself.
"""

from dataclasses import dataclass, field
from typing import List, Tuple

from . import config


@dataclass
class RoutingBudget:
    max_builds: int = config.MAX_CONTEXT_BUILDS_PER_RUN
    used: int = field(default=0, init=False)

    def remaining(self) -> int:
        return max(0, self.max_builds - self.used)

    def try_admit_one(self) -> bool:
        """Call once per candidate actually about to have a context built.
        Returns False (and does not increment) once the budget is spent -
        the caller must treat that as DEFERRED, never crash or retry past
        it."""
        if self.used >= self.max_builds:
            return False
        self.used += 1
        return True

    def admit(self, candidates: List) -> Tuple[List, List]:
        """candidates: list of CandidateIdentity (or anything with
        .candidate_timestamp / .candidate_event_id). Deterministic FIFO
        ordering by candidate_timestamp ascending, tie-broken by
        candidate_event_id - the only universally-available, non-alpha,
        deterministic ordering field every candidate carries. Returns
        (admitted, deferred), both preserving that same deterministic
        order."""
        ordered = sorted(candidates, key=lambda c: (c.candidate_timestamp, c.candidate_event_id))
        admitted, deferred = [], []
        for candidate in ordered:
            if self.try_admit_one():
                admitted.append(candidate)
            else:
                deferred.append(candidate)
        return admitted, deferred
