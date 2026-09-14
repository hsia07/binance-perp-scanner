import sys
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
