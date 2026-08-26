"""SETUP_AWARE_GEOMETRY_GATE_M1 - shadow-diagnostic geometry tests (Part
12 adversarial cases + Part 13, 20 required items). All hand-computed,
deterministic; no live network calls.
"""
import hashlib
from pathlib import Path

import pytest

from scanner import config as scanner_config
from scanner_v2 import setup_family
from scanner.trade_geometry import compute_trade_geometry
from strict_candidate_gate import geometry_adapter, setup_aware_geometry as sag
from strict_candidate_gate import reason_codes as rc

REPO_ROOT = Path(__file__).parent.parent

# Simple, hand-verifiable fixture: support=100, resistance=110, atr=1.0
# -> range_height=10.
IND = {"atr": 1.0, "lowest_20": 100.0, "highest_20": 110.0, "current_price": 105.0}


def ind(**overrides):
    d = dict(IND)
    d.update(overrides)
    return d


# ---------------------------------------------------------------------
# 1. breakout uses breakout anchor
# ---------------------------------------------------------------------
def test_breakout_uses_breakout_anchor_not_support():
    g = sag.compute_setup_aware_geometry(setup_family.BREAKOUT_LONG, ind())
    assert g["entry_anchor"] == 110.0  # resistance (the breakout level), NOT support=100
    assert g["target_anchor"] == 120.0  # measured move: 110 + (110-100)
    assert g["invalidation_anchor"] == 109.0


# ---------------------------------------------------------------------
# 2. breakdown uses breakdown anchor
# ---------------------------------------------------------------------
def test_breakdown_uses_breakdown_anchor_not_resistance():
    g = sag.compute_setup_aware_geometry(setup_family.BREAKDOWN_SHORT, ind())
    assert g["entry_anchor"] == 100.0  # support (the breakdown level), NOT resistance=110
    assert g["target_anchor"] == 90.0
    assert g["invalidation_anchor"] == 101.0


# ---------------------------------------------------------------------
# 3. trend continuation uses continuation anchor (same side as legacy,
#    unchanged formula for this family)
# ---------------------------------------------------------------------
def test_trend_continuation_long_anchor():
    g = sag.compute_setup_aware_geometry(setup_family.TREND_CONTINUATION_LONG, ind())
    assert g["entry_anchor"] == 100.0  # support (pullback anchor)
    assert g["target_anchor"] == 110.0  # opposite side of range
    assert g["invalidation_anchor"] == 99.0


def test_trend_continuation_short_anchor():
    g = sag.compute_setup_aware_geometry(setup_family.TREND_CONTINUATION_SHORT, ind())
    assert g["entry_anchor"] == 110.0
    assert g["target_anchor"] == 100.0
    assert g["invalidation_anchor"] == 111.0


# ---------------------------------------------------------------------
# 4. RS/RW extension deterministic
# ---------------------------------------------------------------------
def test_relative_strength_extension_deterministic():
    g1 = sag.compute_setup_aware_geometry(setup_family.RELATIVE_STRENGTH_LONG, ind(current_price=101.0))
    g2 = sag.compute_setup_aware_geometry(setup_family.RELATIVE_STRENGTH_LONG, ind(current_price=101.0))
    assert g1 == g2  # same inputs -> same outputs, every time
    assert g1["extension_from_local_structure_atr"] == 1.0  # |101-100|/1.0


def test_relative_weakness_extension_deterministic():
    g = sag.compute_setup_aware_geometry(setup_family.RELATIVE_WEAKNESS_SHORT, ind(current_price=109.0))
    assert g["extension_from_local_structure_atr"] == 1.0  # |109-110|/1.0


# ---------------------------------------------------------------------
# 5. LONG/SHORT symmetry
# ---------------------------------------------------------------------
@pytest.mark.parametrize("long_family,short_family", [
    (setup_family.BREAKOUT_LONG, setup_family.BREAKDOWN_SHORT),
    (setup_family.TREND_CONTINUATION_LONG, setup_family.TREND_CONTINUATION_SHORT),
    (setup_family.RELATIVE_STRENGTH_LONG, setup_family.RELATIVE_WEAKNESS_SHORT),
])
def test_long_short_symmetry(long_family, short_family):
    g_long = sag.compute_setup_aware_geometry(long_family, ind(current_price=105.0))
    g_short = sag.compute_setup_aware_geometry(short_family, ind(current_price=105.0))
    assert g_long["rr"] == g_short["rr"]
    assert g_long["risk_distance"] == g_short["risk_distance"]
    assert g_long["reward_distance"] == g_short["reward_distance"]


# ---------------------------------------------------------------------
# 6. RR correct by family
# ---------------------------------------------------------------------
def test_rr_correct_breakout():
    g = sag.compute_setup_aware_geometry(setup_family.BREAKOUT_LONG, ind())
    assert g["rr"] == 10.0  # reward=10 (120-110), risk=1 (110-109)


def test_rr_correct_trend_continuation():
    g = sag.compute_setup_aware_geometry(setup_family.TREND_CONTINUATION_LONG, ind())
    assert g["rr"] == 10.0  # reward=10 (110-100), risk=1 (100-99)


# ---------------------------------------------------------------------
# 7. chase metric correct
# ---------------------------------------------------------------------
def test_chase_metric_correct_for_breakout():
    # For breakout, extension_origin == entry_anchor (both = the broken
    # level), so extension and price_distance_atr coincide.
    g = sag.compute_setup_aware_geometry(setup_family.BREAKOUT_LONG, ind(current_price=113.0))
    assert g["price_distance_atr"] == 3.0
    assert g["extension_from_local_structure_atr"] == 13.0  # distance from support=100, the local base


# ---------------------------------------------------------------------
# 8. legacy V1 / existing geometry_adapter.py unchanged
# ---------------------------------------------------------------------
def test_legacy_v1_geometry_adapter_source_unchanged():
    src = (REPO_ROOT / "strict_candidate_gate" / "geometry_adapter.py").read_bytes()
    # Content hash recorded at this milestone's Phase 0 freeze.
    assert hashlib.sha256(src).hexdigest() == "b0e1012eab14a51532781c94b02ae10d00fd4ed6237d3f9ec4c934c88e948732"


def test_legacy_trade_geometry_source_unchanged():
    src = (REPO_ROOT / "scanner" / "trade_geometry.py").read_bytes()
    assert hashlib.sha256(src).hexdigest() == "1eca710f33a7db4d47118dcfbadfb7d36b9c1c1c4b4ee3dccbe9abf8522f52a6"


def test_legacy_geometry_adapter_still_produces_old_behavior():
    """The old, unchanged geometry_adapter.py must still compute the
    pullback-style geometry exactly as before - proves this milestone's
    new module lives alongside it, not instead of it."""
    old = compute_trade_geometry("LONG", ind())
    assert old["ideal_entry"] == 100.0  # unchanged: still support for LONG


# ---------------------------------------------------------------------
# 9. setup-aware path is shadow-only (not imported by the production gate)
# ---------------------------------------------------------------------
def test_setup_aware_module_not_imported_by_post_context_gate():
    import inspect
    from strict_candidate_gate import post_context_gate
    src = inspect.getsource(post_context_gate)
    assert "setup_aware_geometry" not in src


def test_setup_aware_module_not_imported_by_gate_context_binding():
    import inspect
    from real_proposer_shadow import gate_context_binding
    src = inspect.getsource(gate_context_binding)
    assert "setup_aware_geometry" not in src


# ---------------------------------------------------------------------
# 10. old/new result both persisted (checked at the shadow-diagnostic
#     script level, not this module - see
#     test_setup_aware_shadow_diagnostic.py)
# ---------------------------------------------------------------------
# (covered in the dedicated diagnostic-script test file)


# ---------------------------------------------------------------------
# 11. no outcome data used - structural check: no forward_outcomes /
#     stage1_v2_forward_outcomes reference anywhere in this module.
# ---------------------------------------------------------------------
def test_no_outcome_data_used_in_geometry_module():
    import inspect
    src = inspect.getsource(sag)
    for forbidden in ("forward_outcomes", "net_return", "gross_return", "win_rate"):
        assert forbidden not in src


# ---------------------------------------------------------------------
# 12. no AI prompt changes / 13. no Stage1 changes - structural: this
#     module imports nothing from multi_agent_decision, real_proposer_shadow,
#     or scanner_v2.scoring/stage1.
# ---------------------------------------------------------------------
def test_no_ai_or_stage1_imports():
    import inspect
    src = inspect.getsource(sag)
    for forbidden in ("multi_agent_decision", "real_proposer_shadow", "scanner_v2.scoring", "scanner.stage1", "openai"):
        assert forbidden not in src


# ---------------------------------------------------------------------
# 14. no Risk Engine/BingX
# ---------------------------------------------------------------------
def test_no_bingx_or_risk_engine_imports():
    import inspect
    src = inspect.getsource(sag)
    for forbidden in ("bingx", "risk_engine", "BingX", "RiskEngine"):
        assert forbidden not in src


# ---------------------------------------------------------------------
# 15. execution eligibility false - structural: this module has no
#     concept of execution eligibility at all (it's a pure geometry
#     calculator), confirming it cannot set is_execution_eligible=True.
# ---------------------------------------------------------------------
def test_no_execution_eligible_field_anywhere():
    import inspect
    src = inspect.getsource(sag)
    assert "is_execution_eligible" not in src


# ---------------------------------------------------------------------
# 16. manifest unchanged / 17. V2 freeze unchanged - checked at the
#     shadow-diagnostic-script / live-verification level (this module
#     itself never touches either manifest).
# ---------------------------------------------------------------------
def test_module_never_touches_manifests():
    import inspect
    src = inspect.getsource(sag)
    for forbidden in ("experiment_manifest", "freeze_manifest", "verify_manifest_unchanged"):
        assert forbidden not in src


# ---------------------------------------------------------------------
# 18. strict gate old path regression - the real production gate path
#     (evaluate_candidate / evaluate_candidate_with_shared_context) must
#     still resolve geometry via the OLD geometry_adapter, never this
#     new module.
# ---------------------------------------------------------------------
def test_production_gate_paths_use_only_legacy_geometry_adapter():
    import inspect
    from strict_candidate_gate import gate, post_context_gate
    from real_proposer_shadow import gate_context_binding
    # gate.py and post_context_gate.py both still wire directly to the
    # legacy geometry_adapter (unchanged); gate_context_binding.py reaches
    # it transitively via post_context_gate.run_post_context_gate rather
    # than importing it itself - checked separately so the assertion
    # matches what's actually in each file's own source.
    for module in (gate, post_context_gate):
        assert "geometry_adapter" in inspect.getsource(module)
    for module in (gate, post_context_gate, gate_context_binding):
        assert "setup_aware_geometry" not in inspect.getsource(module)  # never wired to the new one


# ---------------------------------------------------------------------
# 19. deterministic replay - same inputs, same outputs, always (repeat
#     of test 4's determinism check for every handled family).
# ---------------------------------------------------------------------
@pytest.mark.parametrize("family", sorted(sag.HANDLED_FAMILIES))
def test_deterministic_for_every_handled_family(family):
    a = sag.compute_setup_aware_geometry(family, ind())
    b = sag.compute_setup_aware_geometry(family, ind())
    assert a == b


# ---------------------------------------------------------------------
# 20. malformed/missing structure fails closed
# ---------------------------------------------------------------------
@pytest.mark.parametrize("bad_indicators", [
    None,
    {},
    {"atr": None, "lowest_20": 100.0, "highest_20": 110.0, "current_price": 105.0},
    {"atr": 0.0, "lowest_20": 100.0, "highest_20": 110.0, "current_price": 105.0},
    {"atr": -1.0, "lowest_20": 100.0, "highest_20": 110.0, "current_price": 105.0},
    {"atr": 1.0, "lowest_20": None, "highest_20": 110.0, "current_price": 105.0},
    {"atr": 1.0, "lowest_20": 110.0, "highest_20": 100.0, "current_price": 105.0},  # inverted range
])
def test_malformed_or_missing_structure_fails_closed(bad_indicators):
    for family in sag.HANDLED_FAMILIES:
        assert sag.compute_setup_aware_geometry(family, bad_indicators) is None


def test_unhandled_family_returns_none_not_fabricated():
    assert sag.compute_setup_aware_geometry("UNCLASSIFIED", ind()) is None
    assert sag.compute_setup_aware_geometry("PARABOLIC_EXHAUSTION_SHORT", ind()) is None


# =======================================================================
# Part 12 - adversarial cases (10 required scenarios)
# =======================================================================
def test_adversarial_1_healthy_breakout_near_anchor():
    g = sag.compute_setup_aware_geometry(setup_family.BREAKOUT_LONG, ind(current_price=110.3))
    result = sag.evaluate_setup_aware_geometry(setup_family.BREAKOUT_LONG, ind(current_price=110.3))
    assert result["status"] == "PASS"  # 0.3 ATR from the breakout level - not extended


def test_adversarial_2_extremely_extended_breakout_rejected():
    result = sag.evaluate_setup_aware_geometry(setup_family.BREAKOUT_LONG, ind(current_price=117.0))
    assert result["status"] == "REJECT"
    assert rc.REJECT_GEOMETRY in result["reason_codes"]  # 7 ATR beyond breakout level


def test_adversarial_3_failed_breakout_back_below_level():
    # Price back below the breakout level entirely - not a valid LONG
    # breakout geometry at all (entry must stay below target/above stop).
    result = sag.evaluate_setup_aware_geometry(setup_family.BREAKOUT_LONG, ind(current_price=95.0))
    # Geometry itself is still computed (anchors don't depend on current
    # price), but price is far from the anchor on the WRONG side -
    # price_distance_atr is large regardless of side, so still REJECT.
    assert result["status"] == "REJECT"


def test_adversarial_4_healthy_breakdown():
    result = sag.evaluate_setup_aware_geometry(setup_family.BREAKDOWN_SHORT, ind(current_price=99.7))
    assert result["status"] == "PASS"


def test_adversarial_5_overextended_breakdown_rejected():
    result = sag.evaluate_setup_aware_geometry(setup_family.BREAKDOWN_SHORT, ind(current_price=93.0))
    assert result["status"] == "REJECT"


def test_adversarial_6_trend_continuation_after_orderly_pullback():
    result = sag.evaluate_setup_aware_geometry(setup_family.TREND_CONTINUATION_LONG, ind(current_price=100.4))
    assert result["status"] == "PASS"


def test_adversarial_7_trend_continuation_already_parabolic():
    result = sag.evaluate_setup_aware_geometry(setup_family.TREND_CONTINUATION_LONG, ind(current_price=108.0))
    assert result["status"] == "REJECT"


def test_adversarial_8_relative_strength_excessive_chase():
    result = sag.evaluate_setup_aware_geometry(setup_family.RELATIVE_STRENGTH_LONG, ind(current_price=109.5))
    assert result["status"] == "REJECT"
    # Chase metric also reflects the extension, even though it isn't gating.
    assert result["geometry"]["extension_from_local_structure_atr"] > scanner_config.MAX_PRICE_DISTANCE_ATR


def test_adversarial_9_relative_weakness_excessive_chase():
    result = sag.evaluate_setup_aware_geometry(setup_family.RELATIVE_WEAKNESS_SHORT, ind(current_price=100.5))
    assert result["status"] == "REJECT"


def test_adversarial_10_legacy_pullback_setup_still_works_via_old_module():
    """Confirms the untouched legacy module (used by production) still
    works correctly for a genuine pullback setup - this milestone adds
    an alternative, it does not remove the old one."""
    old = compute_trade_geometry("LONG", ind(current_price=100.4))
    assert old is not None
    assert old["ideal_entry"] == 100.0
