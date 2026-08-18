"""CandidateSelectorV1 (STEP 4).

Deterministic selection of which scanner candidates are eligible to become
FrozenDecisionSnapshotV1 records. No LLM is involved in selection - this is
pure, replayable Python over the artifact's own "candidates" list.

V1 policy (see docstring on select() for the reasoning):
  - Only decision in {LONG, SHORT} is eligible. WATCH/VETO/NO_TRADE/N8 are
    never eligible, full stop.
  - Ranking key: LONG sorts by score descending, SHORT sorts by score
    ascending (in this scanner's scoring model, score > 60 is LONG and
    higher is stronger; score < 40 is SHORT and lower is stronger).
  - Tie-break: symbol ascending (pure string compare) - fully deterministic,
    no reliance on dict/insertion order.
  - candidate_cap defaults to None (unlimited): V1 sends every eligible
    directional candidate, because the scanner's own RR/ATR/veto gates
    already keep the eligible pool small (tens, not hundreds, out of the
    full universe). A cap is provided for future use once an LLM cost
    budget exists; when set, it is split across LONG/SHORT proportionally
    to each side's eligible pool size (largest-remainder rounding), never
    by loosening the scanner's own thresholds to "fill" a quota.
"""

from typing import Dict, List, Optional

ELIGIBLE_DECISIONS = {"LONG", "SHORT"}


def _rank_key(candidate: Dict, direction: str):
    score = candidate.get("decision", {}).get("score", 0)
    symbol = candidate.get("symbol", "")
    # Python sort is stable and ascending; encode "stronger first" for both
    # directions as an ascending sort key so one sort call handles both.
    primary = -score if direction == "LONG" else score
    return (primary, symbol)


def _largest_remainder_split(total_cap: int, pool_sizes: Dict[str, int]) -> Dict[str, int]:
    """Deterministic proportional integer allocation of total_cap across
    pool_sizes, capped per-side at that side's actual pool size."""
    total_pool = sum(pool_sizes.values())
    if total_pool == 0 or total_cap <= 0:
        return {k: 0 for k in pool_sizes}

    effective_cap = min(total_cap, total_pool)

    raw = {k: (effective_cap * n / total_pool) for k, n in pool_sizes.items()}
    floors = {k: min(int(v), pool_sizes[k]) for k, v in raw.items()}
    remainder = effective_cap - sum(floors.values())

    # Distribute the remainder deterministically: largest fractional part
    # first, tie-broken by key name ascending.
    fractional = sorted(
        ((k, raw[k] - floors[k]) for k in pool_sizes if floors[k] < pool_sizes[k]),
        key=lambda kv: (-kv[1], kv[0]),
    )
    i = 0
    while remainder > 0 and fractional:
        k = fractional[i % len(fractional)][0]
        if floors[k] < pool_sizes[k]:
            floors[k] += 1
            remainder -= 1
        i += 1
        if i > 10_000:  # defensive: cannot happen given the invariants above
            break

    return floors


def select(
    artifact: Dict,
    candidate_cap: Optional[int] = None,
) -> List[Dict]:
    """Return the deterministically ranked, capped list of eligible
    candidate records (the raw dicts from artifact["candidates"], not yet
    converted to FrozenDecisionSnapshotV1). Empty list means NO_CANDIDATE -
    that is a legal, expected outcome, not an error.
    """
    all_candidates = artifact.get("candidates") or []

    longs = [c for c in all_candidates if c.get("decision", {}).get("decision") == "LONG"]
    shorts = [c for c in all_candidates if c.get("decision", {}).get("decision") == "SHORT"]

    longs.sort(key=lambda c: _rank_key(c, "LONG"))
    shorts.sort(key=lambda c: _rank_key(c, "SHORT"))

    if candidate_cap is None:
        return longs + shorts

    allocation = _largest_remainder_split(candidate_cap, {"LONG": len(longs), "SHORT": len(shorts)})
    return longs[: allocation["LONG"]] + shorts[: allocation["SHORT"]]
