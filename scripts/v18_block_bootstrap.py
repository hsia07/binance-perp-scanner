#!/usr/bin/env python3
"""Deterministic moving-block bootstrap primitives for the v18 draft.

This module is deliberately independent of the search engine.  A plan is made
once per world/fold and reused for every candidate in that comparison.  Trade
cashflows are aggregated at their common entry anchor; inactive grid anchors
remain zero cashflow and zero trades so the estimator stays total R / trades.
"""
from __future__ import annotations

import hashlib
from functools import cached_property
from dataclasses import dataclass

import numpy as np


BOOTSTRAP_VERSION = "v18-bootstrap-v2"


def deterministic_seed(world_id: str, fold_id: str) -> int:
    payload = f"{world_id}\0{fold_id}\0{BOOTSTRAP_VERSION}".encode("utf-8")
    return int.from_bytes(hashlib.sha256(payload).digest()[:8], "big", signed=False)


def days_to_anchor_count(days: int, anchor_spacing_hours: int = 6) -> int:
    if days <= 0 or anchor_spacing_hours <= 0 or 24 % anchor_spacing_hours:
        raise ValueError("days and anchor spacing must form a positive daily grid")
    return days * (24 // anchor_spacing_hours)


@dataclass(frozen=True)
class BootstrapPlan:
    indices: np.ndarray
    grid_size: int
    block_length_anchors: int
    resamples: int
    seed: int

    @cached_property
    def fingerprint(self) -> str:
        digest = hashlib.sha256()
        digest.update(np.asarray(self.indices, dtype=np.int32).tobytes())
        digest.update(f"{self.grid_size}:{self.block_length_anchors}:{self.resamples}:{self.seed}".encode())
        return digest.hexdigest()


def moving_block_plan(grid_size: int, block_length_anchors: int,
                      resamples: int, seed: int) -> BootstrapPlan:
    """Create a non-circular moving-block plan, trimmed to the fold length."""
    if grid_size <= 0 or block_length_anchors <= 0 or resamples <= 0:
        raise ValueError("bootstrap dimensions must be positive")
    length = min(int(block_length_anchors), int(grid_size))
    blocks = (grid_size + length - 1) // length
    rng = np.random.default_rng(int(seed))
    starts = rng.integers(0, grid_size - length + 1,
                          size=(resamples, blocks), dtype=np.int32)
    offsets = np.arange(length, dtype=np.int32)
    indices = (starts[:, :, None] + offsets).reshape(resamples, blocks * length)[:, :grid_size]
    indices.setflags(write=False)
    return BootstrapPlan(indices, int(grid_size), length, int(resamples), int(seed))


def aggregate_entry_clusters(grid_anchor_ms, trade_anchor_ms, returns_r):
    """Aggregate all trades admitted at one entry anchor into one time cluster."""
    grid = np.asarray(grid_anchor_ms, dtype=np.int64)
    anchors = np.asarray(trade_anchor_ms, dtype=np.int64)
    values = np.asarray(returns_r, dtype=np.float64)
    if grid.ndim != 1 or len(grid) == 0 or np.any(grid[1:] <= grid[:-1]):
        raise ValueError("anchor grid must be non-empty, sorted, and unique")
    if anchors.ndim != 1 or values.ndim != 1 or len(anchors) != len(values):
        raise ValueError("trade anchors and returns must be aligned vectors")
    if not np.isfinite(values).all():
        raise ValueError("returns must be finite")
    positions = np.searchsorted(grid, anchors)
    if len(positions) and (np.any(positions >= len(grid)) or
                           np.any(grid[positions] != anchors)):
        raise ValueError("trade anchor is outside the fold grid")
    pnl = np.zeros(len(grid), dtype=np.float64)
    trades = np.zeros(len(grid), dtype=np.int32)
    np.add.at(pnl, positions, values)
    np.add.at(trades, positions, 1)
    return pnl, trades


def bootstrap_expectancy(pnl_by_anchor, trades_by_anchor, plan: BootstrapPlan,
                         lower_tail_probability: float = 0.05) -> dict:
    """Bootstrap total R / total trades and return a deterministic lower bound."""
    pnl = np.asarray(pnl_by_anchor, dtype=np.float64)
    trades = np.asarray(trades_by_anchor, dtype=np.int64)
    if pnl.shape != (plan.grid_size,) or trades.shape != (plan.grid_size,):
        raise ValueError("candidate arrays do not match the common bootstrap plan")
    if not np.isfinite(pnl).all() or np.any(trades < 0):
        raise ValueError("invalid clustered candidate arrays")
    if not 0 < lower_tail_probability < 0.5:
        raise ValueError("lower-tail probability must be between zero and one half")
    total_trades = int(trades.sum())
    if total_trades == 0:
        return {"expectancy_r": -np.inf, "bootstrap_lcb_expectancy_r": -np.inf,
                "resamples": plan.resamples, "zero_trade_resamples": plan.resamples,
                "plan_fingerprint": plan.fingerprint}
    sampled_pnl = pnl[plan.indices].sum(axis=1, dtype=np.float64)
    sampled_trades = trades[plan.indices].sum(axis=1, dtype=np.int64)
    estimates = np.full(plan.resamples, -np.inf, dtype=np.float64)
    valid = sampled_trades > 0
    estimates[valid] = sampled_pnl[valid] / sampled_trades[valid]
    # Interpolating between a fail-closed ``-inf`` draw and a finite draw can
    # produce NaN.  The empirical lower order statistic is conservative and
    # has no such undefined boundary.
    lcb = float(np.quantile(estimates, lower_tail_probability, method="lower"))
    return {"expectancy_r": float(pnl.sum() / total_trades),
            "bootstrap_lcb_expectancy_r": lcb,
            "resamples": plan.resamples,
            "zero_trade_resamples": int((~valid).sum()),
            "plan_fingerprint": plan.fingerprint}
