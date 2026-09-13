#!/usr/bin/env python3
"""Deterministic v16 six-agent overlay contract.

This is a research contract evaluator, not an LLM and not a live trading component.
Every decision is derived from a point-in-time dictionary and fixed thresholds.
"""
from __future__ import annotations
import hashlib,json
from dataclasses import dataclass,asdict
from typing import Any

SPEC_VERSION="universal_factor_zoo_v16_gods_overlay_prereg_v1"
DECISIONS=("ALLOW","VETO","UNKNOWN")
HARD_AGENTS={"RiskGuardAI","FuturesPositionAI","StrategyReviewAI"}

@dataclass(frozen=True)
class Report:
    agent:str
    spec_version:str
    decision:str
    hard_veto:bool
    reasons:tuple[str,...]
    input_time_bounds:tuple[str,str]|None
    input_sha256:str
    generated_at:str

def digest(x:Any)->str:
    return hashlib.sha256(json.dumps(x,sort_keys=True,separators=(",",":")).encode()).hexdigest()

def report(agent,decision,reasons,inputs,ctx):
    assert decision in DECISIONS
    return Report(agent,SPEC_VERSION,decision,agent in HARD_AGENTS and decision=="VETO",
                  tuple(reasons),ctx.get("input_time_bounds"),digest(inputs),ctx["generated_at"])

def _unknown(agent,missing,inputs,ctx):
    return report(agent,"UNKNOWN",[f"missing_or_stale:{x}" for x in missing],inputs,ctx)

def run_agents(x:dict,ctx:dict)->list[Report]:
    out=[]
    breadth=x.get("breadth_up_fraction")
    if breadth is None or x.get("regime_stale",False):
        out.append(_unknown("MarketRegimeAI",["breadth_up_fraction"],x,ctx))
    elif x.get("hostile_shock",False):
        out.append(report("MarketRegimeAI","VETO",["hostile_shock"],x,ctx))
    elif breadth>0.60:
        out.append(report("MarketRegimeAI","ALLOW",["breadth_bull"],x,ctx))
    elif breadth<0.40:
        out.append(report("MarketRegimeAI","ALLOW",["breadth_bear"],x,ctx))
    else:
        out.append(report("MarketRegimeAI","VETO",["neutral_regime_no_trade"],x,ctx))

    missing=[k for k in ("structure_direction_ok","entry_not_range_middle","barrier_clear") if k not in x]
    out.append(_unknown("TechnicalStructureAI",missing,x,ctx) if missing else report("TechnicalStructureAI","ALLOW" if all(x[k] for k in ("structure_direction_ok","entry_not_range_middle","barrier_clear")) else "VETO",["structure_ok"] if all(x[k] for k in ("structure_direction_ok","entry_not_range_middle","barrier_clear")) else ["structure_conflict"],x,ctx))

    missing=[k for k in ("liquidity_ok","slippage_ok","volume_confirmed") if k not in x]
    out.append(_unknown("LiquidityFlowAI",missing,x,ctx) if missing else report("LiquidityFlowAI","ALLOW" if all(x[k] for k in ("liquidity_ok","slippage_ok","volume_confirmed")) else "VETO",["flow_ok"] if all(x[k] for k in ("liquidity_ok","slippage_ok","volume_confirmed")) else ["liquidity_or_flow_block"],x,ctx))

    missing=[k for k in ("risk_budget_ok","stop_valid","cost_expectancy_positive","portfolio_capacity_ok","risk_snapshot_fresh") if k not in x]
    out.append(_unknown("RiskGuardAI",missing,x,ctx) if missing else report("RiskGuardAI","ALLOW" if all(x[k] for k in ("risk_budget_ok","stop_valid","cost_expectancy_positive","portfolio_capacity_ok","risk_snapshot_fresh")) else "VETO",["risk_ok"] if missing==[] and all(x[k] for k in ("risk_budget_ok","stop_valid","cost_expectancy_positive","portfolio_capacity_ok","risk_snapshot_fresh")) else ["risk_guard_block"],x,ctx))

    missing=[k for k in ("funding_present","oi_basis_present","positioning_ok","funding_budget_ok") if k not in x]
    out.append(_unknown("FuturesPositionAI",missing,x,ctx) if missing else report("FuturesPositionAI","ALLOW" if all(x[k] for k in ("funding_present","oi_basis_present","positioning_ok","funding_budget_ok")) else "VETO",["futures_context_ok"] if missing==[] and all(x[k] for k in ("funding_present","oi_basis_present","positioning_ok","funding_budget_ok")) else ["futures_context_block"],x,ctx))

    missing=[k for k in ("genome_hash_valid","registered_rule","reports_complete","timestamps_causal","input_hashes_valid") if k not in x]
    out.append(_unknown("StrategyReviewAI",missing,x,ctx) if missing else report("StrategyReviewAI","ALLOW" if all(x[k] for k in ("genome_hash_valid","registered_rule","reports_complete","timestamps_causal","input_hashes_valid")) else "VETO",["review_ok"] if missing==[] and all(x[k] for k in ("genome_hash_valid","registered_rule","reports_complete","timestamps_causal","input_hashes_valid")) else ["strategy_review_block"],x,ctx))
    return out

def arbitrate(reports:list[Report])->dict:
    hard=[r for r in reports if r.hard_veto]
    unknown=[r for r in reports if r.decision=="UNKNOWN"]
    soft=[r for r in reports if r.decision=="VETO" and not r.hard_veto]
    if hard: decision,rule="NO_TRADE","any_hard_veto"
    elif unknown: decision,rule="NO_TRADE","any_unknown"
    elif len(soft)>=2: decision,rule="NO_TRADE","two_or_more_soft_vetoes"
    elif len(soft)==1: decision,rule="NO_TRADE","one_soft_veto_review_only"
    else: decision,rule="ALLOW","all_allow"
    return {"decision":decision,"rule":rule,"hard_veto_agents":[r.agent for r in hard],"unknown_agents":[r.agent for r in unknown],"reports":[asdict(r) for r in reports]}

def evaluate(x:dict,ctx:dict)->dict:
    return arbitrate(run_agents(x,ctx))
