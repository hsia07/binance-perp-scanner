"""Offline tests for bingx_execution/strategy_bridge.py - translating a
Binance-origin trading_core.strategy signal into a validated, re-priced,
re-sized BingX order plan.
"""
import unittest

from exchange_core.interface import SymbolRules, TimestampedPrice, TimestampedQuote
from bingx_execution import risk, strategy_bridge
from bingx_execution.symbol_map import SymbolMappingError


def _rules():
    return SymbolRules(symbol="BTC-USDT", tick_size=0.1, step_size=0.001, min_qty=0.001,
                        min_notional=5.0, quote_asset="USDT", contract_type="PERPETUAL", tradable=True)


class FakeAdapter:
    def __init__(self, *, bid, ask, mark, observed_ms=1000):
        self._quote = TimestampedQuote(observed_ms=observed_ms, bid=bid, ask=ask)
        self._mark = TimestampedPrice(observed_ms=observed_ms, price=mark)

    def best_bid_ask(self, symbol):
        return self._quote

    def mark_price(self, symbol):
        return self._mark

    def symbol_rules(self, symbol):
        return _rules()


def _binance_plan(**overrides):
    # entry/stop/target use a 2.5% stop distance with a 2:1 reward:risk -
    # a 1% distance (e.g. stop=99 on entry=100) legitimately demands MORE
    # notional than risk.py's 20%-of-equity cap allows at the 0.5% risk
    # budget (see qa_bingx/test_state_and_risk.py's own test fixtures for
    # the same reasoning), so a tighter stop would fail sizing for a
    # reason unrelated to whatever this test is actually checking.
    plan = {
        "setup_id": "abc123", "symbol": "BTCUSDT", "side": "LONG",
        "entry": 100.0, "stop": 97.5, "target": 105.0,
        "created_ms": 1000, "signal_bar_ms": 1000, "expires_ms": 100_000,
        "strategy_version": "breakout-retest-research-v1", "atr": 1.0, "reason": "BREAKOUT_RETEST_CONFIRMED",
    }
    plan.update(overrides)
    return plan


class TestTranslateSignal(unittest.TestCase):
    def test_valid_signal_translated(self):
        adapter = FakeAdapter(bid=100.0, ask=100.02, mark=100.01)
        plan = strategy_bridge.translate_signal(
            _binance_plan(), adapter=adapter, account_equity=1000.0, account_available=1000.0, clock=lambda: 1500,
        )
        self.assertEqual(plan.symbol, "BTC-USDT")
        self.assertEqual(plan.side, "BUY")
        self.assertEqual(plan.position_side, "LONG")
        self.assertGreater(plan.quantity, 0)
        self.assertLess(plan.stop, plan.entry)
        self.assertGreater(plan.target, plan.entry)

    def test_short_side_translated(self):
        adapter = FakeAdapter(bid=100.0, ask=100.02, mark=100.01)
        plan = strategy_bridge.translate_signal(
            _binance_plan(side="SHORT", stop=102.5, target=95.0),
            adapter=adapter, account_equity=1000.0, account_available=1000.0, clock=lambda: 1500,
        )
        self.assertEqual(plan.side, "SELL")
        self.assertEqual(plan.position_side, "SHORT")
        self.assertGreater(plan.stop, plan.entry)
        self.assertLess(plan.target, plan.entry)

    def test_unmappable_symbol_rejected(self):
        adapter = FakeAdapter(bid=100.0, ask=100.02, mark=100.01)
        with self.assertRaises(ValueError):
            strategy_bridge.translate_signal(
                _binance_plan(symbol="BTCBUSD"), adapter=adapter, account_equity=1000.0, account_available=1000.0, clock=lambda: 1500,
            )

    def test_excessive_cross_exchange_deviation_rejected(self):
        """BingX mark is >50bps away from the Binance entry price the
        signal's levels were computed against."""
        adapter = FakeAdapter(bid=105.0, ask=105.02, mark=105.01)
        with self.assertRaises(risk.RiskRejected) as ctx:
            strategy_bridge.translate_signal(
                _binance_plan(), adapter=adapter, account_equity=1000.0, account_available=1000.0, clock=lambda: 1500,
            )
        self.assertEqual(ctx.exception.reason_code, "CROSS_EXCHANGE_DEVIATION_TOO_LARGE")

    def test_geometry_scaling_preserves_direction_even_with_small_deviation(self):
        """A small (within-bound, 30bps) deviation still re-derives entry/
        stop/target proportionally onto BingX's own mark - never the raw
        Binance levels verbatim."""
        adapter = FakeAdapter(bid=100.3, ask=100.32, mark=100.3)
        plan = strategy_bridge.translate_signal(
            _binance_plan(), adapter=adapter, account_equity=1000.0, account_available=1000.0, clock=lambda: 1500,
        )
        self.assertEqual(plan.entry, 100.3)   # BingX's own mark, not Binance's 100.0
        self.assertNotEqual(plan.stop, 97.5)  # re-derived, not copied verbatim

    def test_insufficient_reward_risk_on_source_signal_rejected(self):
        """A signal whose own reward:risk ratio is already below the floor
        must be rejected even after faithful proportional re-pricing."""
        adapter = FakeAdapter(bid=100.0, ask=100.02, mark=100.01)
        with self.assertRaises(risk.RiskRejected) as ctx:
            strategy_bridge.translate_signal(
                _binance_plan(target=99.5), adapter=adapter, account_equity=1000.0, account_available=1000.0, clock=lambda: 1500,
                min_reward_risk_ratio=1.0,
            )
        self.assertIn(ctx.exception.reason_code, ("REWARD_RISK_TOO_LOW", "TARGET_WRONG_SIDE_OF_ENTRY"))

    def test_unrecognized_side_rejected(self):
        adapter = FakeAdapter(bid=100.0, ask=100.02, mark=100.01)
        with self.assertRaises(ValueError):
            strategy_bridge.translate_signal(
                _binance_plan(side="SIDEWAYS"), adapter=adapter, account_equity=1000.0, account_available=1000.0, clock=lambda: 1500,
            )


if __name__ == "__main__":
    unittest.main()
