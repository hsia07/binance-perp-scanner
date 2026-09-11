"""Offline tests for bingx_execution/coordinator.py - the real
order-submission coordinator. Covers: enforcement of the symbol lock,
account/environment binding, candidate-vs-ownership evidence for
reconciliation (never auto-claiming even a unique match), the
execution-wide mutual-exclusion lock, and stale-SENT crash recovery.
"""
import os
import tempfile
import unittest

from bingx_execution import coordinator, state
from bingx_execution import lock as lock_mod
from exchange_core.interface import OrderRequest, OrderResult


def _order_result(order_id, status, native=None):
    return OrderResult(order_id=order_id, client_id="", status=status, filled_qty=0.0, avg_price=None, native=native or {})


class FakeAdapter:
    """Duck-types just what Coordinator needs: environment,
    account_fingerprint, create_order(), open_orders()."""

    def __init__(self, *, environment="BINGX_VST", account_fingerprint="acct-1"):
        self.environment = environment
        self.account_fingerprint = account_fingerprint
        self._create_order_results = []
        self._create_order_exceptions = []
        self._open_orders_result = ()
        self.create_order_calls = 0

    def script_create_order(self, result_or_exception):
        if isinstance(result_or_exception, Exception):
            self._create_order_exceptions.append(result_or_exception)
        else:
            self._create_order_results.append(result_or_exception)

    def script_open_orders(self, results):
        self._open_orders_result = tuple(results)

    def create_order(self, request):
        self.create_order_calls += 1
        if self._create_order_exceptions:
            raise self._create_order_exceptions.pop(0)
        return self._create_order_results.pop(0)

    def open_orders(self, symbol):
        return self._open_orders_result


class TempLedger:
    def __init__(self, account_fingerprint="acct-1", environment="BINGX_VST", code_fingerprint="fp-1"):
        self._kwargs = dict(account_fingerprint=account_fingerprint, environment=environment, code_fingerprint=code_fingerprint)

    def __enter__(self):
        fd, self.path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        os.remove(self.path)
        self.ledger = state.Ledger(self.path, **self._kwargs)
        return self.ledger

    def __exit__(self, *exc):
        self.ledger.close()
        for suffix in ("", "-wal", "-shm"):
            p = self.path + suffix
            if os.path.exists(p):
                os.remove(p)


def _req(symbol="BTC-USDT", client_id="local-1", side="BUY", position_side="LONG", quantity=0.01,
         order_type="MARKET", price=None, stop_price=None):
    return OrderRequest(symbol=symbol, side=side, position_side=position_side, order_type=order_type,
                         quantity=quantity, client_id=client_id, price=price, stop_price=stop_price)


class TestBinding(unittest.TestCase):
    def test_mismatched_account_fingerprint_rejected(self):
        with TempLedger(account_fingerprint="acct-1") as ledger:
            adapter = FakeAdapter(account_fingerprint="acct-DIFFERENT")
            with self.assertRaises(coordinator.BindingMismatch):
                coordinator.Coordinator(adapter, ledger)

    def test_mismatched_environment_rejected(self):
        with TempLedger(environment="BINGX_VST") as ledger:
            adapter = FakeAdapter(environment="BINGX_LIVE")
            with self.assertRaises(coordinator.BindingMismatch):
                coordinator.Coordinator(adapter, ledger)

    def test_adapter_without_account_fingerprint_rejected(self):
        with TempLedger() as ledger:
            class NoFingerprintAdapter:
                environment = "BINGX_VST"
            with self.assertRaises(coordinator.BindingMismatch):
                coordinator.Coordinator(NoFingerprintAdapter(), ledger)

    def test_matching_binding_constructs_cleanly(self):
        with TempLedger() as ledger:
            adapter = FakeAdapter()
            coordinator.Coordinator(adapter, ledger)  # must not raise


class TestSymbolLockEnforced(unittest.TestCase):
    """The exact enforcement point PR #5 blocker 5 found missing: nothing
    consulted unresolved() before allowing a new intent."""

    def test_submit_after_unknown_is_refused_before_any_network_call(self):
        with TempLedger() as ledger:
            adapter = FakeAdapter()
            coord = coordinator.Coordinator(adapter, ledger, clock=lambda: 1000)
            adapter.script_create_order(TimeoutError("simulated timeout"))
            with self.assertRaises(TimeoutError):
                coord.submit(_req(client_id="local-1"))
            self.assertEqual(ledger.get("local-1")["lifecycle"], state.LIFECYCLE_UNKNOWN)

            with self.assertRaises(coordinator.SymbolLocked):
                coord.submit(_req(client_id="local-2"))
            self.assertEqual(adapter.create_order_calls, 1)  # second submit must never reach create_order
            self.assertIsNone(ledger.get("local-2"))          # and must never even be recorded

    def test_different_symbol_not_blocked_by_unresolved_intent(self):
        with TempLedger() as ledger:
            adapter = FakeAdapter()
            coord = coordinator.Coordinator(adapter, ledger, clock=lambda: 1000)
            adapter.script_create_order(TimeoutError("simulated timeout"))
            with self.assertRaises(TimeoutError):
                coord.submit(_req(symbol="BTC-USDT", client_id="local-1"))

            adapter.script_create_order(_order_result("777", "NEW"))
            local_id = coord.submit(_req(symbol="ETH-USDT", client_id="local-2"))
            self.assertEqual(ledger.get(local_id)["lifecycle"], state.LIFECYCLE_ACKED)

    def test_successful_submit_reaches_acked(self):
        with TempLedger() as ledger:
            adapter = FakeAdapter()
            coord = coordinator.Coordinator(adapter, ledger, clock=lambda: 1000)
            adapter.script_create_order(_order_result("777", "NEW"))
            local_id = coord.submit(_req())
            row = ledger.get(local_id)
            self.assertEqual(row["lifecycle"], state.LIFECYCLE_ACKED)
            self.assertEqual(row["order_id"], "777")

    def test_rejected_order_marks_rejected_not_unknown(self):
        with TempLedger() as ledger:
            adapter = FakeAdapter()
            coord = coordinator.Coordinator(adapter, ledger, clock=lambda: 1000)
            adapter.script_create_order(_order_result("777", "REJECTED"))
            local_id = coord.submit(_req())
            self.assertEqual(ledger.get(local_id)["lifecycle"], state.LIFECYCLE_REJECTED)

    def test_missing_order_id_marks_unknown(self):
        with TempLedger() as ledger:
            adapter = FakeAdapter()
            coord = coordinator.Coordinator(adapter, ledger, clock=lambda: 1000)
            adapter.script_create_order(_order_result(None, "UNKNOWN"))
            local_id = coord.submit(_req())
            self.assertEqual(ledger.get(local_id)["lifecycle"], state.LIFECYCLE_UNKNOWN)


class TestCandidateVsOwnership(unittest.TestCase):
    """Second-round independent review's core finding: matching only on
    side/position_side/quantity let an unrelated LIMIT order at a
    different price get matched to a STOP_MARKET intent. Candidates now
    also exclude on order type and price/stop_price, AND a unique
    candidate is never auto-claimed - confirm_ownership() requires an
    explicit, caller-asserted decision."""

    def _make_unknown_stop_intent(self, ledger, adapter, coord, *, client_id="local-1",
                                   side="SELL", position_side="LONG", quantity=0.01, stop_price=99.0):
        adapter.script_create_order(TimeoutError("simulated timeout"))
        with self.assertRaises(TimeoutError):
            coord.submit(_req(client_id=client_id, side=side, position_side=position_side,
                               quantity=quantity, order_type="STOP_MARKET", stop_price=stop_price))

    def test_limit_order_at_different_price_excluded_from_stop_market_intent(self):
        """The exact repro: an unrelated LIMIT order sharing side/
        position_side/quantity with an unresolved STOP_MARKET intent must
        NOT be treated as a candidate - order type and price differ."""
        with TempLedger() as ledger:
            adapter = FakeAdapter()
            coord = coordinator.Coordinator(adapter, ledger, clock=lambda: 1000)
            self._make_unknown_stop_intent(ledger, adapter, coord, quantity=0.01, stop_price=99.0)
            unrelated_limit = _order_result("999", "NEW", native={
                "side": "SELL", "positionSide": "LONG", "origQty": "0.01", "type": "LIMIT", "price": "105.0",
            })
            adapter.script_open_orders([unrelated_limit])
            candidates = coord.find_reconciliation_candidates("local-1")
            self.assertEqual(candidates, [])

    def test_matching_stop_market_at_correct_price_is_a_candidate(self):
        with TempLedger() as ledger:
            adapter = FakeAdapter()
            coord = coordinator.Coordinator(adapter, ledger, clock=lambda: 1000)
            self._make_unknown_stop_intent(ledger, adapter, coord, quantity=0.01, stop_price=99.0)
            real_stop = _order_result("111", "NEW", native={
                "side": "SELL", "positionSide": "LONG", "origQty": "0.01", "type": "STOP_MARKET", "stopPrice": "99.0",
            })
            adapter.script_open_orders([real_stop])
            candidates = coord.find_reconciliation_candidates("local-1")
            self.assertEqual([c.order_id for c in candidates], ["111"])

    def test_stop_market_at_wrong_trigger_price_excluded(self):
        with TempLedger() as ledger:
            adapter = FakeAdapter()
            coord = coordinator.Coordinator(adapter, ledger, clock=lambda: 1000)
            self._make_unknown_stop_intent(ledger, adapter, coord, quantity=0.01, stop_price=99.0)
            wrong_price_stop = _order_result("222", "NEW", native={
                "side": "SELL", "positionSide": "LONG", "origQty": "0.01", "type": "STOP_MARKET", "stopPrice": "95.0",
            })
            adapter.script_open_orders([wrong_price_stop])
            candidates = coord.find_reconciliation_candidates("local-1")
            self.assertEqual(candidates, [])

    def test_unique_candidate_is_not_auto_claimed(self):
        """Even a single, seemingly-unique candidate is not proof of
        ownership - find_reconciliation_candidates() alone must never
        change ledger state."""
        with TempLedger() as ledger:
            adapter = FakeAdapter()
            coord = coordinator.Coordinator(adapter, ledger, clock=lambda: 1000)
            self._make_unknown_stop_intent(ledger, adapter, coord, quantity=0.01, stop_price=99.0)
            real_stop = _order_result("111", "NEW", native={
                "side": "SELL", "positionSide": "LONG", "origQty": "0.01", "type": "STOP_MARKET", "stopPrice": "99.0",
            })
            adapter.script_open_orders([real_stop])
            candidates = coord.find_reconciliation_candidates("local-1")
            self.assertEqual(len(candidates), 1)
            # Still UNKNOWN - a candidate was found, but NOT confirmed.
            self.assertEqual(ledger.get("local-1")["lifecycle"], state.LIFECYCLE_UNKNOWN)

    def test_confirm_ownership_of_a_real_candidate_resolves(self):
        with TempLedger() as ledger:
            adapter = FakeAdapter()
            coord = coordinator.Coordinator(adapter, ledger, clock=lambda: 1000)
            self._make_unknown_stop_intent(ledger, adapter, coord, quantity=0.01, stop_price=99.0)
            real_stop = _order_result("111", "NEW", native={
                "side": "SELL", "positionSide": "LONG", "origQty": "0.01", "type": "STOP_MARKET", "stopPrice": "99.0",
            })
            adapter.script_open_orders([real_stop])
            result = coord.confirm_ownership("local-1", "111", evidence="operator manually verified via exchange UI")
            self.assertEqual(result["order_id"], "111")
            self.assertEqual(ledger.get("local-1")["lifecycle"], state.LIFECYCLE_RECONCILED)

    def test_confirm_ownership_of_an_excluded_order_refused(self):
        """Cannot confirm ownership of an order find_reconciliation_
        candidates() has already excluded (the unrelated LIMIT)."""
        with TempLedger() as ledger:
            adapter = FakeAdapter()
            coord = coordinator.Coordinator(adapter, ledger, clock=lambda: 1000)
            self._make_unknown_stop_intent(ledger, adapter, coord, quantity=0.01, stop_price=99.0)
            unrelated_limit = _order_result("999", "NEW", native={
                "side": "SELL", "positionSide": "LONG", "origQty": "0.01", "type": "LIMIT", "price": "105.0",
            })
            adapter.script_open_orders([unrelated_limit])
            with self.assertRaises(coordinator.OwnershipNotConfirmed):
                coord.confirm_ownership("local-1", "999", evidence="I think it's this one")
            self.assertEqual(ledger.get("local-1")["lifecycle"], state.LIFECYCLE_UNKNOWN)

    def test_multiple_candidates_neither_auto_resolved_nor_confirmable_ambiguously(self):
        with TempLedger() as ledger:
            adapter = FakeAdapter()
            coord = coordinator.Coordinator(adapter, ledger, clock=lambda: 1000)
            self._make_unknown_stop_intent(ledger, adapter, coord, quantity=0.01, stop_price=99.0)
            candidate_a = _order_result("111", "NEW", native={"side": "SELL", "positionSide": "LONG", "origQty": "0.01", "type": "STOP_MARKET", "stopPrice": "99.0"})
            candidate_b = _order_result("222", "NEW", native={"side": "SELL", "positionSide": "LONG", "origQty": "0.01", "type": "STOP_MARKET", "stopPrice": "99.0"})
            adapter.script_open_orders([candidate_a, candidate_b])
            candidates = coord.find_reconciliation_candidates("local-1")
            self.assertEqual(len(candidates), 2)
            # An operator CAN still confirm one specific candidate by id -
            # ambiguity blocks automatic resolution, not an explicit human choice.
            result = coord.confirm_ownership("local-1", "222", evidence="confirmed via exchange trade history timestamp")
            self.assertEqual(result["order_id"], "222")

    def test_confirm_no_order_was_created_requires_zero_candidates(self):
        with TempLedger() as ledger:
            adapter = FakeAdapter()
            coord = coordinator.Coordinator(adapter, ledger, clock=lambda: 1000)
            self._make_unknown_stop_intent(ledger, adapter, coord, quantity=0.01, stop_price=99.0)
            adapter.script_open_orders([])
            result = coord.confirm_no_order_was_created("local-1", evidence="account audit found nothing matching")
            self.assertEqual(ledger.get("local-1")["lifecycle"], state.LIFECYCLE_RECONCILED)
            self.assertIsNone(result["order_id"])

    def test_confirm_no_order_was_created_refused_if_candidates_exist(self):
        with TempLedger() as ledger:
            adapter = FakeAdapter()
            coord = coordinator.Coordinator(adapter, ledger, clock=lambda: 1000)
            self._make_unknown_stop_intent(ledger, adapter, coord, quantity=0.01, stop_price=99.0)
            real_stop = _order_result("111", "NEW", native={"side": "SELL", "positionSide": "LONG", "origQty": "0.01", "type": "STOP_MARKET", "stopPrice": "99.0"})
            adapter.script_open_orders([real_stop])
            with self.assertRaises(coordinator.AmbiguousReconciliation):
                coord.confirm_no_order_was_created("local-1", evidence="I didn't look very hard")
            self.assertEqual(ledger.get("local-1")["lifecycle"], state.LIFECYCLE_UNKNOWN)


class TestExecutionLockIntegration(unittest.TestCase):
    """Second-round review: unresolved()-check-then-record_intent() was
    two separate statements, not one atomic unit - closed by wrapping the
    whole submit() sequence in the execution lock."""

    def test_submit_refused_while_lock_held_by_another_holder(self):
        """Uses a genuinely SEPARATE ExecutionLock instance to represent
        "another holder" - coord._lock is reentrant now (point 4), so a
        second acquire() on THAT SAME instance would no longer raise; a
        different instance sharing the same underlying connection/file
        is what actually proves mutual exclusion across holders."""
        with TempLedger() as ledger:
            adapter = FakeAdapter()
            coord = coordinator.Coordinator(adapter, ledger, clock=lambda: 1000)
            other_lock = lock_mod.ExecutionLock(ledger.connection, clock=lambda: 1000)
            other_lock.acquire()  # simulate another in-flight submit() holding the lock
            try:
                with self.assertRaises(lock_mod.LockHeld):
                    coord.submit(_req())
                self.assertEqual(adapter.create_order_calls, 0)  # must never have reached the network call
            finally:
                other_lock.release()

    def test_two_coordinators_sharing_a_ledger_serialize_submits(self):
        """Two Coordinator instances built on genuinely SEPARATE
        state.Ledger connections to the SAME file (simulating two
        processes) must never both be mid-flight through submit() at
        once."""
        fd, path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        os.remove(path)
        ledger_a = state.Ledger(path, code_fingerprint="fp-1", account_fingerprint="acct-1", environment="BINGX_VST")
        ledger_b = state.Ledger(path, code_fingerprint="fp-1", account_fingerprint="acct-1", environment="BINGX_VST")
        try:
            adapter_a = FakeAdapter()
            adapter_b = FakeAdapter()
            coord_a = coordinator.Coordinator(adapter_a, ledger_a, clock=lambda: 1000)
            coord_b = coordinator.Coordinator(adapter_b, ledger_b, clock=lambda: 1000)

            coord_a._lock.acquire()
            try:
                with self.assertRaises(lock_mod.LockHeld):
                    coord_b.submit(_req(client_id="local-b"))
                self.assertIsNone(ledger_a.get("local-b"))
                self.assertEqual(adapter_b.create_order_calls, 0)
            finally:
                coord_a._lock.release()
        finally:
            ledger_a.close()
            ledger_b.close()
            for suffix in ("", "-wal", "-shm"):
                p = path + suffix
                if os.path.exists(p):
                    os.remove(p)


class TestRecoverStaleSent(unittest.TestCase):
    """The other named scenario: a process crashes between mark_sent()
    committing and the outcome being persisted - either before the
    request reached the exchange, or after a real response was received
    but before this process could record it. Both leave a row stuck in
    SENT with no live holder to resolve it."""

    def test_stale_sent_row_recovered_to_unknown(self):
        with TempLedger() as ledger:
            ledger.record_intent("local-1", symbol="BTC-USDT", side="BUY", position_side="LONG",
                                  order_type="MARKET", quantity=0.01)
            ledger.mark_sent("local-1")  # simulates the crash: nothing ever resolves this further
            adapter = FakeAdapter()
            coord = coordinator.Coordinator(adapter, ledger, clock=lambda: 1000)
            coord.recover_stale_sent("local-1", note="process crashed, no live holder")
            self.assertEqual(ledger.get("local-1")["lifecycle"], state.LIFECYCLE_UNKNOWN)

    def test_recovery_then_finds_the_order_that_really_was_created(self):
        """"Response received but not yet persisted": the exchange DID
        create the order, the process just crashed before mark_acked()
        recorded it. Recovery must lead to finding it via the normal
        candidate/ownership path, not by guessing."""
        with TempLedger() as ledger:
            ledger.record_intent("local-1", symbol="BTC-USDT", side="BUY", position_side="LONG",
                                  order_type="LIMIT", quantity=0.01, price=100.0)
            ledger.mark_sent("local-1")
            adapter = FakeAdapter()
            coord = coordinator.Coordinator(adapter, ledger, clock=lambda: 1000)
            coord.recover_stale_sent("local-1", note="process crashed after the exchange responded")

            real_order = _order_result("555", "NEW", native={
                "side": "BUY", "positionSide": "LONG", "origQty": "0.01", "type": "LIMIT", "price": "100.0",
            })
            adapter.script_open_orders([real_order])
            candidates = coord.find_reconciliation_candidates("local-1")
            self.assertEqual([c.order_id for c in candidates], ["555"])
            coord.confirm_ownership("local-1", "555", evidence="matched by type/price/qty, confirmed via trade history")
            self.assertEqual(ledger.get("local-1")["order_id"], "555")

    def test_recovery_refused_on_non_sent_row(self):
        with TempLedger() as ledger:
            adapter = FakeAdapter()
            coord = coordinator.Coordinator(adapter, ledger, clock=lambda: 1000)
            adapter.script_create_order(_order_result("777", "NEW"))
            local_id = coord.submit(_req())  # goes straight to ACKED
            with self.assertRaises(ValueError):
                coord.recover_stale_sent(local_id)

    def test_recovery_refused_while_lock_is_live(self):
        with TempLedger() as ledger:
            ledger.record_intent("local-1", symbol="BTC-USDT", side="BUY", position_side="LONG",
                                  order_type="MARKET", quantity=0.01)
            ledger.mark_sent("local-1")
            adapter = FakeAdapter()
            coord = coordinator.Coordinator(adapter, ledger, clock=lambda: 1000)
            # A genuinely SEPARATE ExecutionLock instance (same connection,
            # since this is a same-process test, but a different object -
            # coord._lock is reentrant now, so re-acquiring THAT SAME
            # instance would no longer represent "someone else holds it").
            other_lock = lock_mod.ExecutionLock(ledger.connection, clock=lambda: 1000)
            other_lock.acquire()  # simulate a live, different process still mid-flight
            try:
                with self.assertRaises(Exception):
                    coord.recover_stale_sent("local-1")
            finally:
                other_lock.release()


if __name__ == "__main__":
    unittest.main()
