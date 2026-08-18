"""Shadow record schema + forward-validation hooks (Part I). Every forward-
return field is None this milestone - no historical outcome data exists
yet, and fabricating numbers would violate the "don't fake results"
instruction. This only establishes the schema so a future milestone can
fill it in once enough wall-clock time has passed to observe real forward
returns.
"""

from typing import Any, Dict, Optional


class FrozenDict(dict):
    """Same pattern as decision_snapshot.schema.FrozenDict, duplicated
    (not imported) to keep scanner_v2 fully self-contained/isolated."""

    __slots__ = ()

    def _immutable(self, *_a, **_k):
        raise TypeError("V2 shadow record is immutable")

    __setitem__ = _immutable
    __delitem__ = _immutable
    clear = _immutable
    pop = _immutable
    popitem = _immutable
    setdefault = _immutable
    update = _immutable


def _deep_freeze(obj: Any) -> Any:
    if isinstance(obj, dict):
        return FrozenDict({k: _deep_freeze(v) for k, v in obj.items()})
    if isinstance(obj, list):
        return tuple(_deep_freeze(v) for v in obj)
    return obj


FORWARD_RETURN_FIELDS = (
    "return_15m", "return_1h", "return_4h", "return_12h", "return_24h",
    "mfe", "mae",
    "gross_return", "fees", "estimated_slippage", "funding",
    "net_return", "r_multiple",
)


def empty_forward_return_record() -> Dict[str, Optional[float]]:
    """All None - schema/logging hook only, per instructions not to
    fabricate results without real historical data."""
    return {field: None for field in FORWARD_RETURN_FIELDS}


def build_shadow_record(
    symbol: str,
    candidate_timestamp: str,
    old_trigger: bool,
    old_trigger_reason: list,
    scores: Dict,
    candidate_status: str,
    direction: Optional[str],
    setup_family: str,
    execution_gate: str,
    data_quality: Dict,
    reason_codes: list,
) -> Dict:
    record = {
        "symbol": symbol,
        "candidate_timestamp": candidate_timestamp,  # set once, never overwritten
        "old_trigger": old_trigger,
        "old_trigger_reason": list(old_trigger_reason),
        "v2_long_score": scores["long_score"],
        "v2_short_score": scores["short_score"],
        "v2_direction": direction,
        "v2_feature_components": dict(scores["components"]),
        "execution_gate": execution_gate,
        "candidate_status": candidate_status,
        "setup_family": setup_family,
        "data_quality": dict(data_quality),
        "reason_codes": list(reason_codes),
        "forward_validation": empty_forward_return_record(),
    }
    return _deep_freeze(record)
