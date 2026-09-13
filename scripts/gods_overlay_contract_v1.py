#!/usr/bin/env python3
"""Deterministic v16 six-agent overlay contract.

Research-only evaluator. It is deliberately strict about causal timestamps,
typed numeric inputs, direction, identity, and report hashes.
"""
from __future__ import annotations

import hashlib
import json
import math
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any

SPEC_VERSION = "universal_factor_zoo_v16_gods_overlay_prereg_v2"
DECISIONS = ("ALLOW", "VETO", "UNKNOWN")
AGENTS = (
    "MarketRegimeAI",
    "TechnicalStructureAI",
    "LiquidityFlowAI",
    "RiskGuardAI",
    "FuturesPositionAI",
    "StrategyReviewAI",
)
HARD_AGENTS = {"RiskGuardAI", "FuturesPositionAI", "StrategyReviewAI"}


@dataclass(frozen=True)
class Report:
    agent: str
    spec_version: str
    decision: str
    hard_veto: bool
    reasons: tuple[str, ...]
    input_time_bounds: tuple[str, str]
    input_sha256: str
    generated_at: str


def _parse_ts(value: Any, field: str) -> datetime:
    if not isinstance(value, str):
        raise ValueError(f"{field} must be an ISO-8601 string")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{field} is not valid ISO-8601") from exc
    if parsed.tzinfo is None:
        raise ValueError(f"{field} must include a timezone")
    return parsed.astimezone(timezone.utc)


def _validate_context(ctx: dict[str, Any]) -> tuple[str, str]:
    required = ("anchor_ts", "generated_at", "input_time_bounds")
    missing = [key for key in required if key not in ctx]
    if missing:
        raise ValueError(f"missing context fields: {','.join(missing)}")
    anchor = _parse_ts(ctx["anchor_ts"], "anchor_ts")
    generated = _parse_ts(ctx["generated_at"], "generated_at")
    bounds = ctx["input_time_bounds"]
    if not isinstance(bounds, (list, tuple)) or len(bounds) != 2:
        raise ValueError("input_time_bounds must contain exactly two timestamps")
    start = _parse_ts(bounds[0], "input_time_bounds[0]")
    end = _parse_ts(bounds[1], "input_time_bounds[1]")
    if start > end:
        raise ValueError("input_time_bounds start is after end")
    if end > anchor:
        raise ValueError("feature input ends after anchor_ts")
    if generated < anchor:
        raise ValueError("generated_at is before anchor_ts")
    return (str(bounds[0]), str(bounds[1]))


def _canonical_hash(agent: str, inputs: Any, ctx: dict[str, Any]) -> str:
    payload = {
        "agent": agent,
        "spec_version": SPEC_VERSION,
        "inputs": inputs,
        "anchor_ts": ctx["anchor_ts"],
        "input_time_bounds": list(ctx["input_time_bounds"]),
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(raw).hexdigest()


def _report(
    agent: str,
    decision: str,
    reasons: list[str],
    inputs: Any,
    ctx: dict[str, Any],
) -> Report:
    if decision not in DECISIONS:
        raise ValueError(f"invalid decision: {decision}")
    bounds = _validate_context(ctx)
    return Report(
        agent=agent,
        spec_version=SPEC_VERSION,
        decision=decision,
        hard_veto=agent in HARD_AGENTS and decision == "VETO",
        reasons=tuple(reasons),
        input_time_bounds=bounds,
        input_sha256=_canonical_hash(agent, inputs, ctx),
        generated_at=ctx["generated_at"],
    )


def _unknown(agent: str, missing: list[str], inputs: Any, ctx: dict[str, Any]) -> Report:
    return _report(
        agent,
        "UNKNOWN",
        [f"missing_or_invalid:{item}" for item in missing],
        inputs,
        ctx,
    )


def _missing_or_wrong_type(
    x: dict[str, Any], fields: tuple[str, ...], numeric: tuple[str, ...] = ()
) -> list[str]:
    missing = [field for field in fields if field not in x]
    wrong = [
        field
        for field in numeric
        if field in x and (
            isinstance(x[field], bool)
            or not isinstance(x[field], (int, float))
            or not math.isfinite(x[field])
        )
    ]
    return missing + [f"{field}_type" for field in wrong]


def _agent_inputs(x: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        "MarketRegimeAI": {
            key: x.get(key)
            for key in (
                "candidate_direction",
                "breadth_up_fraction",
                "realized_vol_z",
                "correlation_shock_abs",
                "regime_input_age_seconds",
            )
        },
        "TechnicalStructureAI": {
            key: x.get(key)
            for key in (
                "candidate_direction",
                "structure_direction_score",
                "entry_range_position",
                "barrier_distance_atr",
            )
        },
        "LiquidityFlowAI": {
            key: x.get(key)
            for key in ("spread_bps", "depth_usd", "volume_confirmation_ratio")
        },
        "RiskGuardAI": {
            key: x.get(key)
            for key in (
                "risk_r",
                "stop_distance_atr",
                "cost_adjusted_expectancy_r",
                "open_risk_r",
                "risk_snapshot_age_seconds",
            )
        },
        "FuturesPositionAI": {
            key: x.get(key)
            for key in (
                "funding_rate_8h",
                "oi_change_4h",
                "basis_bps",
                "positioning_z",
                "funding_cost_r",
                "candidate_direction",
            )
        },
    }


def run_agents(x: dict[str, Any], ctx: dict[str, Any]) -> list[Report]:
    _validate_context(ctx)
    if not isinstance(x, dict):
        raise ValueError("candidate input must be a dictionary")
    payloads = _agent_inputs(x)
    out: list[Report] = []

    required = (
        "candidate_direction",
        "breadth_up_fraction",
        "realized_vol_z",
        "correlation_shock_abs",
        "regime_input_age_seconds",
    )
    missing = _missing_or_wrong_type(
        x,
        required,
        ("breadth_up_fraction", "realized_vol_z", "correlation_shock_abs", "regime_input_age_seconds"),
    )
    direction = x.get("candidate_direction")
    if direction not in ("LONG", "SHORT"):
        missing.append("candidate_direction")
    if missing:
        out.append(_unknown("MarketRegimeAI", sorted(set(missing)), payloads["MarketRegimeAI"], ctx))
    elif x["regime_input_age_seconds"] > 3600:
        out.append(_unknown("MarketRegimeAI", ["stale_regime_inputs"], payloads["MarketRegimeAI"], ctx))
    elif (
        x["realized_vol_z"] >= 3.0
        or abs(x["correlation_shock_abs"]) >= 0.35
    ):
        out.append(_report("MarketRegimeAI", "VETO", ["hostile_shock"], payloads["MarketRegimeAI"], ctx))
    elif x["breadth_up_fraction"] > 0.60:
        decision = "ALLOW" if direction == "LONG" else "VETO"
        reason = "bull_regime" if decision == "ALLOW" else "bearish_direction_conflict"
        out.append(_report("MarketRegimeAI", decision, [reason], payloads["MarketRegimeAI"], ctx))
    elif x["breadth_up_fraction"] < 0.40:
        decision = "ALLOW" if direction == "SHORT" else "VETO"
        reason = "bear_regime" if decision == "ALLOW" else "bullish_direction_conflict"
        out.append(_report("MarketRegimeAI", decision, [reason], payloads["MarketRegimeAI"], ctx))
    else:
        out.append(_report("MarketRegimeAI", "VETO", ["neutral_regime_no_trade"], payloads["MarketRegimeAI"], ctx))

    required = ("candidate_direction", "structure_direction_score", "entry_range_position", "barrier_distance_atr")
    missing = _missing_or_wrong_type(
        x,
        required,
        ("structure_direction_score", "entry_range_position", "barrier_distance_atr"),
    )
    if x.get("candidate_direction") not in ("LONG", "SHORT"):
        missing.append("candidate_direction")
    if missing:
        out.append(_unknown("TechnicalStructureAI", sorted(set(missing)), payloads["TechnicalStructureAI"], ctx))
    else:
        aligned = (
            (direction == "LONG" and x["structure_direction_score"] > 0)
            or (direction == "SHORT" and x["structure_direction_score"] < 0)
        )
        bad_range = not 0.0 <= x["entry_range_position"] <= 1.0 or 0.35 <= x["entry_range_position"] <= 0.65
        blocked = not aligned or bad_range or x["barrier_distance_atr"] < 1.0
        out.append(_report("TechnicalStructureAI", "VETO" if blocked else "ALLOW",
                           ["structure_conflict"] if blocked else ["structure_ok"],
                           payloads["TechnicalStructureAI"], ctx))

    required = ("spread_bps", "depth_usd", "volume_confirmation_ratio")
    missing = _missing_or_wrong_type(x, required, required)
    if missing:
        out.append(_unknown("LiquidityFlowAI", sorted(set(missing)), payloads["LiquidityFlowAI"], ctx))
    else:
        blocked = (
            x["spread_bps"] > 20.0
            or x["depth_usd"] < 100000.0
            or x["volume_confirmation_ratio"] < 1.20
        )
        out.append(_report("LiquidityFlowAI", "VETO" if blocked else "ALLOW",
                           ["liquidity_or_flow_block"] if blocked else ["flow_ok"],
                           payloads["LiquidityFlowAI"], ctx))

    required = ("risk_r", "stop_distance_atr", "cost_adjusted_expectancy_r", "open_risk_r", "risk_snapshot_age_seconds")
    missing = _missing_or_wrong_type(x, required, required)
    if missing:
        out.append(_unknown("RiskGuardAI", sorted(set(missing)), payloads["RiskGuardAI"], ctx))
    else:
        blocked = (
            x["risk_r"] > 1.0
            or not 0.5 <= x["stop_distance_atr"] <= 3.0
            or x["cost_adjusted_expectancy_r"] <= 0.0
            or x["open_risk_r"] > 3.0
            or x["risk_snapshot_age_seconds"] > 300
        )
        out.append(_report("RiskGuardAI", "VETO" if blocked else "ALLOW",
                           ["risk_guard_block"] if blocked else ["risk_ok"],
                           payloads["RiskGuardAI"], ctx))

    required = ("funding_rate_8h", "oi_change_4h", "basis_bps", "positioning_z", "funding_cost_r", "candidate_direction")
    missing = _missing_or_wrong_type(
        x,
        required,
        ("funding_rate_8h", "oi_change_4h", "basis_bps", "positioning_z", "funding_cost_r"),
    )
    if x.get("candidate_direction") not in ("LONG", "SHORT"):
        missing.append("candidate_direction")
    if missing:
        out.append(_unknown("FuturesPositionAI", sorted(set(missing)), payloads["FuturesPositionAI"], ctx))
    else:
        crowded = (
            abs(x["positioning_z"]) >= 2.0
            and abs(x["funding_rate_8h"]) >= 0.0015
            and ((direction == "LONG" and x["positioning_z"] > 0 and x["funding_rate_8h"] > 0)
                 or (direction == "SHORT" and x["positioning_z"] < 0 and x["funding_rate_8h"] < 0))
        )
        blocked = x["funding_cost_r"] > 0.05 or crowded
        out.append(_report("FuturesPositionAI", "VETO" if blocked else "ALLOW",
                           ["futures_context_block"] if blocked else ["futures_context_ok"],
                           payloads["FuturesPositionAI"], ctx))

    prior = out.copy()
    identity_fields = ("genome_hash", "registered_genome_hash", "strategy_version", "registered_strategy_version")
    identity_missing = [field for field in identity_fields if field not in x or not isinstance(x[field], str) or not x[field]]
    expected_agents = set(AGENTS[:-1])
    actual_agents = {r.agent for r in prior}
    valid_hashes = all(
        r.spec_version == SPEC_VERSION
        and r.input_time_bounds == tuple(ctx["input_time_bounds"])
        and r.input_sha256 == _canonical_hash(r.agent, payloads[r.agent], ctx)
        for r in prior
    )
    review_inputs = {key: x.get(key) for key in identity_fields}
    if identity_missing:
        out.append(_unknown("StrategyReviewAI", identity_missing, review_inputs, ctx))
    elif actual_agents != expected_agents or len(prior) != 5:
        out.append(_report("StrategyReviewAI", "VETO", ["agent_report_missing"], review_inputs, ctx))
    elif not valid_hashes or _parse_ts(ctx["anchor_ts"], "anchor_ts") > _parse_ts(ctx["generated_at"], "generated_at"):
        out.append(_report("StrategyReviewAI", "VETO", ["input_hash_or_timestamp_violation"], review_inputs, ctx))
    elif x["genome_hash"] != x["registered_genome_hash"] or x["strategy_version"] != x["registered_strategy_version"]:
        out.append(_report("StrategyReviewAI", "VETO", ["strategy_identity_mismatch"], review_inputs, ctx))
    else:
        out.append(_report("StrategyReviewAI", "ALLOW", ["review_ok"], review_inputs, ctx))
    return out


def arbitrate(reports: list[Report]) -> dict[str, Any]:
    if len(reports) != 6 or {r.agent for r in reports} != set(AGENTS):
        raise ValueError("exactly one report per agent is required")
    hard = [r for r in reports if r.hard_veto]
    unknown = [r for r in reports if r.decision == "UNKNOWN"]
    soft = [r for r in reports if r.decision == "VETO" and not r.hard_veto]
    if hard:
        decision, rule, action = "NO_TRADE", "any_hard_veto", "NO_TRADE"
    elif unknown:
        decision, rule, action = "NO_TRADE", "any_unknown", "NO_TRADE"
    elif len(soft) >= 2:
        decision, rule, action = "NO_TRADE", "two_or_more_soft_vetoes", "NO_TRADE"
    elif len(soft) == 1:
        decision, rule, action = "NO_TRADE", "one_soft_veto_review_only", "NO_TRADE_IN_RESEARCH_BASELINE"
    else:
        decision, rule, action = "ALLOW", "all_allow", "ALLOW"
    return {
        "decision": decision,
        "action": action,
        "rule": rule,
        "hard_veto_agents": [r.agent for r in hard],
        "unknown_agents": [r.agent for r in unknown],
        "reports": [asdict(r) for r in reports],
    }


def evaluate(x: dict[str, Any], ctx: dict[str, Any]) -> dict[str, Any]:
    return arbitrate(run_agents(x, ctx))
