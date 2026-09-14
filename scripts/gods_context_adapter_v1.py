#!/usr/bin/env python3
"""Audit-only adapter from ai_market_context_v1 to the six-Gods contract.

The adapter never invents absent values.  Each required input is labelled
DIRECT, DERIVED, or UNWIRED.  A caller may evaluate the Gods overlay only when
``ready`` is true; otherwise this module returns an inspectable coverage report.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
from typing import Any


REQUIRED_FIELDS = (
    "candidate_direction", "breadth_up_fraction", "realized_vol_z",
    "correlation_shock_abs", "regime_input_age_seconds",
    "structure_direction_score", "entry_range_position", "barrier_distance_atr",
    "spread_bps", "depth_usd", "volume_confirmation_ratio",
    "risk_r", "stop_distance_atr", "cost_adjusted_expectancy_r", "open_risk_r",
    "risk_snapshot_age_seconds", "funding_rate_8h", "oi_change_4h", "basis_bps",
    "positioning_z", "funding_cost_r", "genome_hash", "registered_genome_hash",
    "strategy_version", "registered_strategy_version",
)


def _get(value: Any, *path: str) -> Any:
    for key in path:
        if not isinstance(value, dict) or key not in value:
            return None
        value = value[key]
    return value


def _finite(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _canonical_hash(value: Any) -> str:
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
    return hashlib.sha256(raw).hexdigest()


def _direct(value: Any, source: str) -> dict:
    return {"status": "DIRECT", "value": value, "source": source}


def _derived(value: Any, source: str, formula: str) -> dict:
    return {"status": "DERIVED", "value": value, "source": source, "formula": formula}


def _unwired(reason: str) -> dict:
    return {"status": "UNWIRED", "value": None, "reason": reason}


def _parse_utc(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(timezone.utc)


def _trusted_supplement(source: dict, anchor: datetime | None, *, timed: bool) -> bool:
    digest = source.get("_source_sha256")
    if not isinstance(digest, str) or len(digest) != 64:
        return False
    try:
        int(digest, 16)
    except ValueError:
        return False
    if not timed:
        return True
    as_of = _parse_utc(source.get("_as_of"))
    return anchor is not None and as_of is not None and as_of <= anchor


def adapt(snapshot: dict, *, strategy_identity: dict | None = None,
          portfolio_state: dict | None = None) -> dict:
    """Return a field-level readiness report and a partial evaluator payload."""
    fields = {name: _unwired("no causal source mapped") for name in REQUIRED_FIELDS}
    direction = _get(snapshot, "candidate", "direction")
    if direction in ("LONG", "SHORT"):
        fields["candidate_direction"] = _direct(direction, "candidate.direction")

    price = _get(snapshot, "price", "reference_price")
    high = _get(snapshot, "structure", "15m", "recent_high")
    low = _get(snapshot, "structure", "15m", "recent_low")
    atr = _get(snapshot, "volatility", "15m", "atr")
    if all(_finite(x) for x in (price, high, low)) and high > low:
        position = (price - low) / (high - low)
        fields["entry_range_position"] = _derived(
            position, "price.reference_price + structure.15m.recent_high/recent_low",
            "(reference_price - recent_low) / (recent_high - recent_low)")
    if all(_finite(x) for x in (price, high, low, atr)) and atr > 0 and direction in ("LONG", "SHORT"):
        barrier = max(0.0, (high - price) / atr) if direction == "LONG" else max(0.0, (price - low) / atr)
        fields["barrier_distance_atr"] = _derived(
            barrier, "price.reference_price + structure.15m + volatility.15m.atr",
            "LONG: max(0,recent_high-price)/ATR; SHORT: max(0,price-recent_low)/ATR")

    spread = _get(snapshot, "liquidity", "execution_context", "spread_bps")
    if _finite(spread):
        fields["spread_bps"] = _direct(spread, "liquidity.execution_context.spread_bps")
    mid = _get(snapshot, "liquidity", "execution_context", "mid")
    depth_qty = _get(snapshot, "liquidity", "execution_context", "depth_within_bps", "10bps", "total_qty")
    if _finite(mid) and _finite(depth_qty) and mid >= 0 and depth_qty >= 0:
        fields["depth_usd"] = _derived(mid * depth_qty,
            "liquidity.execution_context.depth_within_bps.10bps.total_qty + mid",
            "10bps total base quantity * mid price")
    rvol = _get(snapshot, "volume", "15m", "rvol")
    if _finite(rvol):
        fields["volume_confirmation_ratio"] = _direct(rvol, "volume.15m.rvol")

    funding = _get(snapshot, "positioning", "funding", "current_funding_rate")
    if _finite(funding):
        fields["funding_rate_8h"] = _direct(funding, "positioning.funding.current_funding_rate")
    oi = _get(snapshot, "positioning", "oi_change_pct", "4h")
    if _finite(oi):
        fields["oi_change_4h"] = _direct(oi, "positioning.oi_change_pct.4h")
    mark, index = _get(snapshot, "price", "mark_price"), _get(snapshot, "price", "index_price")
    if _finite(mark) and _finite(index) and index != 0:
        fields["basis_bps"] = _derived((mark - index) / index * 10_000,
            "price.mark_price + price.index_price", "(mark_price-index_price)/index_price*10000")

    anchor = _parse_utc(snapshot.get("snapshot_timestamp"))
    supplements = ((portfolio_state or {}, (
        "risk_r", "stop_distance_atr", "cost_adjusted_expectancy_r", "open_risk_r",
        "risk_snapshot_age_seconds", "funding_cost_r"), True), (strategy_identity or {}, (
        "genome_hash", "registered_genome_hash", "strategy_version", "registered_strategy_version"), False))
    for source, allowed, timed in supplements:
        if not _trusted_supplement(source, anchor, timed=timed):
            continue
        for name in allowed:
            value = source.get(name)
            valid = isinstance(value, str) and bool(value) if name.endswith("hash") or "version" in name else _finite(value)
            if valid:
                fields[name] = _direct(value, f"caller_frozen.{name}")

    payload = {name: item["value"] for name, item in fields.items() if item["status"] != "UNWIRED"}
    missing = [name for name, item in fields.items() if item["status"] == "UNWIRED"]
    direct = sum(item["status"] == "DIRECT" for item in fields.values())
    derived = sum(item["status"] == "DERIVED" for item in fields.values())
    report = {
        "schema_version": "gods_context_adapter_v1",
        "source_snapshot_id": snapshot.get("snapshot_id"),
        "source_snapshot_hash": snapshot.get("snapshot_hash"),
        "ready": not missing,
        "coverage": {"required": len(REQUIRED_FIELDS), "direct": direct,
                     "derived": derived, "unwired": len(missing)},
        "missing_fields": missing,
        "fields": fields,
        "partial_evaluator_input": payload,
    }
    report["report_sha256"] = _canonical_hash(report)
    return report


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = adapt(json.loads(args.snapshot.read_text(encoding="utf-8")))
    rendered = json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered, encoding="utf-8")
    else:
        print(rendered, end="")


if __name__ == "__main__":
    main()
