"""Offline tests for bingx_execution/preflight.py - the mandatory
validation gate applied right before an entry order is ever constructed,
independent of whatever strategy_bridge.translate_signal() already
checked (nothing stops a caller from building/mutating a BingxPlan
directly, bypassing translate_signal entirely).
"""
import unittest

from exchange_core.interface import AccountSnapshot, Capabilities, SymbolRules, TimestampedPrice, TimestampedQuote
from bingx_execution import preflight
from bingx_execution.strategy_bridge import BingxPlan


def _rules(tick_size=0.1, step_size=0.001, min_qty=0.001, min_notional=5.0, tradable=True):
    return SymbolRules(symbol="BTC-USDT", tick_size=tick_size, step_size=step_size, min_qty=min_qty,
                        min_notional=min_notional, quote_asset="USDT", contract_type="PERPETUAL", tradable=tradable)


class FakeAdapter:
    capabilities = Capabilities(hedge_mode=True, isolated_margin=True)

    def __init__(self, *, bid=100.0, ask=100.02, mark=100.01, observed_ms=1000,
                 rules=None, equity=1000.0, available=1000.0, can_trade=True, hedge_mode=True,
                 account_observed_ms=1000, capabilities=None):
        self._quote = TimestampedQuote(observed_ms=observed_ms, bid=bid, ask=ask)
        self._mark = TimestampedPrice(observed_ms=observed_ms, price=mark)
        self._rules = rules or _rules()
        self._equity, self._available = equity, available
        self._can_trade, self._hedge_mode = can_trade, hedge_mode
        self._account_observed_ms = account_observed_ms
        if capabilities is not None:
            self.capabilities = capabilities

    def best_bid_ask(self, symbol):
        return self._quote

    def mark_price(self, symbol):
        return self._mark

    def symbol_rules(self, symbol):
        return self._rules

    def account_snapshot(self):
        return AccountSnapshot(observed_ms=self._account_observed_ms, equity=self._equity, available=self._available,
                                can_trade=self._can_trade, hedge_mode=self._hedge_mode, positions=(), open_orders=())


def _plan(**overrides):
    fields = dict(
        symbol="BTC-USDT", side="BUY", position_side="LONG", quantity=0.05,
        entry=100.0, stop=97.5, target=105.0, expires_ms=100_000,
        setup_id="setup-1", source_binance_symbol="BTCUSDT",
    )
    fields.update(overrides)
    return BingxPlan(**fields)


class TestValidPlanPasses(unittest.TestCase):
    def test_valid_long_plan_passes_and_quantizes(self):
        adapter = FakeAdapter()
        result = preflight.validate_plan_before_submission(_plan(), adapter=adapter, clock=lambda: 1500)
        self.assertEqual(result.side, "BUY")
        self.assertLess(result.stop, result.entry)
        self.assertGreater(result.target, result.entry)
        self.assertGreater(result.quantity, 0)

    def test_valid_short_plan_passes(self):
        adapter = FakeAdapter()
        plan = _plan(side="SELL", position_side="SHORT", stop=102.5, target=95.0)
        result = preflight.validate_plan_before_submission(plan, adapter=adapter, clock=lambda: 1500)
        self.assertGreater(result.stop, result.entry)
        self.assertLess(result.target, result.entry)


class TestGeometryEnforced(unittest.TestCase):
    """Exact repro from independent review: a LONG plan with its stop
    ABOVE entry and target BELOW entry (SHORT-shaped geometry on a BUY
    order), combined with an already-expired expires_ms, previously
    produced a BUY order outright."""

    def test_long_with_inverted_geometry_rejected(self):
        adapter = FakeAdapter()
        plan = _plan(side="BUY", position_side="LONG", entry=100.0, stop=102.5, target=95.0)
        with self.assertRaises(preflight.PlanRejected) as ctx:
            preflight.validate_plan_before_submission(plan, adapter=adapter, clock=lambda: 1500)
        self.assertIn(ctx.exception.reason_code, ("GEOMETRY_INCONSISTENT_WITH_POSITION_SIDE", "TARGET_WRONG_SIDE_OF_ENTRY"))

    def test_side_position_side_mismatch_rejected(self):
        adapter = FakeAdapter()
        plan = _plan(side="BUY", position_side="SHORT")
        with self.assertRaises(preflight.PlanRejected) as ctx:
            preflight.validate_plan_before_submission(plan, adapter=adapter, clock=lambda: 1500)
        self.assertEqual(ctx.exception.reason_code, "SIDE_POSITION_SIDE_MISMATCH")


class TestExpiryEnforced(unittest.TestCase):
    def test_already_expired_plan_rejected(self):
        adapter = FakeAdapter()
        plan = _plan(expires_ms=1000)
        with self.assertRaises(preflight.PlanRejected) as ctx:
            preflight.validate_plan_before_submission(plan, adapter=adapter, clock=lambda: 1500)
        self.assertEqual(ctx.exception.reason_code, "SIGNAL_EXPIRED")

    def test_not_yet_expired_plan_passes(self):
        adapter = FakeAdapter()
        plan = _plan(expires_ms=100_000)
        preflight.validate_plan_before_submission(plan, adapter=adapter, clock=lambda: 1500)  # must not raise


class TestSymbolRulesEnforced(unittest.TestCase):
    def test_untradable_symbol_rejected(self):
        """Enforced by feed.fetch_execution_snapshot() itself (which
        preflight calls) - not duplicated as a second check in preflight,
        since that second check could never be reached."""
        from bingx_execution import feed as feed_mod
        adapter = FakeAdapter(rules=_rules(tradable=False))
        with self.assertRaises(feed_mod.StaleOrInvalidQuote):
            preflight.validate_plan_before_submission(_plan(), adapter=adapter, clock=lambda: 1500)

    def test_below_min_qty_after_quantization_rejected(self):
        adapter = FakeAdapter(rules=_rules(min_qty=1.0))
        with self.assertRaises(preflight.PlanRejected) as ctx:
            preflight.validate_plan_before_submission(_plan(quantity=0.05), adapter=adapter, clock=lambda: 1500)
        self.assertEqual(ctx.exception.reason_code, "BELOW_MIN_QTY")

    def test_below_min_notional_rejected(self):
        adapter = FakeAdapter(rules=_rules(min_notional=100_000.0))
        with self.assertRaises(preflight.PlanRejected) as ctx:
            preflight.validate_plan_before_submission(_plan(quantity=0.05), adapter=adapter, clock=lambda: 1500)
        self.assertEqual(ctx.exception.reason_code, "BELOW_MIN_NOTIONAL")

    def test_quantity_rounds_down_to_step_size(self):
        adapter = FakeAdapter(rules=_rules(step_size=0.01, min_qty=0.001, min_notional=1.0))
        result = preflight.validate_plan_before_submission(_plan(quantity=0.0567), adapter=adapter, clock=lambda: 1500)
        self.assertAlmostEqual(result.quantity, 0.05)  # rounded DOWN, never up

    def test_price_quantized_to_tick_size(self):
        adapter = FakeAdapter(rules=_rules(tick_size=0.5))
        result = preflight.validate_plan_before_submission(_plan(entry=100.23), adapter=adapter, clock=lambda: 1500)
        self.assertAlmostEqual(result.entry % 0.5, 0.0, places=6)


class TestAccountPermissionEnforced(unittest.TestCase):
    """Point 4's explicit requirement: an unknown/unverified account
    capability must NOT be treated as permission to trade."""

    def test_can_trade_none_rejected(self):
        adapter = FakeAdapter(can_trade=None)
        with self.assertRaises(preflight.PlanRejected) as ctx:
            preflight.validate_plan_before_submission(_plan(), adapter=adapter, clock=lambda: 1500)
        self.assertEqual(ctx.exception.reason_code, "TRADE_PERMISSION_NOT_CONFIRMED")

    def test_can_trade_false_rejected(self):
        adapter = FakeAdapter(can_trade=False)
        with self.assertRaises(preflight.PlanRejected) as ctx:
            preflight.validate_plan_before_submission(_plan(), adapter=adapter, clock=lambda: 1500)
        self.assertEqual(ctx.exception.reason_code, "TRADE_PERMISSION_NOT_CONFIRMED")

    def test_hedge_mode_none_rejected_when_capability_requires_it(self):
        adapter = FakeAdapter(hedge_mode=None)
        with self.assertRaises(preflight.PlanRejected) as ctx:
            preflight.validate_plan_before_submission(_plan(), adapter=adapter, clock=lambda: 1500)
        self.assertEqual(ctx.exception.reason_code, "HEDGE_MODE_NOT_CONFIRMED")

    def test_can_trade_and_hedge_mode_true_passes(self):
        adapter = FakeAdapter(can_trade=True, hedge_mode=True)
        preflight.validate_plan_before_submission(_plan(), adapter=adapter, clock=lambda: 1500)  # must not raise

    def test_stale_account_snapshot_rejected(self):
        # Quote/mark are stamped FRESH relative to the clock used below
        # (so the quote-freshness check inside fetch_execution_snapshot
        # passes) while the account snapshot is stale - isolating the
        # account-freshness check specifically.
        clock_value = 1000 + 20_000
        adapter = FakeAdapter(observed_ms=clock_value - 100, account_observed_ms=1000)
        with self.assertRaises(preflight.PlanRejected) as ctx:
            preflight.validate_plan_before_submission(_plan(), adapter=adapter, clock=lambda: clock_value, max_quote_age_ms=10_000)
        self.assertEqual(ctx.exception.reason_code, "STALE_ACCOUNT_SNAPSHOT")

    def test_zero_equity_rejected(self):
        adapter = FakeAdapter(equity=0.0)
        with self.assertRaises(preflight.PlanRejected) as ctx:
            preflight.validate_plan_before_submission(_plan(), adapter=adapter, clock=lambda: 1500)
        self.assertEqual(ctx.exception.reason_code, "INVALID_ACCOUNT_EQUITY")

    def test_isolated_margin_not_confirmed_rejected(self):
        """No verified field exists for per-symbol leverage at all - the
        one margin-mode capability this package DOES have evidence for
        (isolated_margin) must be True, or refuse rather than silently
        assume the sizing math's implicit margin assumptions hold."""
        adapter = FakeAdapter(capabilities=Capabilities(hedge_mode=True, isolated_margin=False))
        with self.assertRaises(preflight.PlanRejected) as ctx:
            preflight.validate_plan_before_submission(_plan(), adapter=adapter, clock=lambda: 1500)
        self.assertEqual(ctx.exception.reason_code, "MARGIN_MODE_NOT_CONFIRMED")


class TestNotionalAndRiskCapsEnforced(unittest.TestCase):
    """Third-round review's exact repro: equity=1, available=1, a
    perfectly valid-direction plan with quantity=1000/entry=100 (a
    $100,000 notional order against $1 of equity) passed every prior
    check - nothing enforced an upper bound on order size at all."""

    def test_extreme_notional_relative_to_tiny_equity_rejected(self):
        adapter = FakeAdapter(equity=1.0, available=1.0, rules=_rules(min_qty=0.001, min_notional=0.01))
        with self.assertRaises(preflight.PlanRejected) as ctx:
            preflight.validate_plan_before_submission(
                _plan(quantity=1000.0, entry=100.0, stop=97.5, target=105.0),
                adapter=adapter, clock=lambda: 1500,
            )
        self.assertIn(ctx.exception.reason_code, ("NOTIONAL_EXCEEDS_EQUITY_CAP", "NOTIONAL_EXCEEDS_AVAILABLE_CAP"))

    def test_notional_within_equity_cap_but_over_available_cap_rejected(self):
        # equity=10000 (20% cap = 2000 notional headroom) but available=100
        # (80% cap = 80 notional headroom) - a plan sized to fit the
        # equity cap alone must still be rejected on the available cap.
        adapter = FakeAdapter(equity=10_000.0, available=100.0, rules=_rules(min_qty=0.001, min_notional=0.01))
        with self.assertRaises(preflight.PlanRejected) as ctx:
            preflight.validate_plan_before_submission(
                _plan(quantity=1.0, entry=100.0, stop=97.5, target=105.0),  # notional=100 > 80% of 100
                adapter=adapter, clock=lambda: 1500,
            )
        self.assertEqual(ctx.exception.reason_code, "NOTIONAL_EXCEEDS_AVAILABLE_CAP")

    def test_estimated_stop_cost_exceeding_budget_rejected(self):
        # notional/equity = 150/1000 = 15% (comfortably under the 20%
        # notional cap), but a 4% stop distance drives the estimated
        # stop-loss cost fraction (0.15 * (0.04 + 0.2% slippage) = 0.63%)
        # over the separate 0.5% budget - proving the two caps are
        # independently enforced, not just the notional one.
        adapter = FakeAdapter(equity=1000.0, available=1000.0, rules=_rules(tick_size=0.01, min_qty=0.001, min_notional=0.01))
        with self.assertRaises(preflight.PlanRejected) as ctx:
            preflight.validate_plan_before_submission(
                _plan(quantity=1.5, entry=100.0, stop=96.0, target=110.0),
                adapter=adapter, clock=lambda: 1500,
            )
        self.assertEqual(ctx.exception.reason_code, "ESTIMATED_STOP_COST_EXCEEDS_BUDGET")

    def test_reasonably_sized_plan_within_all_caps_passes(self):
        adapter = FakeAdapter(equity=1000.0, available=1000.0, rules=_rules(min_qty=0.001, min_notional=0.01))
        result = preflight.validate_plan_before_submission(
            _plan(quantity=0.5, entry=100.0, stop=97.5, target=105.0),
            adapter=adapter, clock=lambda: 1500,
        )
        self.assertGreater(result.quantity, 0)


if __name__ == "__main__":
    unittest.main()
