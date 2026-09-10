"""No network: stream lifecycle, event evidence and isolated alert delivery."""
from copy import deepcopy
import json
from types import SimpleNamespace
import unittest

from execution_lab.client import OrdersLocked
from execution_lab.notifications import AlertDelivery
from execution_lab.stream import DEMO_STREAM, StreamFailure, UserStream
from test_execution_lab import ExecutionFixture


class Socket:
    def __init__(self):
        self.messages, self.alive, self.closed = [], True, False

    def ping(self):
        return SimpleNamespace(wait=lambda timeout: self.alive)

    def recv(self, timeout):
        if self.messages:
            return json.dumps(self.messages.pop(0))
        raise TimeoutError()

    def close(self):
        self.closed = True


class StreamTests(ExecutionFixture):
    def setUp(self):
        super().setUp()
        self.socket = Socket()
        self.urls, self.rest = [], []
        self.exchange.credentials = SimpleNamespace(key="FAKE_API_KEY")
        def transport(method, path, params, headers):
            self.rest.append((method, path, params, headers))
            return 200, {"listenKey": "FAKE_LISTEN_KEY_1234567890"}
        self.exchange.transport = transport
        def connect(url):
            self.urls.append(url)
            return self.socket
        self.stream = UserStream(self.controller, connector=connect)

    def event(self, trade_id=1, event_time=None):
        cid = next(iter(self.exchange.regular))
        return {"e": "ORDER_TRADE_UPDATE", "E": event_time or self.exchange.now,
                "o": {"s": "BTCUSDT", "c": cid, "S": "BUY", "i": 123, "x": "TRADE",
                      "X": "PARTIALLY_FILLED", "z": "0.3", "t": trade_id, "l": "0.3", "L": "100"}}

    def test_connect_reconciles_before_entry_and_never_persists_keys(self):
        self.assertEqual(self.stream.open()["phase"], "EMPTY")
        self.controller.start(self.plan)
        self.assertTrue(self.urls[0].startswith(DEMO_STREAM))
        self.assertEqual(self.rest[0][0], "POST")
        bodies = str(self.journal.db.execute("SELECT body FROM events").fetchall())
        self.assertNotIn("FAKE_LISTEN_KEY", bodies)
        self.assertNotIn("FAKE_API_KEY", bodies)

    def test_stream_default_lock(self):
        self.exchange.orders_enabled = False
        with self.assertRaises(OrdersLocked):
            self.stream.open()
        self.assertEqual(self.rest, [])

    def test_stream_health_required_cannot_be_bypassed_by_plain_start(self):
        self.stream.open()
        self.stream.close()
        with self.assertRaises(OrdersLocked):
            self.controller.start(self.plan)
        self.assertEqual(self.roles(), [])

    def test_duplicate_trade_never_changes_rest_ledger_or_creates_orders(self):
        self.stream.open()
        self.controller.start(self.plan)
        event = self.event()
        self.stream.ingest(event)
        self.assertEqual(self.stream.ingest(event), "DUPLICATE_EVENT")
        later = deepcopy(event)
        later["E"] += 1
        self.stream.ingest(later)
        state = self.journal.read()
        self.assertEqual(len(state["stream"]["trades"]), 1)
        self.assertEqual(state.get("cumulative_fills", {}), {})
        self.assertEqual(self.roles(), ["entry"])
        self.exchange.fill(.3)
        self.assertEqual(self.stream.reconcile()["phase"], "PROTECTED")
        self.assertEqual(len(self.journal.read()["fill_observations"]), 1)

    def test_conflicting_trade_identity_halts(self):
        self.stream.open()
        self.controller.start(self.plan)
        event = self.event()
        self.stream.ingest(event)
        event["o"]["l"] = "0.2"
        with self.assertRaises(StreamFailure):
            self.stream.ingest(event)
        self.assertEqual(self.journal.read()["phase"], "HALTED")

    def test_foreign_event_is_not_adopted(self):
        self.stream.open()
        self.controller.start(self.plan)
        event = self.event()
        event["o"]["c"] = "manual"
        self.stream.ingest(event)
        self.assertEqual(self.journal.read()["reason"], "STREAM_ORDER_OWNERSHIP_UNRESOLVED")
        self.assertEqual(self.roles(), ["entry"])

    def test_ping_failure_halts_and_preserves_owned_orders(self):
        self.stream.open()
        self.controller.start(self.plan)
        self.socket.alive = False
        with self.assertRaises(StreamFailure):
            self.stream.poll()
        self.assertEqual(self.journal.read()["reason"], "STREAM_INTERRUPTED")
        self.assertEqual(self.roles(), ["entry"])

    def test_keepalive_and_expiry_fail_closed(self):
        self.stream.open()
        self.exchange.now += 30 * 60 * 1000
        self.stream.poll()
        self.assertEqual(self.rest[-1][0], "PUT")
        with self.assertRaises(StreamFailure):
            self.stream.ingest({"e": "listenKeyExpired", "listenKey": "DO_NOT_PERSIST"})
        self.assertNotIn("DO_NOT_PERSIST", json.dumps(self.journal.read()))

    def test_event_wakeup_runs_existing_partial_fill_protection(self):
        self.stream.open()
        self.controller.start(self.plan)
        self.exchange.fill(.3)
        self.socket.messages.append(self.event())
        self.stream.poll()
        self.assertFalse(self.journal.read()["stream"]["ready"])
        self.stream.reconcile()
        self.assertEqual(self.roles(), ["entry", "stop", "target"])
        self.assertTrue(self.journal.read()["stream"]["ready"])


class NotificationTests(ExecutionFixture):
    def alert(self):
        with self.journal.lock():
            self.controller._halt(self.journal.read(), "TEST_FAULT")

    def test_disabled_delivery_never_sends(self):
        calls = []
        with self.assertRaises(OrdersLocked):
            AlertDelivery(self.path, "https://example.invalid/alerts", transport=lambda *a: calls.append(a))
        self.assertEqual(calls, [])

    def test_https_and_redirect_policy(self):
        for url in ("http://example.invalid", "https://user:secret@example.invalid", "file:///tmp/test"):
            with self.assertRaises(ValueError):
                AlertDelivery(self.path, url, enabled=True)

    def test_success_sends_only_alert_and_never_repeats(self):
        self.alert()
        before = self.journal.read()
        sent = []
        def deliver(url, payload):
            sent.append(payload)
            return 204
        worker = AlertDelivery(self.path, "https://example.invalid/hook?token=SECRET", enabled=True, transport=deliver)
        self.addCleanup(worker.close)
        self.assertEqual(worker.once(), "DELIVERED")
        self.assertEqual(worker.once(), "NOTHING_DUE")
        self.assertEqual(self.journal.read(), before)
        self.assertNotIn("plan", sent[0])
        self.assertNotIn("SECRET", str(worker.db.execute("SELECT * FROM deliveries").fetchall()))

    def test_timeout_is_deferred_and_does_not_block_trading_lock(self):
        self.alert()
        now = [100]
        calls = []
        def timeout(url, payload):
            # Sender holds neither account lock nor SQLite transaction while calling HTTP.
            with self.journal.lock():
                self.journal.save(self.journal.read(), "TRADING_REMAINS_AVAILABLE")
            calls.append(payload["id"])
            raise TimeoutError("sensitive URL")
        worker = AlertDelivery(self.path, "https://example.invalid", enabled=True, transport=timeout, clock=lambda: now[0])
        self.addCleanup(worker.close)
        self.assertEqual(worker.once(), "RETRY_PENDING")
        self.assertEqual(worker.once(), "NOTHING_DUE")
        now[0] += 60
        self.assertEqual(worker.once(), "RETRY_PENDING")
        self.assertEqual(calls[0], calls[1])
        self.assertNotIn("sensitive", str(worker.db.execute("SELECT * FROM deliveries").fetchall()))

    def test_two_workers_do_not_claim_same_pending_alert(self):
        self.alert()
        second = AlertDelivery(self.path, "https://example.invalid", enabled=True, transport=lambda *a: self.fail("duplicate send"), clock=lambda: 100)
        self.addCleanup(second.close)
        def first_send(*args):
            self.assertEqual(second.once(), "NOTHING_DUE")
            return 200
        first = AlertDelivery(self.path, "https://example.invalid", enabled=True, transport=first_send, clock=lambda: 100)
        self.addCleanup(first.close)
        self.assertEqual(first.once(), "DELIVERED")


if __name__ == "__main__":
    unittest.main()
