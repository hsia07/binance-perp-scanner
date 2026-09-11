"""Offline tests for bingx_execution/feed.py - fetching and validating a
fresh BingX execution snapshot before a cross-exchange signal is sized.
"""
import unittest

from exchange_core.interface import SymbolRules, TimestampedPrice, TimestampedQuote
from bingx_execution import feed, risk


def _rules(tradable=True):
    return SymbolRules(symbol="BTC-USDT", tick_size=0.1, step_size=0.001, min_qty=0.001,
                        min_notional=5.0, quote_asset="USDT", contract_type="PERPETUAL", tradable=tradable)


class FakeAdapter:
    def __init__(self, *, quote, mark, rules):
        self._quote, self._mark, self._rules = quote, mark, rules

    def best_bid_ask(self, symbol):
        return self._quote

    def mark_price(self, symbol):
        return self._mark

    def symbol_rules(self, symbol):
        return self._rules


class _AdvancingClock:
    """A clock that advances on every read, standing in for real network
    latency between when the exchange stamps a response's observed_ms
    and when the caller can actually check it."""

    def __init__(self, start=1000, step=5):
        self.value = start
        self.step = step

    def __call__(self):
        self.value += self.step
        return self.value


class FakeAdapterWithLiveClock:
    """best_bid_ask()/mark_price() stamp observed_ms from the SAME live
    (advancing) clock the freshness check will later read - reproducing
    how the real BingXVstAdapter behaves (it stamps via its own client's
    clock at call time), unlike FakeAdapter's static pre-built values."""

    def __init__(self, clock, *, bid=100.0, ask=100.02, mark=100.01, tradable=True):
        self._clock = clock
        self._bid, self._ask, self._mark = bid, ask, mark
        self._rules = _rules(tradable=tradable)

    def best_bid_ask(self, symbol):
        return TimestampedQuote(observed_ms=self._clock(), bid=self._bid, ask=self._ask)

    def mark_price(self, symbol):
        return TimestampedPrice(observed_ms=self._clock(), price=self._mark)

    def symbol_rules(self, symbol):
        return self._rules


class TestFetchExecutionSnapshot(unittest.TestCase):
    def test_fresh_valid_quote_returns_snapshot(self):
        adapter = FakeAdapter(
            quote=TimestampedQuote(observed_ms=1000, bid=100.0, ask=100.05),
            mark=TimestampedPrice(observed_ms=1000, price=100.02),
            rules=_rules(),
        )
        snap = feed.fetch_execution_snapshot(adapter, "BTC-USDT", clock=lambda: 1500)
        self.assertEqual(snap.symbol, "BTC-USDT")
        self.assertEqual(snap.quote.bid, 100.0)

    def test_stale_quote_rejected(self):
        adapter = FakeAdapter(
            quote=TimestampedQuote(observed_ms=1000, bid=100.0, ask=100.05),
            mark=TimestampedPrice(observed_ms=1000, price=100.02),
            rules=_rules(),
        )
        with self.assertRaises(risk.RiskRejected):
            feed.fetch_execution_snapshot(adapter, "BTC-USDT", clock=lambda: 1000 + 20_000, max_quote_age_ms=10_000)

    def test_wide_spread_rejected(self):
        adapter = FakeAdapter(
            quote=TimestampedQuote(observed_ms=1000, bid=100.0, ask=101.0),
            mark=TimestampedPrice(observed_ms=1000, price=100.5),
            rules=_rules(),
        )
        with self.assertRaises(risk.RiskRejected):
            feed.fetch_execution_snapshot(adapter, "BTC-USDT", clock=lambda: 1500, max_spread_bps=10.0)

    def test_untradable_symbol_rejected(self):
        adapter = FakeAdapter(
            quote=TimestampedQuote(observed_ms=1000, bid=100.0, ask=100.05),
            mark=TimestampedPrice(observed_ms=1000, price=100.02),
            rules=_rules(tradable=False),
        )
        with self.assertRaises(feed.StaleOrInvalidQuote):
            feed.fetch_execution_snapshot(adapter, "BTC-USDT", clock=lambda: 1500)

    # --- point 5.1 regression: clock must be read AFTER data collection ---

    def test_real_network_latency_between_calls_does_not_spuriously_raise(self):
        """Independent review's exact repro: a `now_ms` captured before the
        (real, time-consuming) data-collection calls, then compared
        against observed_ms timestamps stamped AFTER those calls return,
        goes NEGATIVE even for a few ms of real latency - spuriously
        raising QUOTE_FROM_THE_FUTURE on every call. Using a live,
        per-call-advancing clock (simulating real elapsed time during the
        three network round-trips inside fetch_execution_snapshot) must
        NOT raise, because the freshness check now reads the clock ONCE,
        AFTER all three calls complete."""
        clock = _AdvancingClock(start=1000, step=5)
        adapter = FakeAdapterWithLiveClock(clock)
        snap = feed.fetch_execution_snapshot(adapter, "BTC-USDT", clock=clock, max_quote_age_ms=10_000)
        self.assertIsNotNone(snap)

    def test_clock_is_read_after_data_collection_not_before(self):
        """A structural check of ordering: best_bid_ask()/mark_price()/
        symbol_rules() must each be called BEFORE the clock is ever read,
        proving the freshness check uses "now" as of after data
        collection completes, not some earlier instant."""
        call_order = []

        class OrderedAdapter:
            def best_bid_ask(self, symbol):
                call_order.append("best_bid_ask")
                return TimestampedQuote(observed_ms=500, bid=100.0, ask=100.02)

            def mark_price(self, symbol):
                call_order.append("mark_price")
                return TimestampedPrice(observed_ms=500, price=100.01)

            def symbol_rules(self, symbol):
                call_order.append("symbol_rules")
                return _rules()

        def clock():
            call_order.append("clock")
            return 1000

        feed.fetch_execution_snapshot(OrderedAdapter(), "BTC-USDT", clock=clock, max_quote_age_ms=10_000)
        self.assertEqual(call_order.count("clock"), 1)
        self.assertEqual(call_order.index("clock"), 3)  # after all three data-collection calls
        self.assertEqual(set(call_order[:3]), {"best_bid_ask", "mark_price", "symbol_rules"})


class TestCrossExchangeDeviation(unittest.TestCase):
    def test_within_bound_passes(self):
        feed.check_cross_exchange_deviation(binance_reference_price=100.0, bingx_mark=100.2, max_deviation_bps=50.0)  # must not raise

    def test_beyond_bound_rejected(self):
        with self.assertRaises(risk.RiskRejected) as ctx:
            feed.check_cross_exchange_deviation(binance_reference_price=100.0, bingx_mark=102.0, max_deviation_bps=50.0)
        self.assertEqual(ctx.exception.reason_code, "CROSS_EXCHANGE_DEVIATION_TOO_LARGE")

    def test_non_positive_prices_rejected(self):
        with self.assertRaises(risk.RiskRejected):
            feed.check_cross_exchange_deviation(binance_reference_price=0.0, bingx_mark=100.0)


if __name__ == "__main__":
    unittest.main()
