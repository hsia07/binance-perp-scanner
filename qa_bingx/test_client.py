"""Offline tests for bingx_execution/client.py. No network calls - every
test injects a fake transport. Never mock the exchange into "always
succeeds"; several tests specifically assert the client's guard rails.
"""
import unittest

from bingx_execution.client import (
    BingXVstClient, Credentials, ExchangeError, OrdersLocked,
    assert_vst_origin, number, valid_order_id, valid_symbol,
)


def creds():
    return Credentials(key="test-key", secret="test-secret")


class FakeTransport:
    """Records every call; returns a scripted (status, body) sequence."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, method, url, params, headers):
        self.calls.append({"method": method, "url": url, "params": dict(params), "headers": dict(headers)})
        if not self.responses:
            raise AssertionError("FakeTransport exhausted - test sent more requests than scripted")
        return self.responses.pop(0)


def clock_seq(*values):
    it = iter(values)
    return lambda: next(it)


class TestOriginSafety(unittest.TestCase):
    def test_refuses_non_vst_origin_at_construction(self):
        with self.assertRaises(ValueError):
            BingXVstClient(creds(), origin="https://open-api.bingx.com")

    def test_refuses_non_vst_origin_helper_directly(self):
        with self.assertRaises(ValueError):
            assert_vst_origin("https://open-api.bingx.com")
        assert_vst_origin("https://open-api-vst.bingx.com")  # must not raise

    def test_case_insensitive_vst_check_still_matches_real_domain(self):
        assert_vst_origin("https://OPEN-API-VST.bingx.com")  # must not raise

    # --- PR #5 blocker 1 regression tests: substring "vst" anywhere in
    # the origin is not the same as the origin BEING the VST domain. ---

    def test_refuses_origin_containing_vst_only_in_query_string(self):
        """Reproduces the exact PR #5 blocker 1 report: a host that is
        NOT BingX's domain at all, but happens to contain the substring
        "vst" in its query string, must still be refused."""
        with self.assertRaises(ValueError):
            assert_vst_origin("https://example.invalid/?vst")

    def test_refuses_origin_containing_vst_only_in_path(self):
        with self.assertRaises(ValueError):
            assert_vst_origin("https://example.invalid/vst")

    def test_refuses_vst_domain_with_extra_path(self):
        with self.assertRaises(ValueError):
            assert_vst_origin("https://open-api-vst.bingx.com/evil")

    def test_refuses_vst_domain_with_extra_query(self):
        with self.assertRaises(ValueError):
            assert_vst_origin("https://open-api-vst.bingx.com?x=1")

    def test_refuses_userinfo_smuggled_host(self):
        """A "real-looking" netloc that embeds credentials before an
        attacker-controlled host - urlsplit treats everything before '@'
        as userinfo, so a naive substring/host check could be fooled by
        this shape even though it never reaches BingX at all."""
        with self.assertRaises(ValueError):
            assert_vst_origin("https://open-api-vst.bingx.com@evil.invalid")

    def test_origin_revalidated_at_request_boundary_not_just_construction(self):
        """PR #5 blocker 1 explicitly requires revalidation "before every
        request send", not just at __init__ time. Simulates self.origin
        being mutated after construction and proves request() itself
        refuses to use it, before any transport call is made."""
        transport = FakeTransport([])
        c = BingXVstClient(creds(), enable_orders=False, transport=transport, clock=clock_seq(1000))
        c.origin = "https://example.invalid/?vst"  # simulate post-construction tampering
        with self.assertRaises(ValueError):
            c.request("GET", "/openApi/swap/v2/server/time", signed=False)
        self.assertEqual(transport.calls, [])  # must never have reached the transport


class TestOrdersLock(unittest.TestCase):
    def test_rejects_non_boolean_enable_orders(self):
        with self.assertRaises(ValueError):
            BingXVstClient(creds(), enable_orders=1)

    def test_write_denied_when_orders_disabled(self):
        transport = FakeTransport([])
        c = BingXVstClient(creds(), enable_orders=False, transport=transport, clock=clock_seq(1000))
        with self.assertRaises(OrdersLocked):
            c.create_order("BTC-USDT", {"side": "BUY", "positionSide": "LONG", "type": "MARKET", "quantity": "1"})
        self.assertEqual(transport.calls, [])  # must not have made any HTTP call at all

    def test_reads_allowed_when_orders_disabled(self):
        transport = FakeTransport([(200, {"code": 0, "data": {"serverTime": 1000}})])
        c = BingXVstClient(creds(), enable_orders=False, transport=transport, clock=clock_seq(1000, 1000, 1000))
        c.server_time_ms()  # must not raise

    def test_endpoint_outside_allowlist_denied(self):
        transport = FakeTransport([])
        c = BingXVstClient(creds(), enable_orders=True, transport=transport, clock=clock_seq(1000))
        with self.assertRaises(OrdersLocked):
            c.request("POST", "/openApi/swap/v2/trade/leverage", {})


class TestSigning(unittest.TestCase):
    def test_query_string_sorted_alphabetically_not_insertion_order(self):
        """The single most important, empirically-documented BingX
        quirk in the source evidence - a wrong order silently breaks
        the signature server-side."""
        transport = FakeTransport([
            (200, {"code": 0, "data": {"serverTime": 5000}}),
            (200, {"code": 0, "data": {"balance": {"equity": "100", "availableMargin": "80"}}}),
        ])
        c = BingXVstClient(creds(), enable_orders=False, transport=transport, clock=clock_seq(5000, 5000, 5000))
        c.balance()
        signed_call = transport.calls[-1]
        keys_in_call = list(signed_call["params"].keys())
        # signature is appended last by construction; everything before it must be sorted
        keys_before_signature = keys_in_call[:-1]
        self.assertEqual(keys_before_signature, sorted(keys_before_signature))

    def test_header_is_x_bx_apikey_not_binance_header(self):
        transport = FakeTransport([
            (200, {"code": 0, "data": {"serverTime": 5000}}),
            (200, {"code": 0, "data": {"balance": {}}}),
        ])
        c = BingXVstClient(creds(), enable_orders=False, transport=transport, clock=clock_seq(5000, 5000, 5000))
        c.balance()
        self.assertIn("X-BX-APIKEY", transport.calls[-1]["headers"])
        self.assertNotIn("X-MBX-APIKEY", transport.calls[-1]["headers"])

    def test_no_recvwindow_param_sent(self):
        transport = FakeTransport([
            (200, {"code": 0, "data": {"serverTime": 5000}}),
            (200, {"code": 0, "data": {"balance": {}}}),
        ])
        c = BingXVstClient(creds(), enable_orders=False, transport=transport, clock=clock_seq(5000, 5000, 5000))
        c.balance()
        self.assertNotIn("recvWindow", transport.calls[-1]["params"])

    def test_caller_cannot_inject_signature_or_timestamp(self):
        transport = FakeTransport([(200, {"code": 0, "data": {"serverTime": 5000}})])
        c = BingXVstClient(creds(), enable_orders=False, transport=transport, clock=clock_seq(5000))
        c._clock_offset_ms = 0
        with self.assertRaises(ValueError):
            c.request("GET", "/openApi/swap/v2/user/balance", {"timestamp": 1})


class TestClockSync(unittest.TestCase):
    def test_syncs_before_first_signed_call(self):
        transport = FakeTransport([
            (200, {"code": 0, "data": {"serverTime": 1_000_500}}),
            (200, {"code": 0, "data": {"balance": {}}}),
        ])
        c = BingXVstClient(creds(), enable_orders=False, transport=transport, clock=clock_seq(1_000_000, 1_000_000, 1_000_000))
        c.balance()
        self.assertEqual(transport.calls[0]["url"], "https://open-api-vst.bingx.com/openApi/swap/v2/server/time")

    def test_non_integer_servertime_raises(self):
        transport = FakeTransport([(200, {"code": 0, "data": {"serverTime": "not-a-number"}})])
        c = BingXVstClient(creds(), enable_orders=False, transport=transport, clock=clock_seq(1000, 1000))
        with self.assertRaises(ValueError):
            c.balance()


class TestErrorTranslation(unittest.TestCase):
    def test_business_error_code_nonzero_raises(self):
        transport = FakeTransport([
            (200, {"code": 0, "data": {"serverTime": 1000}}),
            (200, {"code": 80001, "msg": "some business failure"}),
        ])
        c = BingXVstClient(creds(), enable_orders=False, transport=transport, clock=clock_seq(1000, 1000, 1000))
        with self.assertRaises(ExchangeError) as ctx:
            c.balance()
        self.assertEqual(ctx.exception.code, 80001)
        self.assertFalse(ctx.exception.unknown)

    def test_query_order_109400_maps_to_none_not_raise(self):
        transport = FakeTransport([
            (200, {"code": 0, "data": {"serverTime": 1000}}),
            (200, {"code": 109400, "msg": "order does not exist"}),
        ])
        c = BingXVstClient(creds(), enable_orders=False, transport=transport, clock=clock_seq(1000, 1000, 1000))
        result = c.query_order("BTCUSDT", "2068753430981730304")
        self.assertIsNone(result)

    def test_http_5xx_marked_unknown(self):
        def raising_transport(method, url, params, headers):
            raise ExchangeError(502, unknown=True)
        c = BingXVstClient(creds(), enable_orders=False, transport=raising_transport, clock=clock_seq(1000))
        c._clock_offset_ms = 0
        with self.assertRaises(ExchangeError) as ctx:
            c.balance()
        self.assertTrue(ctx.exception.unknown)

    def test_transport_exception_becomes_unknown(self):
        def raising_transport(method, url, params, headers):
            raise OSError("network unreachable")
        c = BingXVstClient(creds(), enable_orders=False, transport=raising_transport, clock=clock_seq(1000))
        c._clock_offset_ms = 0
        with self.assertRaises(ExchangeError) as ctx:
            c.balance()
        self.assertTrue(ctx.exception.unknown)


class TestOrderIdentity(unittest.TestCase):
    def test_query_uses_orderid_not_client_id_field(self):
        """Corrected-finding regression test: BingX addresses orders by
        its own numeric orderId, not a caller client ID."""
        transport = FakeTransport([
            (200, {"code": 0, "data": {"serverTime": 1000}}),
            (200, {"code": 0, "data": {"order": {"orderId": 123, "status": "FILLED"}}}),
        ])
        c = BingXVstClient(creds(), enable_orders=False, transport=transport, clock=clock_seq(1000, 1000, 1000))
        c.query_order("BTCUSDT", "2068753430981730304")
        self.assertIn("orderId", transport.calls[-1]["params"])
        self.assertNotIn("clientOrderID", transport.calls[-1]["params"])
        self.assertNotIn("clientOrderId", transport.calls[-1]["params"])

    def test_create_order_never_sends_a_client_id_field(self):
        transport = FakeTransport([
            (200, {"code": 0, "data": {"serverTime": 1000}}),
            (200, {"code": 0, "data": {"order": {"orderId": 456, "status": "NEW"}}}),
        ])
        c = BingXVstClient(creds(), enable_orders=True, transport=transport, clock=clock_seq(1000, 1000, 1000))
        c.create_order("BTCUSDT", {"side": "BUY", "positionSide": "LONG", "type": "MARKET", "quantity": "1"})
        sent = transport.calls[-1]["params"]
        self.assertNotIn("clientOrderID", sent)
        self.assertNotIn("newClientOrderId", sent)

    def test_invalid_order_id_format_rejected_locally(self):
        c = BingXVstClient(creds(), enable_orders=False, transport=FakeTransport([]), clock=clock_seq(1000))
        c._clock_offset_ms = 0
        with self.assertRaises(ValueError):
            c.query_order("BTCUSDT", "not-a-number")

    def test_invalid_symbol_rejected_locally(self):
        with self.assertRaises(ValueError):
            valid_symbol("btc usdt; drop table")
        valid_symbol("BTC-USDT")  # must not raise
        valid_order_id("2068753430981730304")  # must not raise


class TestNumberHelper(unittest.TestCase):
    def test_rejects_negative(self):
        with self.assertRaises(ValueError):
            number(-1)

    def test_rejects_nan(self):
        with self.assertRaises(ValueError):
            number(float("nan"))

    def test_formats_as_plain_decimal_string(self):
        self.assertEqual(number("0.00010000"), "0.00010000")


if __name__ == "__main__":
    unittest.main()
