"""GEOMETRY_INPUT_AVAILABILITY_DIAGNOSTIC_M1 - Phase 9 tests (17 required
items). Pure unit tests against classify_failure(); no live network
calls, no production code modified, diagnostic-only.
"""
import hashlib
import importlib.util
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).parent.parent
SCRIPT_PATH = REPO_ROOT / "scripts" / "geometry_input_availability_diagnostic.py"

# Import the script as a module (it lives under scripts/, not a package).
spec = importlib.util.spec_from_file_location("geometry_input_availability_diagnostic", SCRIPT_PATH)
diag = importlib.util.module_from_spec(spec)
sys.modules["geometry_input_availability_diagnostic"] = diag
spec.loader.exec_module(diag)


def make_snapshot(atr=1.0, recent_high=110.0, recent_low=100.0, reference_price=105.0, lookback=14):
    return {
        "price": {"reference_price": reference_price},
        "structure": {"1h": {"recent_high": recent_high, "recent_low": recent_low}},
        "volatility": {"1h": {"atr": atr, "lookback": lookback}},
    }


# ---------------------------------------------------------------------
# 1. missing candles reason
# ---------------------------------------------------------------------
def test_missing_1h_candles_reason():
    snap = make_snapshot(atr=None)
    reason = diag.classify_failure(snap, None, closed_candle_count=0)
    assert reason == diag.MISSING_1H_CANDLES


def test_missing_1h_candles_reason_when_count_none():
    snap = make_snapshot(atr=None)
    reason = diag.classify_failure(snap, None, closed_candle_count=None)
    assert reason == diag.MISSING_1H_CANDLES


# ---------------------------------------------------------------------
# 2. insufficient lookback reason
# ---------------------------------------------------------------------
def test_insufficient_1h_lookback_reason():
    snap = make_snapshot(atr=None)
    reason = diag.classify_failure(snap, None, closed_candle_count=5)  # 5 < ATR_PERIOD=14
    assert reason == diag.INSUFFICIENT_1H_LOOKBACK


def test_insufficient_lookback_boundary_just_under():
    snap = make_snapshot(atr=None)
    reason = diag.classify_failure(snap, None, closed_candle_count=diag.ATR_PERIOD - 1)
    assert reason == diag.INSUFFICIENT_1H_LOOKBACK


# ---------------------------------------------------------------------
# 3. missing ATR reason (enough candles, ATR still None - unexpected case)
# ---------------------------------------------------------------------
def test_missing_atr_reason_with_enough_candles():
    snap = make_snapshot(atr=None)
    reason = diag.classify_failure(snap, None, closed_candle_count=diag.ATR_PERIOD)
    assert reason == diag.MISSING_ATR


# ---------------------------------------------------------------------
# 4. invalid ATR reason
# ---------------------------------------------------------------------
def test_invalid_atr_reason_zero():
    snap = make_snapshot(atr=0.0)
    reason = diag.classify_failure(snap, None, closed_candle_count=20)
    assert reason == diag.INVALID_ATR


def test_invalid_atr_reason_negative():
    snap = make_snapshot(atr=-0.5)
    reason = diag.classify_failure(snap, None, closed_candle_count=20)
    assert reason == diag.INVALID_ATR


# ---------------------------------------------------------------------
# 5. missing support reason
# ---------------------------------------------------------------------
def test_missing_support_reason():
    snap = make_snapshot(recent_low=None)
    reason = diag.classify_failure(snap, None, closed_candle_count=20)
    assert reason == diag.MISSING_SUPPORT


# ---------------------------------------------------------------------
# 6. missing resistance reason
# ---------------------------------------------------------------------
def test_missing_resistance_reason():
    snap = make_snapshot(recent_high=None)
    reason = diag.classify_failure(snap, None, closed_candle_count=20)
    assert reason == diag.MISSING_RESISTANCE


# ---------------------------------------------------------------------
# 7. missing high/low reason (both, and alias equivalence)
# ---------------------------------------------------------------------
def test_missing_recent_high_low_aliases():
    assert diag.MISSING_RECENT_HIGH == diag.MISSING_RESISTANCE
    assert diag.MISSING_RECENT_LOW == diag.MISSING_SUPPORT


def test_invalid_price_reason():
    snap = make_snapshot(reference_price=None)
    reason = diag.classify_failure(snap, None, closed_candle_count=20)
    assert reason == diag.INVALID_PRICE


def test_inverted_range_reason():
    snap = make_snapshot(recent_high=95.0, recent_low=100.0)  # high < low
    reason = diag.classify_failure(snap, None, closed_candle_count=20)
    assert reason == diag.INVERTED_RANGE


# ---------------------------------------------------------------------
# 8. valid inputs -> geometry available
# ---------------------------------------------------------------------
def test_valid_inputs_geometry_available():
    snap = make_snapshot()
    fake_indicators = {"atr": 1.0, "lowest_20": 100.0, "highest_20": 110.0, "current_price": 105.0}
    reason = diag.classify_failure(snap, fake_indicators, closed_candle_count=20)
    assert reason == diag.AVAILABLE


# ---------------------------------------------------------------------
# 9. failure reason deterministic
# ---------------------------------------------------------------------
def test_failure_reason_deterministic():
    snap = make_snapshot(atr=None)
    r1 = diag.classify_failure(snap, None, closed_candle_count=5)
    r2 = diag.classify_failure(snap, None, closed_candle_count=5)
    assert r1 == r2


# ---------------------------------------------------------------------
# 10. LONG/SHORT symmetric where applicable - classify_failure itself
#     has no direction parameter (it only inspects price/structure/
#     volatility, which are direction-independent), so it is trivially
#     symmetric by construction. Verified structurally.
# ---------------------------------------------------------------------
def test_classify_failure_has_no_direction_dependency():
    import inspect
    sig = inspect.signature(diag.classify_failure)
    assert "direction" not in sig.parameters


# ---------------------------------------------------------------------
# 11. unsupported family explicit - the registry defines the constant;
#     this diagnostic script itself never gates on setup_family (only
#     setup_aware_geometry.py does, unaffected by this milestone).
# ---------------------------------------------------------------------
def test_unsupported_setup_family_constant_exists():
    assert diag.UNSUPPORTED_SETUP_FAMILY == "UNSUPPORTED_SETUP_FAMILY"


# ---------------------------------------------------------------------
# 12. no production gate modification
# ---------------------------------------------------------------------
def test_no_production_gate_files_modified():
    # strict_candidate_gate/gate.py's hash has been intentionally updated
    # twice since this diagnostic's own milestone:
    # PRODUCTION_EVENT_STORE_ISOLATION_M1 (threaded source_component
    # through to dedupe_store.record_gated) and
    # TEST_PRODUCTION_STORE_LEAK_FIX_M1 (dedupe_path now calls
    # config.get_duplicate_log_path() instead of reading the frozen
    # DUPLICATE_LOG_PATH constant). Decision/geometry/threshold logic in
    # the file is unchanged (covered by this milestone's own dedicated
    # tests and by geometry_files_unchanged below).
    hashes = {
        "strict_candidate_gate/geometry_adapter.py": "b0e1012eab14a51532781c94b02ae10d00fd4ed6237d3f9ec4c934c88e948732",
        "scanner/trade_geometry.py": "1eca710f33a7db4d47118dcfbadfb7d36b9c1c1c4b4ee3dccbe9abf8522f52a6",
        "strict_candidate_gate/post_context_gate.py": "ecc75e7e370ab916ac0ed20c37fbc342a6e378725944a9c21dcd3ac288e0fb44",
        "strict_candidate_gate/gate.py": "ec64666b0a3561a15b31ea6bb29ece7356f2fb5d97a83e3cfd1ca1407ca9aaee",
    }
    for rel_path, expected in hashes.items():
        actual = hashlib.sha256((REPO_ROOT / rel_path).read_bytes()).hexdigest()
        assert actual == expected, f"{rel_path} changed unexpectedly"


# ---------------------------------------------------------------------
# 13. no threshold changes
# ---------------------------------------------------------------------
def test_no_threshold_changes():
    from scanner import config as scanner_config
    assert scanner_config.MIN_RR == 1.5
    assert scanner_config.MAX_PRICE_DISTANCE_ATR == 1.0
    import ai_market_context.config as amc_config
    assert amc_config.ATR_PERIOD == 14
    assert amc_config.RECENT_HIGH_LOW_LOOKBACK == 20


# ---------------------------------------------------------------------
# 14. manifest unchanged / 15. V2 freeze unchanged - structural: this
#     diagnostic script never references either manifest.
# ---------------------------------------------------------------------
def test_diagnostic_script_never_touches_manifests():
    src = SCRIPT_PATH.read_text(encoding="utf-8")
    for forbidden in ("verify_manifest_unchanged", "freeze_manifest", "experiment_manifest"):
        assert forbidden not in src


# ---------------------------------------------------------------------
# 16. setup-aware module unchanged
# ---------------------------------------------------------------------
def test_setup_aware_geometry_module_unchanged():
    actual = hashlib.sha256((REPO_ROOT / "strict_candidate_gate" / "setup_aware_geometry.py").read_bytes()).hexdigest()
    assert actual == "779333b8bcf1fd450f6f8eb0ac474258aa8f5f3a0926f85df67a05b81732b2e0"


# ---------------------------------------------------------------------
# 17. execution eligibility false - structural: this diagnostic module
#     has no concept of execution eligibility at all.
# ---------------------------------------------------------------------
def test_no_execution_eligible_concept_in_diagnostic():
    src = SCRIPT_PATH.read_text(encoding="utf-8")
    assert "is_execution_eligible" not in src
    for forbidden in ("bingx", "BingX", "risk_engine", "RiskEngine", "place_order"):
        assert forbidden not in src
