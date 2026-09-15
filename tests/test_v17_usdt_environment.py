import sys
import numpy as np
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))
from v17_usdt_environment import PEGGED_BASE_ASSETS, VECTOR_CACHE_DIRECTORY, V17USDTEnv, usdt_only
from run_v17_certification_world import fake_mapping


def test_usdt_filter_is_exact_and_preserves_order():
    frame = pd.DataFrame({"symbol": ["BTCUSDC", "ETHUSDT", "BNBBUSD", "BTCUSDT",
                                     "USDCUSDT", "USTCUSDT"],
                          "value": [1, 2, 3, 4, 5, 6]})
    result = usdt_only(frame)
    assert result.to_dict("records") == [
        {"symbol": "ETHUSDT", "value": 2}, {"symbol": "BTCUSDT", "value": 4},
        {"symbol": "USTCUSDT", "value": 6}]
    assert "USDC" in PEGGED_BASE_ASSETS
    assert "USTC" not in PEGGED_BASE_ASSETS


def test_locked_data_contains_only_usdt_after_adapter_load():
    root = Path("C:/v17_certification_data")
    if not root.exists():
        return
    symbols = pd.read_csv(root / "causal_factor_panel.csv.gz", usecols=["symbol"])
    quoted = symbols.symbol.str.endswith("USDT")
    eligible = quoted & ~symbols.symbol.str[:-4].isin(PEGGED_BASE_ASSETS)
    assert int(eligible.sum()) == 751_181
    assert int((~quoted).sum()) == 53_050
    assert int((quoted & ~eligible).sum()) == 1_812

    env = V17USDTEnv(
        "research_specs/universal_factor_zoo_v15_prereg_v1.json",
        "research_specs/universal_factor_zoo_v15_engine_implementation_v1.json",
        root,
        "research_specs/v15_input_lock_v1/environment_audit_summary.json",
        "research_specs/v17_v15_adapter_authorized_v1.json",
        "research_specs/v17_input_manifest_v1.json",
    )
    assert env.integrity["input_rows"] == 751_181
    assert env.integrity["non_usdt_rows_excluded"] == 53_050
    assert env.integrity["pegged_base_rows_excluded"] == 1_812
    assert "USDCUSDT" not in env.symnames
    assert "USTCUSDT" in env.symnames
    assert not hasattr(env, "d")
    assert not hasattr(env, "syms")
    cache = root / VECTOR_CACHE_DIRECTORY
    if cache.exists():
        assert isinstance(env._vector_matrix, np.memmap)
        assert env._vector_matrix.shape == (548, 751_181)

    circular = env.nullmap("symbolwise_circular_outcome_shift", 1_070_017)
    monthly = env.nullmap("within_month_outcome_permutation", 1_170_017)
    fake = fake_mapping(env, 1_270_017)
    for partition in env.part.values():
        rows = np.flatnonzero(partition & env.valid)
        for mapping in (circular, monthly, fake):
            assert np.array_equal(np.sort(mapping[rows]), rows)
        assert np.array_equal(env.sym[circular[rows]], env.sym[rows])
        assert np.array_equal(env.month[monthly[rows]], env.month[rows])
