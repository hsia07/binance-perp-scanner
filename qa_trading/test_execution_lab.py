"""Fault-injected protocol tests; no network, keys, or exchange orders."""
from copy import deepcopy
import hashlib
import hmac
from pathlib import Path
import tempfile
import unittest
from urllib.parse import urlencode

from execution_lab.client import Credentials, DemoClient, ExchangeError, OrdersLocked
from execution_lab.controller import Controller, Plan
from execution_lab.journal import Journal


class FakeExchange:
    environment = "BINANCE_DEMO"
    account_fingerprint = "a" * 64
    orders_enabled = True

    def __init__(self):
        self.now = 1000000
        self.regular, self.algos, self.calls = {}, {}, []
        self.amount, self.price = 0, 100
        self.timeout_role, self.reject_stop, self.hide_role = None, False, None
        self.foreign = False
        self.cancel_fill = None

    def clock(self):
        return self.now

    def snapshot(self):
        orders = [deepcopy(o) for o in self.regular.values() if o["status"] in {"NEW", "PARTIALLY_FILLED"}]
        if self.foreign:
            orders.append({"clientOrderId": "manual"})
        return {"observed_ms": self.now, "equity": 1000, "available": 1000, "can_trade": True,
                "hedge": False, "multi_asset": False, "positions": ([{"symbol": "BTCUSDT", "positionSide": "BOTH",
                "positionAmt": str(self.amount)}] if self.amount else []), "orders": orders,
                "algos": [deepcopy(o) for o in self.algos.values() if o["algoStatus"] == "NEW"]}

    def filters(self, symbol):
        return {"LOT_SIZE": {"stepSize": "0.001", "minQty": "0.001", "maxQty": "1000"},
                "MARKET_LOT_SIZE": {"stepSize": "0.001", "minQty": "0.001", "maxQty": "1000"},
                "PRICE_FILTER": {"tickSize": "0.01", "minPrice": "0.01", "maxPrice": "1000000"},
                "MIN_NOTIONAL": {"notional": "5"}}

    def mark(self, symbol):
        return self.price

    def create(self, symbol, cid, payload, algo=False):
        role = cid.split("_")[-1]
        self.calls.append(("create", role, deepcopy(payload)))
        if role == "stop" and self.reject_stop:
            raise ExchangeError(-2021)
        row = dict(payload, symbol=symbol)
        if algo:
            row.update(clientAlgoId=cid, orderType=payload["type"], algoStatus="NEW")
            self.algos[cid] = row
        else:
            row.update(clientOrderId=cid, origQty=payload["quantity"], executedQty="0", status="NEW")
            self.regular[cid] = row
            if role == "exit":
                row.update(executedQty=str(abs(self.amount)), status="FILLED")
                self.amount = 0
        if self.timeout_role == role:
            raise ExchangeError("TIMEOUT", unknown=True)
        return deepcopy(row)

    def query(self, symbol, cid, algo=False):
        if cid.endswith("_" + str(self.hide_role)):
            return None
        return deepcopy((self.algos if algo else self.regular).get(cid))

    def cancel(self, symbol, cid, algo=False):
        self.calls.append(("cancel", cid.split("_")[-1], {}))
        if not algo and self.cancel_fill is not None:
            self.fill(self.cancel_fill)
            self.cancel_fill = None
        (self.algos if algo else self.regular)[cid]["algoStatus" if algo else "status"] = "CANCELED"

    def fill(self, qty):
        entry = next(o for k, o in self.regular.items() if k.endswith("_entry"))
        entry.update(executedQty=str(qty), status="FILLED" if qty == float(entry["origQty"]) else "PARTIALLY_FILLED")
        self.amount = qty if entry["side"] == "BUY" else -qty


class ControllerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "journal.db"
        self.exchange = FakeExchange()
        self.journal = Journal(self.path, self.exchange.account_fingerprint)
        self.controller = Controller(self.exchange, self.journal)
        self.plan = Plan("BTCUSDT", "BUY", "1", "100", "98", "104", self.exchange.now + 60000)

    def tearDown(self):
        self.journal.close()
        self.tmp.cleanup()

    def roles(self):
        return [c[1] for c in self.exchange.calls if c[0] == "create"]

    def test_full_cycle_stop_verified_target_exit_cleanup(self):
        self.controller.start(self.plan)
        self.exchange.fill(1)
        self.assertEqual(self.controller.tick()["phase"], "PROTECTED")
        self.exchange.price = 105
        self.controller.tick()
        self.assertEqual(self.exchange.amount, 0)
        self.assertEqual(self.controller.tick()["phase"], "DONE")
        self.assertEqual(self.roles(), ["entry", "stop", "exit"])
        with self.assertRaises(ValueError):
            self.controller.start(self.plan)

    def test_accepted_then_timeout_no_duplicate_on_restart(self):
        self.exchange.timeout_role = "entry"
        self.exchange.hide_role = "entry"
        self.controller.start(self.plan)
        self.assertEqual(self.controller.tick()["reason"], "ENTRY_UNRESOLVED")
        self.journal.close()
        self.journal = Journal(self.path, self.exchange.account_fingerprint)
        self.controller = Controller(self.exchange, self.journal)
        self.controller.tick()
        self.assertEqual(self.roles(), ["entry"])
        self.exchange.hide_role = None
        self.assertEqual(self.controller.tick()["phase"], "DONE")

    def test_partial_fill_stop_before_cancel(self):
        self.controller.start(self.plan)
        self.exchange.fill(.3)
        self.assertEqual(self.controller.tick()["phase"], "PROTECTED")
        self.assertEqual([(c[0], c[1]) for c in self.exchange.calls], [("create", "entry"), ("create", "stop"), ("cancel", "entry")])
        stop = next(iter(self.exchange.algos.values()))
        self.assertEqual(stop["closePosition"], "true")
        self.assertNotIn("quantity", stop)

    def test_stop_rejection_cancels_remainder_and_flattens(self):
        self.controller.start(self.plan)
        self.exchange.fill(.3)
        self.exchange.reject_stop = True
        self.controller.tick()
        self.assertEqual(self.exchange.amount, 0)
        self.assertEqual(self.roles(), ["entry", "stop", "exit"])
        self.assertEqual(self.controller.tick()["phase"], "DONE")

    def test_unknown_stop_never_resubmits_flattens_then_reconciles(self):
        self.controller.start(self.plan)
        self.exchange.fill(1)
        self.exchange.timeout_role = "stop"
        self.exchange.hide_role = "stop"
        self.controller.tick()
        self.assertEqual(self.exchange.amount, 0)
        self.assertEqual(self.controller.tick()["reason"], "STOP_CLEANUP_UNRESOLVED")
        self.exchange.hide_role = None
        self.assertEqual(self.controller.tick()["phase"], "DONE")
        self.assertEqual(self.roles().count("stop"), 1)

    def test_unknown_exit_does_not_send_again(self):
        self.controller.start(self.plan)
        self.exchange.fill(1)
        self.controller.tick()
        self.exchange.price = 105
        self.exchange.timeout_role = "exit"
        self.exchange.hide_role = "exit"
        self.controller.tick()
        self.assertEqual(self.controller.tick()["reason"], "EXIT_UNRESOLVED")
        self.exchange.hide_role = None
        self.assertEqual(self.controller.tick()["phase"], "DONE")
        self.assertEqual(self.roles().count("exit"), 1)

    def test_cancel_fill_race_uses_post_cancel_quantity(self):
        self.controller.start(self.plan)
        self.exchange.fill(.3)
        self.exchange.cancel_fill = .5
        self.exchange.reject_stop = True
        self.controller.tick()
        exit_call = next(c for c in self.exchange.calls if c[:2] == ("create", "exit"))
        self.assertEqual(exit_call[2]["quantity"], "0.5")

    def test_expiry_cancel_races_first_fill_not_done(self):
        self.controller.start(self.plan)
        self.exchange.now += 60001
        self.exchange.cancel_fill = .2
        self.assertEqual(self.controller.tick()["phase"], "HALTED")
        self.controller.tick()
        self.assertEqual(self.exchange.amount, 0)

    def test_foreign_order_never_mutated(self):
        self.exchange.foreign = True
        with self.assertRaises(ValueError):
            self.controller.start(self.plan)
        self.assertEqual(self.roles(), [])
        self.exchange.foreign = False
        self.controller.start(self.plan)
        self.exchange.foreign = True
        self.assertEqual(self.controller.tick()["reason"], "FOREIGN_ORDERS")
        self.assertEqual(self.roles(), ["entry"])

    def test_foreign_position_or_wrong_amount_never_flattened(self):
        self.controller.start(self.plan)
        self.exchange.fill(1)
        self.exchange.amount = 2
        self.assertEqual(self.controller.tick()["reason"], "POSITION_OWNERSHIP_MISMATCH")
        self.assertEqual(self.roles(), ["entry"])

    def test_account_lock_covers_different_journal_paths(self):
        with self.journal.lock():
            with self.assertRaises(RuntimeError):
                Journal(Path(self.tmp.name) / "second.db", self.exchange.account_fingerprint)

    def test_account_binding_and_research_path(self):
        with self.assertRaises(ValueError):
            Journal(self.path, "b" * 64)
        with self.assertRaises(ValueError):
            Journal(Path(self.tmp.name) / "artifacts" / "bad.db", "b" * 64)

    def test_journal_failure_before_network_has_no_order(self):
        original = self.journal.save
        def fail(state, event):
            if event == "INTENT_entry":
                raise OSError("disk full")
            original(state, event)
        self.journal.save = fail
        with self.assertRaises(OSError):
            self.controller.start(self.plan)
        self.assertEqual(self.roles(), [])
        self.journal.save = original
        self.assertEqual(self.controller.tick()["reason"], "ENTRY_INTENT_MISSING")
        self.assertEqual(self.roles(), [])

    def test_crash_after_intent_before_send_stays_unknown(self):
        original = self.exchange.create
        def crash(*args, **kwargs):
            raise KeyboardInterrupt()
        self.exchange.create = crash
        with self.assertRaises(KeyboardInterrupt):
            self.controller.start(self.plan)
        self.exchange.create = original
        self.assertEqual(self.controller.tick()["reason"], "ENTRY_UNRESOLVED")
        self.assertEqual(self.roles(), [])

    def test_invalid_plan_risk_precision_and_locked(self):
        for changes in ({"quantity": "3"}, {"entry": "100.001"}, {"stop": "101"}, {"quantity": "NaN"}):
            values = dict(self.plan.__dict__, **changes)
            with self.assertRaises(ValueError):
                self.controller.start(Plan(**values))
        self.exchange.orders_enabled = False
        with self.assertRaises(OrdersLocked):
            self.controller.start(self.plan)
        self.assertEqual(self.roles(), [])

    def test_wrong_protection_response_is_not_accepted(self):
        self.controller.start(self.plan)
        self.exchange.fill(1)
        self.controller.tick()
        next(iter(self.exchange.algos.values()))["closePosition"] = False
        self.assertEqual(self.controller.tick()["phase"], "HALTED")

    def test_short_close_side_and_stop_trigger(self):
        self.controller.start(Plan("BTCUSDT", "SELL", "1", "100", "102", "96", self.plan.expires_ms))
        self.exchange.fill(1)
        self.controller.tick()
        self.assertEqual(next(iter(self.exchange.algos.values()))["side"], "BUY")
        self.exchange.price = 103
        self.controller.tick()
        self.assertEqual(self.exchange.amount, 0)


class ClientTests(unittest.TestCase):
    def test_account_v3_and_config_are_separate_sources(self):
        calls = []
        def transport(method, path, params, headers):
            calls.append(path)
            responses = {
                "/fapi/v1/time": {"serverTime": 1000000},
                "/fapi/v3/account": {"totalMarginBalance": "1000", "availableBalance": "900", "positions": []},
                "/fapi/v1/accountConfig": {"canTrade": True, "dualSidePosition": False, "multiAssetsMargin": False},
                "/fapi/v1/openOrders": [], "/fapi/v1/openAlgoOrders": [],
            }
            return 200, responses[path]
        client = DemoClient(Credentials("fake", "fake"), transport=transport, clock=lambda: 1000000)
        snapshot = client.snapshot()
        self.assertEqual(snapshot["equity"], 1000)
        self.assertIs(snapshot["can_trade"], True)
        self.assertIs(snapshot["hedge"], False)
        self.assertIn("/fapi/v1/accountConfig", calls)

    def test_cli_is_locked_without_keys_or_network(self):
        from contextlib import redirect_stdout
        from io import StringIO
        from execution_lab.__main__ import main
        with tempfile.TemporaryDirectory() as root, redirect_stdout(StringIO()):
            path = Path(root) / "never-created.db"
            self.assertEqual(main(["--db", str(path), "run"]), 2)
            self.assertFalse(path.exists())

    def test_signing_and_secret_repr(self):
        seen = []
        def transport(*args):
            seen.append(args)
            return 200, {}
        credentials = Credentials("fake-key", "fake-secret")
        client = DemoClient(credentials, transport=transport, clock=lambda: 12345)
        client.query("BTCUSDT", "ct_test")
        method, path, params, headers = seen[0]
        sig = params.pop("signature")
        self.assertEqual(sig, hmac.new(b"fake-secret", urlencode(params).encode(), hashlib.sha256).hexdigest())
        self.assertEqual(headers["X-MBX-APIKEY"], "fake-key")
        self.assertNotIn("fake", repr(credentials))

    def test_write_lock_and_unsigned_private_rejected_before_transport(self):
        def forbidden(*args):
            self.fail("transport should not run")
        client = DemoClient(Credentials("fake", "fake"), transport=forbidden)
        with self.assertRaises(OrdersLocked):
            client.create("BTCUSDT", "ct_test", {"type": "MARKET"})
        with self.assertRaises(OrdersLocked):
            client.request("GET", "/fapi/v3/account", signed=False)
        with self.assertRaises(OrdersLocked):
            client.request("GET", "https://fapi.binance.com/fapi/v3/account")

    def test_errors_are_sanitized_and_unknown_not_retried(self):
        calls = []
        def broken(*args):
            calls.append(1)
            raise TimeoutError("secret=sensitive")
        client = DemoClient(Credentials("fake", "fake"), enable_testnet_orders=True, transport=broken)
        with self.assertRaises(ExchangeError) as caught:
            client.create("BTCUSDT", "ct_test", {"type": "MARKET"})
        self.assertTrue(caught.exception.unknown)
        self.assertNotIn("sensitive", str(caught.exception))
        self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main()
