import numpy as np
import pytest

from scripts.v18_block_bootstrap import (aggregate_entry_clusters,
                                         bootstrap_expectancy,
                                         days_to_anchor_count,
                                         deterministic_seed,
                                         moving_block_plan)


def test_seed_depends_only_on_world_and_fold():
    assert deterministic_seed("real:0000", "fold-1") == deterministic_seed("real:0000", "fold-1")
    assert deterministic_seed("real:0000", "fold-1") != deterministic_seed("real:0001", "fold-1")
    assert deterministic_seed("real:0000", "fold-1") != deterministic_seed("real:0000", "fold-2")


def test_common_plan_is_exactly_reproducible_and_read_only():
    seed = deterministic_seed("fake:0003", "fold-4")
    left = moving_block_plan(97, 28, 500, seed)
    right = moving_block_plan(97, 28, 500, seed)
    assert left.fingerprint == right.fingerprint
    assert np.array_equal(left.indices, right.indices)
    assert not left.indices.flags.writeable


def test_simultaneous_entries_are_one_cluster_but_keep_trade_denominator():
    grid = np.array([100, 200, 300], dtype=np.int64)
    pnl, trades = aggregate_entry_clusters(grid, [100, 100, 300], [1.0, -0.5, -1.0])
    assert np.array_equal(pnl, [.5, 0, -1])
    assert np.array_equal(trades, [2, 0, 1])
    plan = moving_block_plan(3, 1, 100, 7)
    result = bootstrap_expectancy(pnl, trades, plan)
    assert result["expectancy_r"] == pytest.approx(-1 / 6)


def test_inactive_anchors_are_not_counted_as_zero_return_trades():
    plan = moving_block_plan(8, 2, 200, 11)
    pnl = np.zeros(8); trades = np.zeros(8, dtype=int)
    pnl[3] = 2; trades[3] = 2
    result = bootstrap_expectancy(pnl, trades, plan)
    assert result["expectancy_r"] == 1.0
    assert result["zero_trade_resamples"] > 0


def test_constant_trade_expectancy_has_same_point_and_lcb():
    plan = moving_block_plan(40, days_to_anchor_count(3), 500, 23)
    pnl = np.full(40, .25); trades = np.ones(40, dtype=int)
    result = bootstrap_expectancy(pnl, trades, plan)
    assert result["expectancy_r"] == pytest.approx(.25)
    assert result["bootstrap_lcb_expectancy_r"] == pytest.approx(.25)


def test_zero_trade_candidate_fails_closed():
    plan = moving_block_plan(20, 4, 50, 3)
    result = bootstrap_expectancy(np.zeros(20), np.zeros(20, dtype=int), plan)
    assert result["expectancy_r"] == -np.inf
    assert result["bootstrap_lcb_expectancy_r"] == -np.inf


def test_candidate_shape_and_off_grid_trades_fail_closed():
    plan = moving_block_plan(4, 2, 10, 1)
    with pytest.raises(ValueError, match="common bootstrap plan"):
        bootstrap_expectancy(np.zeros(3), np.zeros(3, dtype=int), plan)
    with pytest.raises(ValueError, match="outside the fold grid"):
        aggregate_entry_clusters([10, 20, 30], [15], [1.0])

