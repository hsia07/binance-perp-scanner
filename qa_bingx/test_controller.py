"""Offline lifecycle and fault-injection tests for
bingx_execution/controller.py - the single-plan BingX execution state
machine wired to Coordinator/Ledger.

FakeExchange is a minimal, fully-controllable in-memory BingX-like
account (order creation/query/cancel/open_orders/account_snapshot) - no
network calls, no timing, everything advanced explicitly by the test.
"""
import os
import tempfile
import unittest

from exchange_core.interface import AccountSnapshot, OrderResult

from bingx_execution import coordinator as coordinator_mod, state
from bingx_execution.controller import Controller, Phase
from bingx_execution.strategy_bridge import BingxPlan


class FakeExchange:
    """Duck-types the subset of BingXVstAdapter that Controller/Coordinator
    actually call. Order state is plain in-memory dicts, advanced only by
    the test-control methods at the bottom (fill/set_status/etc)."""

    environment = "BINGX_VST"
    account_fingerprint = "acct-1"

    def __init__(self):
        self._orders = {}
        self._next_id = 1
        self.create_order_raises = None
        self._positions = ()

    def _new_id(self):
        oid = str(self._next_id)
        self._next_id += 1
        return oid

    def create_order(self, request):
        if self.create_order_raises is not None:
            exc, self.create_order_raises = self.create_order_raises, None  # one-shot
            raise exc
        order_id = self._new_id()
        self._orders[order_id] = {
            "order_id": order_id, "symbol": request.symbol, "side": request.side,
            "positionSide": request.position_side, "type": request.order_type,
            "quantity": request.quantity, "filled_qty": 0.0, "status": "NEW",
            "stop_price": request.stop_price, "price": request.price,
            "origQty": str(request.quantity),
        }
        row = self._orders[order_id]
        return OrderResult(order_id=order_id, client_id=request.client_id, status="NEW", filled_qty=0.0, avg_price=None, native=dict(row))

    def query_order_by_id(self, symbol, order_id):
        row = self._orders.get(order_id)
        if row is None:
            return None
        return OrderResult(order_id=order_id, client_id="", status=row["status"], filled_qty=row["filled_qty"], avg_price=None, native=dict(row))

    def cancel_order_by_id(self, symbol, order_id):
        row = self._orders.get(order_id)
        if row is None:
            return OrderResult(order_id=order_id, client_id="", status="UNKNOWN", filled_qty=0.0, avg_price=None, native={})
        if row["status"] in ("FILLED", "CANCELED", "REJECTED"):
            return OrderResult(order_id=order_id, client_id="", status=row["status"], filled_qty=row["filled_qty"], avg_price=None, native=dict(row))
        row["status"] = "CANCELED"
        return OrderResult(order_id=order_id, client_id="", status="CANCELED", filled_qty=row["filled_qty"], avg_price=None, native=dict(row))

    def open_orders(self, symbol):
        return tuple(
            OrderResult(order_id=oid, client_id="", status=row["status"], filled_qty=row["filled_qty"], avg_price=None, native=dict(row))
            for oid, row in self._orders.items()
            if row["symbol"] == symbol and row["status"] in ("NEW", "PARTIALLY_FILLED")
        )

    def account_snapshot(self):
        return AccountSnapshot(observed_ms=1000, equity=1000.0, available=1000.0, can_trade=None,
                                hedge_mode=None, positions=self._positions, open_orders=())

    # --- test-control helpers (not part of any real adapter) ---
    def fill(self, order_id, qty=None):
        row = self._orders[order_id]
        qty = row["quantity"] if qty is None else qty
        row["filled_qty"] = qty
        row["status"] = "FILLED" if qty >= row["quantity"] else "PARTIALLY_FILLED"

    def set_status(self, order_id, status):
        self._orders[order_id]["status"] = status

    def set_foreign_position(self, symbol):
        self._positions = ({"symbol": symbol, "positionAmt": "0.5"},)


class TempLedger:
    def __enter__(self):
        fd, self.path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        os.remove(self.path)
        self.ledger = state.Ledger(self.path, code_fingerprint="fp-1", account_fingerprint="acct-1", environment="BINGX_VST")
        return self.ledger

    def __exit__(self, *exc):
        self.ledger.close()
        for suffix in ("", "-wal", "-shm"):
            p = self.path + suffix
            if os.path.exists(p):
                os.remove(p)


def _plan(**overrides):
    fields = dict(
        symbol="BTC-USDT", side="BUY", position_side="LONG", quantity=0.01,
        entry=100.0, stop=99.0, target=102.0, expires_ms=100_000,
        setup_id="setup-1", source_binance_symbol="BTCUSDT",
    )
    fields.update(overrides)
    return BingxPlan(**fields)


class TestHappyPathStopHit(unittest.TestCase):
    def test_full_lifecycle_entry_fill_protect_stop_hit_flat(self):
        exchange = FakeExchange()
        with TempLedger() as ledger:
            controller = Controller(exchange, ledger)
            controller.start(_plan())
            self.assertEqual(ledger.get("entry-setup-1")["lifecycle"], state.LIFECYCLE_ACKED)

            result = controller.tick(now_ms=1000)
            self.assertEqual(result["phase"], Phase.ENTERING)  # still waiting, no fill yet

            exchange.fill("1")  # entry fills fully
            result = controller.tick(now_ms=1000)
            self.assertEqual(result["phase"], Phase.PROTECTING)
            self.assertIsNotNone(result["data"]["stop_local_id"])
            self.assertIsNotNone(result["data"]["target_local_id"])

            exchange.fill("2")  # stop order (order_id "2") triggers
            result = controller.tick(now_ms=1000)
            self.assertEqual(result["phase"], Phase.DONE)
            self.assertEqual(result["data"]["reason"], "STOP_HIT")
            # the target order (order_id "3") must have been canceled as cleanup
            self.assertEqual(exchange._orders["3"]["status"], "CANCELED")


class TestHappyPathTargetHit(unittest.TestCase):
    def test_full_lifecycle_target_hit_cancels_stop(self):
        exchange = FakeExchange()
        with TempLedger() as ledger:
            controller = Controller(exchange, ledger)
            controller.start(_plan())
            exchange.fill("1")
            controller.tick(now_ms=1000)  # -> PROTECTING, places stop(2)/target(3)
            exchange.fill("3")  # target hits
            result = controller.tick(now_ms=1000)
            self.assertEqual(result["phase"], Phase.DONE)
            self.assertEqual(result["data"]["reason"], "TARGET_HIT")
            self.assertEqual(exchange._orders["2"]["status"], "CANCELED")


class TestPartialFillThenExpiry(unittest.TestCase):
    def test_partial_fill_then_expiry_still_protects_filled_quantity(self):
        exchange = FakeExchange()
        with TempLedger() as ledger:
            controller = Controller(exchange, ledger)
            controller.start(_plan(expires_ms=5000))
            exchange.fill("1", qty=0.004)  # partial: 0.004 of 0.01
            result = controller.tick(now_ms=1000)
            self.assertEqual(result["phase"], Phase.ENTERING)
            self.assertAlmostEqual(result["data"]["cumulative_filled_qty"], 0.004)

            result = controller.tick(now_ms=6000)  # past expiry -> cancels remainder
            self.assertEqual(result["phase"], Phase.PROTECTING)
            self.assertEqual(exchange._orders["1"]["status"], "CANCELED")
            # protection must be sized to the PARTIAL fill, not the original full quantity
            stop_order_id = ledger.get(result["data"]["stop_local_id"])["order_id"]
            self.assertAlmostEqual(exchange._orders[stop_order_id]["quantity"], 0.004)

    def test_zero_fill_by_expiry_ends_done_no_protection(self):
        exchange = FakeExchange()
        with TempLedger() as ledger:
            controller = Controller(exchange, ledger)
            controller.start(_plan(expires_ms=5000))
            result = controller.tick(now_ms=6000)
            self.assertEqual(result["phase"], Phase.DONE)
            self.assertEqual(result["data"]["reason"], "ENTRY_EXPIRED_NO_FILL")


class TestEntryRejected(unittest.TestCase):
    def test_entry_found_rejected_on_query_ends_done_with_no_fill(self):
        """The order was successfully SUBMITTED (ledger lifecycle ACKED)
        but a later query finds it REJECTED with zero fill - a real
        exchange-side rejection observed after the fact, distinct from an
        immediate submission-time rejection (see the other test below)."""
        exchange = FakeExchange()
        with TempLedger() as ledger:
            controller = Controller(exchange, ledger)
            controller.start(_plan())
            exchange.set_status("1", "REJECTED")
            result = controller.tick(now_ms=1000)
            self.assertEqual(result["phase"], Phase.DONE)
            self.assertEqual(result["data"]["reason"], "ENTRY_CLOSED_NO_FILL")

    def test_immediate_submission_rejection_ends_done(self):
        """create_order() itself returns a REJECTED status (never even
        reaching NEW) - Coordinator marks the ledger row REJECTED at
        submission time, and the controller must recognize that directly
        without needing a follow-up query."""
        exchange = FakeExchange()
        with TempLedger() as ledger:
            controller = Controller(exchange, ledger)

            original_create_order = exchange.create_order

            def rejecting_create_order(request):
                result = original_create_order(request)
                exchange._orders[result.order_id]["status"] = "REJECTED"
                return OrderResult(order_id=result.order_id, client_id=result.client_id, status="REJECTED",
                                    filled_qty=0.0, avg_price=None, native=result.native)
            exchange.create_order = rejecting_create_order

            controller.start(_plan())
            self.assertEqual(ledger.get("entry-setup-1")["lifecycle"], state.LIFECYCLE_REJECTED)
            result = controller.tick(now_ms=1000)
            self.assertEqual(result["phase"], Phase.DONE)
            self.assertEqual(result["data"]["reason"], "ENTRY_REJECTED")


class TestTimeoutFaultInjection(unittest.TestCase):
    """The most important fault-injection scenario: create_order times
    out with no order_id captured. The controller must NOT proceed on
    its own - only an explicit, evidence-based reconciliation may."""

    def test_entry_timeout_blocks_progress_until_explicit_reconciliation(self):
        exchange = FakeExchange()
        with TempLedger() as ledger:
            controller = Controller(exchange, ledger)
            exchange.create_order_raises = TimeoutError("simulated timeout")
            controller.start(_plan())
            self.assertEqual(ledger.get("entry-setup-1")["lifecycle"], state.LIFECYCLE_UNKNOWN)

            result = controller.tick(now_ms=1000)
            self.assertEqual(result["phase"], Phase.ENTERING)  # unchanged - never guesses

            # a second start() attempt (e.g. a naive retry) must be refused
            # by the symbol lock, exactly like Coordinator.submit() alone would
            with self.assertRaises(ValueError):
                controller.start(_plan())

            # manual, evidence-based reconciliation: the exchange genuinely
            # never created this order (create_order raised before any
            # order row existed), confirmed by zero matches in open_orders()
            coord = coordinator_mod.Coordinator(exchange, ledger)
            with self.assertRaises(coordinator_mod.AmbiguousReconciliation):
                coord.reconcile_unknown("entry-setup-1")
            ledger.mark_reconciled("entry-setup-1", evidence=state.NO_ORDER_EVIDENCE, note="confirmed no order was ever created")

            result = controller.tick(now_ms=1000)
            self.assertEqual(result["phase"], Phase.DONE)
            self.assertEqual(result["data"]["reason"], "ENTRY_CONFIRMED_NEVER_CREATED")

    def test_stop_submission_timeout_blocks_exit_decision(self):
        exchange = FakeExchange()
        with TempLedger() as ledger:
            controller = Controller(exchange, ledger)
            controller.start(_plan())
            exchange.fill("1")
            exchange.create_order_raises = TimeoutError("simulated timeout placing stop")
            result = controller.tick(now_ms=1000)
            self.assertEqual(result["phase"], Phase.PROTECTING)
            stop_local_id = result["data"]["stop_local_id"]
            self.assertEqual(ledger.get(stop_local_id)["lifecycle"], state.LIFECYCLE_UNKNOWN)

            # further ticks must not silently place a duplicate stop or
            # proceed to EXITING while the stop's own outcome is unknown
            result = controller.tick(now_ms=1000)
            self.assertEqual(result["phase"], Phase.PROTECTING)


class TestDuplicateEventFaultInjection(unittest.TestCase):
    def test_ticking_repeatedly_never_places_duplicate_protective_orders(self):
        exchange = FakeExchange()
        with TempLedger() as ledger:
            controller = Controller(exchange, ledger)
            controller.start(_plan())
            exchange.fill("1")
            controller.tick(now_ms=1000)
            controller.tick(now_ms=1000)
            controller.tick(now_ms=1000)
            # exactly one stop and one target order must exist, no matter
            # how many times tick() re-observes the same PROTECTING phase
            order_types = sorted(row["type"] for row in exchange._orders.values())
            self.assertEqual(order_types, ["LIMIT", "STOP_MARKET", "TAKE_PROFIT_MARKET"])


class TestUnknownPositionFaultInjection(unittest.TestCase):
    def test_start_refuses_when_open_orders_already_exist(self):
        exchange = FakeExchange()
        with TempLedger() as ledger:
            controller = Controller(exchange, ledger)
            # Plant a foreign open order directly, bypassing the controller.
            exchange._orders["999"] = {"order_id": "999", "symbol": "BTC-USDT", "side": "SELL",
                                        "positionSide": "SHORT", "type": "LIMIT", "quantity": 1.0,
                                        "filled_qty": 0.0, "status": "NEW", "stop_price": None, "price": 50.0,
                                        "origQty": "1.0"}
            with self.assertRaises(ValueError):
                controller.start(_plan())
            self.assertEqual(controller._read()["phase"], Phase.EMPTY)  # never even started

    def test_start_refuses_when_existing_position_row_present(self):
        exchange = FakeExchange()
        exchange.set_foreign_position("BTC-USDT")
        with TempLedger() as ledger:
            controller = Controller(exchange, ledger)
            with self.assertRaises(ValueError):
                controller.start(_plan())
            self.assertEqual(controller._read()["phase"], Phase.EMPTY)


class TestPrecisionErrorFaultInjection(unittest.TestCase):
    def test_halted_on_unexpected_exception_never_silently_continues(self):
        """Simulates a precision/parsing-style bug surfacing as an
        exception mid-tick (e.g. a malformed query response the adapter
        layer itself would normally reject) - the controller must HALT,
        never guess a phase transition."""
        exchange = FakeExchange()
        with TempLedger() as ledger:
            controller = Controller(exchange, ledger)
            controller.start(_plan())

            def raising_query(symbol, order_id):
                raise ValueError("simulated malformed response")
            exchange.query_order_by_id = raising_query

            result = controller.tick(now_ms=1000)
            self.assertEqual(result["phase"], Phase.HALTED)
            self.assertEqual(result["data"]["halt_reason"], "ValueError")

            # a halted controller must not silently resume on a later tick
            result2 = controller.tick(now_ms=2000)
            self.assertEqual(result2["phase"], Phase.HALTED)


class TestRestartReconciliation(unittest.TestCase):
    def test_new_controller_instance_resumes_from_persisted_journal(self):
        """A fresh Controller() pointed at the SAME ledger file (simulating
        a process restart) must pick up exactly where the previous
        instance left off, not lose or duplicate state."""
        exchange = FakeExchange()
        with TempLedger() as ledger:
            controller_a = Controller(exchange, ledger)
            controller_a.start(_plan())
            exchange.fill("1")
            controller_a.tick(now_ms=1000)  # -> PROTECTING

            controller_b = Controller(exchange, ledger)  # simulates a restart against the same ledger
            resumed = controller_b._read()
            self.assertEqual(resumed["phase"], Phase.PROTECTING)
            self.assertEqual(resumed["data"]["stop_local_id"], "stop-entry-setup-1")

            exchange.fill("2")
            result = controller_b.tick(now_ms=1000)
            self.assertEqual(result["phase"], Phase.DONE)


if __name__ == "__main__":
    unittest.main()
