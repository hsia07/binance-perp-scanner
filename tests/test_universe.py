import pytest
from scanner.universe import UniverseBuilder


def test_deduplicate():
    """Test symbol deduplication"""
    universe = UniverseBuilder()

    # Create test data with duplicate
    universe.raw_symbols = [
        {"symbol": "BTCUSDT", "status": "TRADING", "contractType": "PERPETUAL"},
        {"symbol": "BTCUSDT", "status": "TRADING", "contractType": "PERPETUAL"},  # Duplicate
        {"symbol": "ETHUSDT", "status": "TRADING", "contractType": "PERPETUAL"},
    ]

    universe._deduplicate()

    assert len(universe.deduped_symbols) == 2
    assert "BTCUSDT" in universe.deduped_symbols
    assert "ETHUSDT" in universe.deduped_symbols


def test_classify_valid():
    """Test classification of valid perpetuals"""
    universe = UniverseBuilder()
    universe.deduped_symbols = {
        "BTCUSDT": {"symbol": "BTCUSDT", "status": "TRADING", "contractType": "PERPETUAL"},
        "ETHUSDT": {"symbol": "ETHUSDT", "status": "TRADING", "contractType": "PERPETUAL"},
    }

    universe._classify()

    assert len(universe.valid_perpetuals) == 2
    assert len(universe.excluded) == 0


def test_classify_excluded():
    """Test classification of excluded symbols"""
    universe = UniverseBuilder()
    universe.deduped_symbols = {
        "BTCUSDT": {"symbol": "BTCUSDT", "status": "BREAK", "contractType": "PERPETUAL"},
        "ETHQUART": {"symbol": "ETHQUART", "status": "TRADING", "contractType": "QUARTERLY"},
    }

    universe._classify()

    assert len(universe.valid_perpetuals) == 0
    assert len(universe.excluded) == 2


def test_invariant_pass():
    """Test hard invariant passes"""
    universe = UniverseBuilder()
    universe.raw_symbols = [
        {"symbol": "BTC", "status": "TRADING", "contractType": "PERPETUAL"},
        {"symbol": "ETH", "status": "BREAK", "contractType": "PERPETUAL"},
    ]

    assert universe.parse_exchange_info({"symbols": universe.raw_symbols})
    assert universe._check_invariant()


def test_invariant_disjoint():
    """Test disjointness of valid/excluded"""
    universe = UniverseBuilder()
    universe.valid_perpetuals = {"BTC": {}}
    universe.excluded = {"BTC": {}}  # Intentional conflict
    universe.deduped_symbols = {"BTC": {}}

    assert not universe._check_invariant()
