"""Offline tests for bingx_execution/adapter.py - the exchange-neutral
bridge. No network calls. Focus: capability enforcement (unsupported ->
reject, never silently degrade to Binance-like behavior) and defensive
response parsing (unrecognized shape -> raise/UNKNOWN, never guess).
"""
import unittest

from exchange_core.errors import ExchangeError as NeutralExchangeError, OrdersLocked as NeutralOrdersLocked
from exchange_core.interface import OrderRequest
from bingx_execution.adapter import BingXVstAdapter, BINGX_VST_CAPABILITIES
from bingx_execution.client import BingXVstClient, Credentials, ExchangeError as ClientExchangeError


def creds():
    return Credentials(key="k", secret="s")


class FakeLowLevelClient:
    """Stands in for bingx_execution.client.BingXVstClient at the level
    adapter.py actually calls (balance/positions/open_orders/create_order/
    etc.) - scripts return values per method name."""

    environment = "BINGX_VST"

    def __init__(self, **scripted):
        self._scripted = scripted
        self.calls = []

    def __getattr__(self, name):
        def method(*args, **kwargs):
            self.calls.append((name, args, kwargs))
            value = self._scripted.get(name)
            if isinstance(value, Exception):
                raise value
            if callable(value):
                return value(*args, **kwargs)
            return value
        return method


class TestCapabilityDefaults(unittest.TestCase):
    def test_every_unverified_capability_is_false(self):
        c = BINGX_VST_CAPABILITIES
        self.assertFalse(c.one_way_mode)
        self.assertFalse(c.cross_margin)
        self.assertFalse(c.reduce_only_flag)
        self.assertFalse(c.close_position_flag)
        self.assertFalse(c.conditional_orders_are_separate_book)
        self.assertFalse(c.owned_client_order_id)
        self.assertFalse(c.order_query_by_client_id)
        self.assertFalse(c.user_data_stream)
        self.assertFalse(c.partial_fill_reporting)

    def test_evidenced_capabilities_are_true(self):
        c = BINGX_VST_CAPABILITIES
        self.assertTrue(c.hedge_mode)
        self.assertTrue(c.stop_market_order)
        self.assertTrue(c.take_profit_market_order)

    def test_sl_tp_request_acceptance_and_atomicity_are_not_conflated(self):
        """PR #5 blocker 7 regression: accepting a stopLoss/takeProfit
        request parameter is NOT evidence of atomic execution-side
        protection. The two must be separate flags, and only the weaker,
        actually-evidenced one may be True."""
        c = BINGX_VST_CAPABILITIES
        self.assertTrue(c.sl_tp_attach_request_accepted)
        self.assertFalse(c.atomic_sl_tp_attach)


class TestReduceOnlyRejected(unittest.TestCase):
    def test_create_order_with_reduce_only_raises_before_any_network_call(self):
        low = FakeLowLevelClient()
        adapter = BingXVstAdapter(low)
        req = OrderRequest(
            symbol="BTC-USDT", side="SELL", position_side="LONG", order_type="MARKET",
            quantity=1.0, client_id="local-1", reduce_only=True,
        )
        with self.assertRaises(NeutralOrdersLocked):
            adapter.create_order(req)
        self.assertEqual(low.calls, [])  # must fail BEFORE touching the client at all


class TestOrderIdOnlyAddressing(unittest.TestCase):
    def test_query_order_by_client_id_is_rejected(self):
        adapter = BingXVstAdapter(FakeLowLevelClient())
        with self.assertRaises(NeutralOrdersLocked):
            adapter.query_order("BTC-USDT", "local-client-id-1")

    def test_cancel_order_by_client_id_is_rejected(self):
        adapter = BingXVstAdapter(FakeLowLevelClient())
        with self.assertRaises(NeutralOrdersLocked):
            adapter.cancel_order("BTC-USDT", "local-client-id-1")

    def test_query_order_by_id_works(self):
        low = FakeLowLevelClient(query_order={"data": {"order": {"orderId": 123, "status": "FILLED", "executedQty": "1.0", "avgPrice": "50000"}}})
        adapter = BingXVstAdapter(low)
        result = adapter.query_order_by_id("BTC-USDT", "123")
        self.assertEqual(result.status, "FILLED")
        self.assertEqual(result.filled_qty, 1.0)
        self.assertEqual(result.avg_price, 50000.0)

    def test_query_order_by_id_none_when_not_found(self):
        low = FakeLowLevelClient(query_order=None)
        adapter = BingXVstAdapter(low)
        self.assertIsNone(adapter.query_order_by_id("BTC-USDT", "999"))


class TestCreateOrderDefensiveParsing(unittest.TestCase):
    def test_missing_order_id_marks_unknown_not_crash(self):
        low = FakeLowLevelClient(create_order={"code": 0, "data": {"order": {"status": "NEW"}}})  # no orderId anywhere
        adapter = BingXVstAdapter(low)
        req = OrderRequest(symbol="BTC-USDT", side="BUY", position_side="LONG", order_type="MARKET", quantity=1.0, client_id="c1")
        result = adapter.create_order(req)
        self.assertIsNone(result.order_id)
        self.assertEqual(result.status, "UNKNOWN")

    def test_recognized_order_id_shape_parsed(self):
        low = FakeLowLevelClient(create_order={"code": 0, "data": {"order": {"orderId": 2068753430981730304, "status": "NEW"}}})
        adapter = BingXVstAdapter(low)
        req = OrderRequest(symbol="BTC-USDT", side="BUY", position_side="LONG", order_type="MARKET", quantity=1.0, client_id="c1")
        result = adapter.create_order(req)
        self.assertEqual(result.order_id, "2068753430981730304")
        self.assertEqual(result.client_id, "c1")  # local tracking key echoed back, never sent to the exchange

    def test_limit_order_without_price_rejected_locally(self):
        adapter = BingXVstAdapter(FakeLowLevelClient())
        req = OrderRequest(symbol="BTC-USDT", side="BUY", position_side="LONG", order_type="LIMIT", quantity=1.0, client_id="c1")
        with self.assertRaises(ValueError):
            adapter.create_order(req)

    def test_stop_market_without_stop_price_rejected_locally(self):
        adapter = BingXVstAdapter(FakeLowLevelClient())
        req = OrderRequest(symbol="BTC-USDT", side="SELL", position_side="LONG", order_type="STOP_MARKET", quantity=1.0, client_id="c1")
        with self.assertRaises(ValueError):
            adapter.create_order(req)

    def test_unsupported_order_type_rejected(self):
        adapter = BingXVstAdapter(FakeLowLevelClient())
        req = OrderRequest(symbol="BTC-USDT", side="BUY", position_side="LONG", order_type="TRAILING_STOP", quantity=1.0, client_id="c1")
        with self.assertRaises(ValueError):
            adapter.create_order(req)


class TestErrorTranslationIsNeutral(unittest.TestCase):
    def test_client_exchange_error_becomes_neutral_exchange_error(self):
        low = FakeLowLevelClient(balance=ClientExchangeError(80001, unknown=False))
        adapter = BingXVstAdapter(low)
        with self.assertRaises(NeutralExchangeError) as ctx:
            adapter._translate_errors(low.balance)
        self.assertEqual(ctx.exception.native_code, 80001)


class TestSnapshotDefensiveParsing(unittest.TestCase):
    def test_unrecognized_balance_shape_raises_rather_than_guess(self):
        low = FakeLowLevelClient(
            server_time_ms=1000,
            balance={"data": {"somethingElse": {}}},
        )
        adapter = BingXVstAdapter(low)
        with self.assertRaises(ValueError):
            adapter.account_snapshot()

    def test_recognized_balance_shape_parses_equity_and_available(self):
        low = FakeLowLevelClient(
            server_time_ms=1000,
            balance={"data": {"balance": {"equity": "119.5", "availableMargin": "95.2"}}},
            positions={"data": []},
            open_orders={"data": []},
        )
        adapter = BingXVstAdapter(low)
        snap = adapter.account_snapshot()
        self.assertEqual(snap.equity, 119.5)
        self.assertEqual(snap.available, 95.2)
        self.assertIsNone(snap.hedge_mode)  # honestly unconfirmed, never guessed True/False
        self.assertIsNone(snap.can_trade)   # PR #5 blocker 2: never hardcoded True

    def test_malformed_positions_shape_raises_rather_than_empty(self):
        """PR #5 blocker 2 regression: a positions response that isn't a
        list must be rejected, never silently treated as 'no positions'."""
        low = FakeLowLevelClient(
            server_time_ms=1000,
            balance={"data": {"balance": {"equity": "100", "availableMargin": "80"}}},
            positions={"data": {"unexpected": "shape"}},
            open_orders={"data": []},
        )
        adapter = BingXVstAdapter(low)
        with self.assertRaises(ValueError):
            adapter.account_snapshot()

    def test_malformed_open_orders_shape_raises_rather_than_empty(self):
        low = FakeLowLevelClient(
            server_time_ms=1000,
            balance={"data": {"balance": {"equity": "100", "availableMargin": "80"}}},
            positions={"data": []},
            open_orders={"data": "not-a-list-or-dict-of-orders"},
        )
        adapter = BingXVstAdapter(low)
        with self.assertRaises(ValueError):
            adapter.account_snapshot()

    def test_positions_present_and_well_formed_round_trips(self):
        low = FakeLowLevelClient(
            server_time_ms=1000,
            balance={"data": {"balance": {"equity": "100", "availableMargin": "80"}}},
            positions={"data": [{"symbol": "BTC-USDT", "positionAmt": "0.5"}]},
            open_orders={"data": []},
        )
        adapter = BingXVstAdapter(low)
        snap = adapter.account_snapshot()
        self.assertEqual(len(snap.positions), 1)


class TestOpenOrdersDefensiveParsing(unittest.TestCase):
    def test_malformed_rows_shape_raises_rather_than_empty(self):
        low = FakeLowLevelClient(open_orders={"data": "not-a-list"})
        adapter = BingXVstAdapter(low)
        with self.assertRaises(ValueError):
            adapter.open_orders("BTC-USDT")

    def test_malformed_row_raises_rather_than_silently_dropped(self):
        """PR #5 blocker 2 regression: a row missing 'orderId' must not be
        silently skipped - that would hide a real open order."""
        low = FakeLowLevelClient(open_orders={"data": [{"symbol": "BTC-USDT", "status": "NEW"}]})
        adapter = BingXVstAdapter(low)
        with self.assertRaises(ValueError):
            adapter.open_orders("BTC-USDT")

    def test_well_formed_rows_round_trip(self):
        low = FakeLowLevelClient(open_orders={"data": [{"orderId": 42, "status": "NEW", "executedQty": "0"}]})
        adapter = BingXVstAdapter(low)
        results = adapter.open_orders("BTC-USDT")
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].order_id, "42")


class TestClosePositionCapabilityEnforced(unittest.TestCase):
    def test_close_position_rejected_before_any_network_call(self):
        """PR #5 blocker 4 regression: close_position=True must never be
        silently downgraded to an ordinary opposite-side order."""
        low = FakeLowLevelClient()
        adapter = BingXVstAdapter(low)
        req = OrderRequest(
            symbol="BTC-USDT", side="SELL", position_side="LONG", order_type="MARKET",
            quantity=1.0, client_id="local-1", close_position=True,
        )
        with self.assertRaises(NeutralOrdersLocked):
            adapter.create_order(req)
        self.assertEqual(low.calls, [])  # must fail BEFORE touching the client at all


class TestCancelOrderRequiresAuthoritativeConfirmation(unittest.TestCase):
    """PR #5 blocker 3 regressions: a non-raising cancel response is not
    proof of cancellation. Only a terminal status - from the cancel
    response itself, or from a follow-up query - may be reported;
    everything else stays UNKNOWN."""

    def test_ambiguous_cancel_response_with_no_query_confirmation_stays_unknown(self):
        """Reproduces the exact PR #5 report: {"code": 0, "data": {}} from
        the cancel call, and the follow-up query also finds nothing
        terminal (order not found - itself ambiguous)."""
        low = FakeLowLevelClient(cancel_order={"code": 0, "data": {}}, query_order=None)
        adapter = BingXVstAdapter(low)
        result = adapter.cancel_order_by_id("BTC-USDT", "123")
        self.assertEqual(result.status, "UNKNOWN")

    def test_cancel_response_with_explicit_canceled_status_accepted(self):
        low = FakeLowLevelClient(cancel_order={"data": {"order": {"orderId": 123, "status": "CANCELED"}}})
        adapter = BingXVstAdapter(low)
        result = adapter.cancel_order_by_id("BTC-USDT", "123")
        self.assertEqual(result.status, "CANCELED")

    def test_ambiguous_cancel_confirmed_canceled_by_followup_query(self):
        low = FakeLowLevelClient(
            cancel_order={"code": 0, "data": {}},
            query_order={"data": {"order": {"orderId": 123, "status": "CANCELED"}}},
        )
        adapter = BingXVstAdapter(low)
        result = adapter.cancel_order_by_id("BTC-USDT", "123")
        self.assertEqual(result.status, "CANCELED")

    def test_ambiguous_cancel_with_still_open_followup_query_stays_unknown(self):
        """The order is confirmed to still exist and NOT be terminal -
        cancel plainly didn't take effect (yet); must not be reported as
        CANCELED just because the original cancel call didn't raise."""
        low = FakeLowLevelClient(
            cancel_order={"code": 0, "data": {}},
            query_order={"data": {"order": {"orderId": 123, "status": "NEW"}}},
        )
        adapter = BingXVstAdapter(low)
        result = adapter.cancel_order_by_id("BTC-USDT", "123")
        self.assertEqual(result.status, "UNKNOWN")


class TestTimestampedMarketData(unittest.TestCase):
    def test_mark_price_carries_observed_ms(self):
        low = FakeLowLevelClient(premium_index={"data": {"markPrice": "50000.5"}}, clock=lambda: 12345)
        adapter = BingXVstAdapter(low)
        result = adapter.mark_price("BTC-USDT")
        self.assertEqual(result.price, 50000.5)
        self.assertEqual(result.observed_ms, 12345)

    def test_best_bid_ask_carries_observed_ms(self):
        low = FakeLowLevelClient(book_ticker={"data": {"bidPrice": "100", "askPrice": "100.1"}}, clock=lambda: 6789)
        adapter = BingXVstAdapter(low)
        result = adapter.best_bid_ask("BTC-USDT")
        self.assertEqual((result.bid, result.ask), (100.0, 100.1))
        self.assertEqual(result.observed_ms, 6789)


class TestRealAdapterConstructsOverFakeTransport(unittest.TestCase):
    """End-to-end through the REAL client.py (not FakeLowLevelClient),
    with only the HTTP transport faked - proves the adapter and the real
    client's request-shaping actually fit together."""

    def test_create_order_end_to_end_with_fake_transport(self):
        def clock_seq(*values):
            it = iter(values)
            return lambda: next(it)

        calls = []

        def transport(method, url, params, headers):
            calls.append((method, url, dict(params)))
            if url.endswith("/server/time"):
                return 200, {"code": 0, "data": {"serverTime": 1000}}
            if url.endswith("/trade/order") and method == "POST":
                return 200, {"code": 0, "data": {"order": {"orderId": 777, "status": "NEW"}}}
            raise AssertionError(f"unexpected call: {method} {url}")

        real_client = BingXVstClient(creds(), enable_orders=True, transport=transport, clock=clock_seq(1000, 1000, 1000))
        adapter = BingXVstAdapter(real_client)
        req = OrderRequest(symbol="BTC-USDT", side="BUY", position_side="LONG", order_type="MARKET", quantity=0.01, client_id="local-1")
        result = adapter.create_order(req)
        self.assertEqual(result.order_id, "777")
        self.assertEqual(result.status, "NEW")


class TestEquityAvailableNoTruthinessFallback(unittest.TestCase):
    """Independent second-round review: `x.get("equity") or x.get("balance")
    or 0` silently replaces a genuine, meaningful equity of 0.0 with
    whatever OTHER field happens to be truthy, because 0.0 is falsy in
    Python - "really is zero" and "field is absent" were indistinguishable."""

    def test_equity_of_exactly_zero_is_not_replaced_by_balance_field(self):
        low = FakeLowLevelClient(
            server_time_ms=1000,
            balance={"data": {"balance": {"equity": 0.0, "balance": 999.0, "availableMargin": "10"}}},
            positions={"data": []},
            open_orders={"data": []},
        )
        adapter = BingXVstAdapter(low)
        snap = adapter.account_snapshot()
        self.assertEqual(snap.equity, 0.0)  # must NOT silently become 999.0

    def test_available_of_exactly_zero_is_not_replaced_by_available_field(self):
        low = FakeLowLevelClient(
            server_time_ms=1000,
            balance={"data": {"balance": {"equity": "10", "availableMargin": 0.0, "available": 999.0}}},
            positions={"data": []},
            open_orders={"data": []},
        )
        adapter = BingXVstAdapter(low)
        snap = adapter.account_snapshot()
        self.assertEqual(snap.available, 0.0)

    def test_both_equity_fields_missing_raises_rather_than_defaults_to_zero(self):
        low = FakeLowLevelClient(
            server_time_ms=1000,
            balance={"data": {"balance": {"availableMargin": "10"}}},
            positions={"data": []},
            open_orders={"data": []},
        )
        adapter = BingXVstAdapter(low)
        with self.assertRaises(ValueError):
            adapter.account_snapshot()

    def test_non_finite_equity_rejected(self):
        low = FakeLowLevelClient(
            server_time_ms=1000,
            balance={"data": {"balance": {"equity": "nan", "availableMargin": "10"}}},
            positions={"data": []},
            open_orders={"data": []},
        )
        adapter = BingXVstAdapter(low)
        with self.assertRaises(ValueError):
            adapter.account_snapshot()


class TestPositionRowFieldValidation(unittest.TestCase):
    """Independent second-round review: `[{}]` (a row with no recognizable
    fields at all) passed through silently - only "symbol" is the field
    this package's evidence actually confirms for a position row."""

    def test_empty_dict_position_row_rejected(self):
        low = FakeLowLevelClient(
            server_time_ms=1000,
            balance={"data": {"balance": {"equity": "100", "availableMargin": "80"}}},
            positions={"data": [{}]},
            open_orders={"data": []},
        )
        adapter = BingXVstAdapter(low)
        with self.assertRaises(ValueError):
            adapter.account_snapshot()

    def test_position_row_missing_symbol_rejected(self):
        low = FakeLowLevelClient(
            server_time_ms=1000,
            balance={"data": {"balance": {"equity": "100", "availableMargin": "80"}}},
            positions={"data": [{"positionAmt": "0.5"}]},
            open_orders={"data": []},
        )
        adapter = BingXVstAdapter(low)
        with self.assertRaises(ValueError):
            adapter.account_snapshot()

    def test_well_formed_position_row_accepted(self):
        low = FakeLowLevelClient(
            server_time_ms=1000,
            balance={"data": {"balance": {"equity": "100", "availableMargin": "80"}}},
            positions={"data": [{"symbol": "BTC-USDT", "positionAmt": "0.5"}]},
            open_orders={"data": []},
        )
        adapter = BingXVstAdapter(low)
        snap = adapter.account_snapshot()
        self.assertEqual(len(snap.positions), 1)


class TestFillConsistency(unittest.TestCase):
    """Independent second-round review: an unparseable/non-finite fill
    quantity was silently coerced to 0.0 ("couldn't parse" treated as
    "confirmed zero"), and status/filled_qty were never cross-checked for
    mutual consistency (e.g. status=FILLED with filled_qty=0)."""

    def test_unparseable_executed_qty_never_becomes_zero(self):
        low = FakeLowLevelClient(query_order={"data": {"order": {"orderId": 1, "status": "PARTIALLY_FILLED", "executedQty": "not-a-number"}}})
        adapter = BingXVstAdapter(low)
        result = adapter.query_order_by_id("BTC-USDT", "1")
        self.assertEqual(result.status, "UNKNOWN")
        self.assertEqual(result.filled_qty, 0.0)

    def test_non_finite_executed_qty_never_becomes_zero(self):
        low = FakeLowLevelClient(query_order={"data": {"order": {"orderId": 1, "status": "FILLED", "executedQty": "nan"}}})
        adapter = BingXVstAdapter(low)
        result = adapter.query_order_by_id("BTC-USDT", "1")
        self.assertEqual(result.status, "UNKNOWN")

    def test_negative_executed_qty_rejected(self):
        low = FakeLowLevelClient(query_order={"data": {"order": {"orderId": 1, "status": "PARTIALLY_FILLED", "executedQty": "-1"}}})
        adapter = BingXVstAdapter(low)
        result = adapter.query_order_by_id("BTC-USDT", "1")
        self.assertEqual(result.status, "UNKNOWN")

    def test_filled_status_with_zero_quantity_is_contradictory_and_unknown(self):
        low = FakeLowLevelClient(query_order={"data": {"order": {"orderId": 1, "status": "FILLED", "executedQty": "0"}}})
        adapter = BingXVstAdapter(low)
        result = adapter.query_order_by_id("BTC-USDT", "1")
        self.assertEqual(result.status, "UNKNOWN")

    def test_new_status_with_nonzero_quantity_is_contradictory_and_unknown(self):
        low = FakeLowLevelClient(query_order={"data": {"order": {"orderId": 1, "status": "NEW", "executedQty": "0.5"}}})
        adapter = BingXVstAdapter(low)
        result = adapter.query_order_by_id("BTC-USDT", "1")
        self.assertEqual(result.status, "UNKNOWN")

    def test_consistent_partial_fill_accepted(self):
        low = FakeLowLevelClient(query_order={"data": {"order": {"orderId": 1, "status": "PARTIALLY_FILLED", "executedQty": "0.4"}}})
        adapter = BingXVstAdapter(low)
        result = adapter.query_order_by_id("BTC-USDT", "1")
        self.assertEqual(result.status, "PARTIALLY_FILLED")
        self.assertEqual(result.filled_qty, 0.4)

    def test_canceled_with_nonzero_prior_fill_accepted_as_is(self):
        """CANCELED with a nonzero executedQty is a real, non-contradictory
        shape (canceled after partially filling) - must NOT be forced to
        UNKNOWN the way FILLED+0 or NEW+nonzero are."""
        low = FakeLowLevelClient(query_order={"data": {"order": {"orderId": 1, "status": "CANCELED", "executedQty": "0.3"}}})
        adapter = BingXVstAdapter(low)
        result = adapter.query_order_by_id("BTC-USDT", "1")
        self.assertEqual(result.status, "CANCELED")
        self.assertEqual(result.filled_qty, 0.3)


if __name__ == "__main__":
    unittest.main()
