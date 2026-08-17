"""Genuine tests for RR and ATR-distance hard gates (config.MIN_RR,
config.MAX_PRICE_DISTANCE_ATR), wired through scanner.trade_geometry and
scanner.decision_gate.DecisionGate._apply_trade_geometry_gate.
"""

from scanner.trade_geometry import compute_trade_geometry
from scanner.decision_gate import DecisionGate
from scanner import config


def indicators_1h(support, resistance, current_price, atr):
    return {
        "lowest_20": support,
        "highest_20": resistance,
        "current_price": current_price,
        "atr": atr,
    }


class TestTradeGeometryRR:
    def test_long_rr_at_or_above_min_passes(self):
        # entry=100 (support), stop=90 (support-atr=10), target=115 -> risk=10, reward=15, RR=1.5
        geo = compute_trade_geometry("LONG", indicators_1h(support=100, resistance=115, current_price=100, atr=10))
        assert geo is not None
        assert geo["rr"] >= config.MIN_RR

    def test_long_rr_below_min_vetoed(self):
        # entry=100, stop=90, target=105 -> risk=10, reward=5, RR=0.5 < 1.5
        gate = DecisionGate()
        deep_data = {"indicators_1h": indicators_1h(support=100, resistance=105, current_price=100, atr=10)}
        result = gate._apply_trade_geometry_gate("SYM", {"symbol": "SYM", "decision": "LONG"}, deep_data)
        assert result["decision"] == "VETO"
        assert result["veto_reason"] == "N7"

    def test_short_rr_at_or_above_min_passes(self):
        # entry=115 (resistance), stop=125 (resistance+atr=10), target=100 -> risk=10, reward=15, RR=1.5
        geo = compute_trade_geometry("SHORT", indicators_1h(support=100, resistance=115, current_price=115, atr=10))
        assert geo is not None
        assert geo["rr"] >= config.MIN_RR

    def test_short_rr_below_min_vetoed(self):
        # entry=105, stop=115, target=100 -> risk=10, reward=5, RR=0.5 < 1.5
        gate = DecisionGate()
        deep_data = {"indicators_1h": indicators_1h(support=100, resistance=105, current_price=105, atr=10)}
        result = gate._apply_trade_geometry_gate("SYM", {"symbol": "SYM", "decision": "SHORT"}, deep_data)
        assert result["decision"] == "VETO"
        assert result["veto_reason"] == "N7"


class TestTradeGeometryATRDistance:
    def test_distance_exactly_one_atr_allowed(self):
        # support=100, resistance=130 (RR=3 to isolate distance gate), atr=10, current 10 away from entry(=support=100) -> distance=1.0
        gate = DecisionGate()
        deep_data = {"indicators_1h": indicators_1h(support=100, resistance=130, current_price=110, atr=10)}
        result = gate._apply_trade_geometry_gate("SYM", {"symbol": "SYM", "decision": "LONG"}, deep_data)
        assert result["decision"] == "LONG"
        assert result["geometry"]["price_distance_atr"] == 1.0

    def test_distance_over_one_atr_vetoed(self):
        gate = DecisionGate()
        deep_data = {"indicators_1h": indicators_1h(support=100, resistance=130, current_price=111, atr=10)}
        result = gate._apply_trade_geometry_gate("SYM", {"symbol": "SYM", "decision": "LONG"}, deep_data)
        assert result["decision"] == "VETO"
        assert result["veto_reason"] == "N5"


class TestTradeGeometryValidation:
    def test_invalid_long_geometry_rejected(self):
        # resistance <= support -> degenerate structure
        geo = compute_trade_geometry("LONG", indicators_1h(support=100, resistance=90, current_price=95, atr=5))
        assert geo is None

    def test_invalid_short_geometry_rejected(self):
        geo = compute_trade_geometry("SHORT", indicators_1h(support=100, resistance=90, current_price=95, atr=5))
        assert geo is None

    def test_atr_non_positive_rejected(self):
        geo = compute_trade_geometry("LONG", indicators_1h(support=100, resistance=115, current_price=100, atr=0))
        assert geo is None
        geo_neg = compute_trade_geometry("LONG", indicators_1h(support=100, resistance=115, current_price=100, atr=-5))
        assert geo_neg is None

    def test_missing_entry_stop_target_cannot_emit_long_short(self):
        gate = DecisionGate()
        deep_data = {"indicators_1h": {}}  # no structure/ATR at all
        result = gate._apply_trade_geometry_gate("SYM", {"symbol": "SYM", "decision": "LONG"}, deep_data)
        assert result["decision"] not in ("LONG", "SHORT")
        assert result["decision"] == "N8"

    def test_non_directional_decision_passes_through_untouched(self):
        gate = DecisionGate()
        original = {"symbol": "SYM", "decision": "WATCH"}
        result = gate._apply_trade_geometry_gate("SYM", original, {"indicators_1h": {}})
        assert result is original
