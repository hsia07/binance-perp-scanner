"""Offline tests for bingx_execution/coordinator.py - the real
order-submission coordinator PR #5 blocker 5 asked for: enforcement of
the symbol lock (not just exposing unresolved()), account/environment
binding, and evidence-based reconciliation that never assumes the first
same-symbol open order belongs to the unknown attempt.
"""
import os
import tempfile
import unittest

from bingx_execution import coordinator, state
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


def _req(symbol="BTC-USDT", client_id="local-1", side="BUY", position_side="LONG", quantity=0.01):
    return OrderRequest(symbol=symbol, side=side, position_side=position_side, order_type="MARKET",
                         quantity=quantity, client_id=client_id)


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
            coord = coordinator.Coordinator(adapter, ledger)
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
            coord = coordinator.Coordinator(adapter, ledger)
            adapter.script_create_order(TimeoutError("simulated timeout"))
            with self.assertRaises(TimeoutError):
                coord.submit(_req(symbol="BTC-USDT", client_id="local-1"))

            adapter.script_create_order(_order_result("777", "NEW"))
            local_id = coord.submit(_req(symbol="ETH-USDT", client_id="local-2"))
            self.assertEqual(ledger.get(local_id)["lifecycle"], state.LIFECYCLE_ACKED)

    def test_successful_submit_reaches_acked(self):
        with TempLedger() as ledger:
            adapter = FakeAdapter()
            coord = coordinator.Coordinator(adapter, ledger)
            adapter.script_create_order(_order_result("777", "NEW"))
            local_id = coord.submit(_req())
            row = ledger.get(local_id)
            self.assertEqual(row["lifecycle"], state.LIFECYCLE_ACKED)
            self.assertEqual(row["order_id"], "777")

    def test_rejected_order_marks_rejected_not_unknown(self):
        with TempLedger() as ledger:
            adapter = FakeAdapter()
            coord = coordinator.Coordinator(adapter, ledger)
            adapter.script_create_order(_order_result("777", "REJECTED"))
            local_id = coord.submit(_req())
            self.assertEqual(ledger.get(local_id)["lifecycle"], state.LIFECYCLE_REJECTED)

    def test_missing_order_id_marks_unknown(self):
        with TempLedger() as ledger:
            adapter = FakeAdapter()
            coord = coordinator.Coordinator(adapter, ledger)
            adapter.script_create_order(_order_result(None, "UNKNOWN"))
            local_id = coord.submit(_req())
            self.assertEqual(ledger.get(local_id)["lifecycle"], state.LIFECYCLE_UNKNOWN)


class TestReconciliationNeverAssumesFirstOpenOrder(unittest.TestCase):
    """PR #5 blocker 5's other named failure mode: "do not assume the
    first open order belongs to an unknown attempt"."""

    def _make_unknown(self, ledger, adapter, coord, *, client_id="local-1", side="BUY", position_side="LONG", quantity=0.01):
        adapter.script_create_order(TimeoutError("simulated timeout"))
        with self.assertRaises(TimeoutError):
            coord.submit(_req(client_id=client_id, side=side, position_side=position_side, quantity=quantity))

    def test_zero_matching_open_orders_raises_ambiguous(self):
        with TempLedger() as ledger:
            adapter = FakeAdapter()
            coord = coordinator.Coordinator(adapter, ledger)
            self._make_unknown(ledger, adapter, coord)
            adapter.script_open_orders([])
            with self.assertRaises(coordinator.AmbiguousReconciliation):
                coord.reconcile_unknown("local-1")
            self.assertEqual(ledger.get("local-1")["lifecycle"], state.LIFECYCLE_UNKNOWN)  # stays UNKNOWN, not silently resolved

    def test_multiple_matching_open_orders_raises_ambiguous_not_first_one(self):
        """Two open orders on the SAME symbol/side/position_side/quantity
        both plausibly match - a version that "assumed the first" would
        pick one arbitrarily and silently misattribute it."""
        with TempLedger() as ledger:
            adapter = FakeAdapter()
            coord = coordinator.Coordinator(adapter, ledger)
            self._make_unknown(ledger, adapter, coord, quantity=0.01)
            candidate_a = _order_result("111", "NEW", native={"side": "BUY", "positionSide": "LONG", "origQty": "0.01"})
            candidate_b = _order_result("222", "NEW", native={"side": "BUY", "positionSide": "LONG", "origQty": "0.01"})
            adapter.script_open_orders([candidate_a, candidate_b])
            with self.assertRaises(coordinator.AmbiguousReconciliation):
                coord.reconcile_unknown("local-1")
            self.assertEqual(ledger.get("local-1")["lifecycle"], state.LIFECYCLE_UNKNOWN)

    def test_single_matching_open_order_resolves_with_evidence(self):
        with TempLedger() as ledger:
            adapter = FakeAdapter()
            coord = coordinator.Coordinator(adapter, ledger)
            self._make_unknown(ledger, adapter, coord, quantity=0.01)
            match = _order_result("111", "NEW", native={"side": "BUY", "positionSide": "LONG", "origQty": "0.01"})
            decoy = _order_result("222", "NEW", native={"side": "SELL", "positionSide": "SHORT", "origQty": "0.05"})
            adapter.script_open_orders([decoy, match])  # decoy listed FIRST - must not be picked just because it's first
            result = coord.reconcile_unknown("local-1")
            self.assertEqual(result["order_id"], "111")
            row = ledger.get("local-1")
            self.assertEqual(row["lifecycle"], state.LIFECYCLE_RECONCILED)
            self.assertEqual(row["order_id"], "111")
            self.assertIn("evidence=", row["note"])

    def test_reconcile_on_non_unknown_row_rejected(self):
        with TempLedger() as ledger:
            adapter = FakeAdapter()
            coord = coordinator.Coordinator(adapter, ledger)
            adapter.script_create_order(_order_result("777", "NEW"))
            local_id = coord.submit(_req())  # goes straight to ACKED
            with self.assertRaises(ValueError):
                coord.reconcile_unknown(local_id)


if __name__ == "__main__":
    unittest.main()
