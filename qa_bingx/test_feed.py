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


class TestFetchExecutionSnapshot(unittest.TestCase):
    def test_fresh_valid_quote_returns_snapshot(self):
        adapter = FakeAdapter(
            quote=TimestampedQuote(observed_ms=1000, bid=100.0, ask=100.05),
            mark=TimestampedPrice(observed_ms=1000, price=100.02),
            rules=_rules(),
        )
        snap = feed.fetch_execution_snapshot(adapter, "BTC-USDT", now_ms=1500)
        self.assertEqual(snap.symbol, "BTC-USDT")
        self.assertEqual(snap.quote.bid, 100.0)

    def test_stale_quote_rejected(self):
        adapter = FakeAdapter(
            quote=TimestampedQuote(observed_ms=1000, bid=100.0, ask=100.05),
            mark=TimestampedPrice(observed_ms=1000, price=100.02),
            rules=_rules(),
        )
        with self.assertRaises(risk.RiskRejected):
            feed.fetch_execution_snapshot(adapter, "BTC-USDT", now_ms=1000 + 20_000, max_quote_age_ms=10_000)

    def test_wide_spread_rejected(self):
        adapter = FakeAdapter(
            quote=TimestampedQuote(observed_ms=1000, bid=100.0, ask=101.0),
            mark=TimestampedPrice(observed_ms=1000, price=100.5),
            rules=_rules(),
        )
        with self.assertRaises(risk.RiskRejected):
            feed.fetch_execution_snapshot(adapter, "BTC-USDT", now_ms=1500, max_spread_bps=10.0)

    def test_untradable_symbol_rejected(self):
        adapter = FakeAdapter(
            quote=TimestampedQuote(observed_ms=1000, bid=100.0, ask=100.05),
            mark=TimestampedPrice(observed_ms=1000, price=100.02),
            rules=_rules(tradable=False),
        )
        with self.assertRaises(feed.StaleOrInvalidQuote):
            feed.fetch_execution_snapshot(adapter, "BTC-USDT", now_ms=1500)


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
