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
        self.assertTrue(c.atomic_sl_tp_attach)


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


if __name__ == "__main__":
    unittest.main()
