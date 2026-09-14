import sys
import numpy as np
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))
from v17_usdt_environment import V17USDTEnv, usdt_only


def test_usdt_filter_is_exact_and_preserves_order():
    frame = pd.DataFrame({"symbol": ["BTCUSDC", "ETHUSDT", "BNBBUSD", "BTCUSDT"],
                          "value": [1, 2, 3, 4]})
    result = usdt_only(frame)
    assert result.to_dict("records") == [
        {"symbol": "ETHUSDT", "value": 2}, {"symbol": "BTCUSDT", "value": 4}]


def test_locked_data_contains_only_usdt_after_adapter_load():
    root = Path("C:/v17_certification_data")
    if not root.exists():
        return
    symbols = pd.read_csv(root / "causal_factor_panel.csv.gz", usecols=["symbol"])
    expected = symbols.symbol.str.endswith("USDT")
    assert int(expected.sum()) == 752_993
    assert int((~expected).sum()) == 53_050

    env = V17USDTEnv(
        "research_specs/universal_factor_zoo_v15_prereg_v1.json",
        "research_specs/universal_factor_zoo_v15_engine_implementation_v1.json",
        root,
        "research_specs/v15_input_lock_v1/environment_audit_summary.json",
        "research_specs/v17_v15_adapter_authorized_v1.json",
        "research_specs/v17_input_manifest_v1.json",
    )
    assert env.integrity["input_rows"] == 752_993
    assert not hasattr(env, "d")
    assert not hasattr(env, "syms")
    cache = root / ".v17_vector_cache_v1"
    if cache.exists():
        assert env.vector_cache_identity() == "6f42e7424b9695346500a8e5826a91d47f2c6a728fb81fa887a714b4d597115b"
        assert isinstance(env._vector_matrix, np.memmap)
        assert env._vector_matrix.shape == (548, 752_993)
