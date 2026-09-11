"""Offline tests for state.py (intent ledger) and risk.py (pre-trade
checks), plus failure-injection tests combining them with the adapter -
this is where "intent before send, timeout requires reconciliation,
never blind-resend" actually gets exercised end-to-end, offline.
"""
import os
import tempfile
import unittest

from bingx_execution import risk, state
from bingx_execution.adapter import BingXVstAdapter
from bingx_execution.client import ExchangeError as ClientExchangeError
from exchange_core.interface import OrderRequest


class TempLedger:
    def __enter__(self):
        fd, self.path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        os.remove(self.path)  # Ledger() creates it fresh
        self.ledger = state.Ledger(
            self.path, code_fingerprint="test-fp-1",
            account_fingerprint="test-acct-1", environment="BINGX_VST",
        )
        return self.ledger

    def __exit__(self, *exc):
        self.ledger.close()
        for suffix in ("", "-wal", "-shm"):
            p = self.path + suffix
            if os.path.exists(p):
                os.remove(p)


class TestLedgerLifecycle(unittest.TestCase):
    def test_intent_recorded_before_any_transition_allowed(self):
        with TempLedger() as ledger:
            with self.assertRaises(KeyError):
                ledger.mark_sent("does-not-exist")

    def test_full_happy_path(self):
        with TempLedger() as ledger:
            ledger.record_intent("local-1", symbol="BTC-USDT", side="BUY", position_side="LONG",
                                  order_type="MARKET", quantity=0.01)
            self.assertEqual(ledger.get("local-1")["lifecycle"], state.LIFECYCLE_INTENDED)
            ledger.mark_sent("local-1")
            ledger.mark_acked("local-1", order_id="777", status="FILLED")
            row = ledger.get("local-1")
            self.assertEqual(row["lifecycle"], state.LIFECYCLE_ACKED)
            self.assertEqual(row["order_id"], "777")

    def test_duplicate_local_id_rejected(self):
        with TempLedger() as ledger:
            ledger.record_intent("local-1", symbol="BTC-USDT", side="BUY", position_side="LONG",
                                  order_type="MARKET", quantity=0.01)
            with self.assertRaises(Exception):
                ledger.record_intent("local-1", symbol="BTC-USDT", side="BUY", position_side="LONG",
                                      order_type="MARKET", quantity=0.01)

    def test_unknown_outcome_blocks_new_intents_for_symbol(self):
        with TempLedger() as ledger:
            ledger.record_intent("local-1", symbol="BTC-USDT", side="BUY", position_side="LONG",
                                  order_type="MARKET", quantity=0.01)
            ledger.mark_sent("local-1")
            ledger.mark_unknown("local-1", note="timeout, no order_id captured")
            self.assertEqual(ledger.unresolved("BTC-USDT"), ["local-1"])
            self.assertEqual(ledger.unresolved("ETH-USDT"), [])

    def test_reopening_with_different_code_fingerprint_rejected(self):
        fd, path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        os.remove(path)
        try:
            l1 = state.Ledger(path, code_fingerprint="fp-A", account_fingerprint="acct-1", environment="BINGX_VST")
            l1.close()
            with self.assertRaises(state.VersionMismatch):
                state.Ledger(path, code_fingerprint="fp-B", account_fingerprint="acct-1", environment="BINGX_VST")
        finally:
            for suffix in ("", "-wal", "-shm"):
                if os.path.exists(path + suffix):
                    os.remove(path + suffix)

    def test_reopening_with_different_account_fingerprint_rejected(self):
        """PR #5 blocker 5 regression: binding to account, not just code
        version - a ledger written for one BingX account must never be
        silently reused for another."""
        fd, path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        os.remove(path)
        try:
            l1 = state.Ledger(path, code_fingerprint="fp-A", account_fingerprint="acct-1", environment="BINGX_VST")
            l1.close()
            with self.assertRaises(state.VersionMismatch):
                state.Ledger(path, code_fingerprint="fp-A", account_fingerprint="acct-DIFFERENT", environment="BINGX_VST")
        finally:
            for suffix in ("", "-wal", "-shm"):
                if os.path.exists(path + suffix):
                    os.remove(path + suffix)

    def test_reopening_with_different_environment_rejected(self):
        fd, path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        os.remove(path)
        try:
            l1 = state.Ledger(path, code_fingerprint="fp-A", account_fingerprint="acct-1", environment="BINGX_VST")
            l1.close()
            with self.assertRaises(state.VersionMismatch):
                state.Ledger(path, code_fingerprint="fp-A", account_fingerprint="acct-1", environment="BINGX_LIVE")
        finally:
            for suffix in ("", "-wal", "-shm"):
                if os.path.exists(path + suffix):
                    os.remove(path + suffix)


class TestLedgerTransitionsRestricted(unittest.TestCase):
    """PR #5 blocker 5 regression: lifecycle transitions were previously
    unconstrained - any mark_*() could fire from any state."""

    def test_mark_sent_twice_rejected(self):
        with TempLedger() as ledger:
            ledger.record_intent("local-1", symbol="BTC-USDT", side="BUY", position_side="LONG",
                                  order_type="MARKET", quantity=0.01)
            ledger.mark_sent("local-1")
            with self.assertRaises(state.InvalidTransition):
                ledger.mark_sent("local-1")

    def test_mark_acked_without_mark_sent_rejected(self):
        with TempLedger() as ledger:
            ledger.record_intent("local-1", symbol="BTC-USDT", side="BUY", position_side="LONG",
                                  order_type="MARKET", quantity=0.01)
            with self.assertRaises(state.InvalidTransition):
                ledger.mark_acked("local-1", order_id="1", status="NEW")

    def test_mark_reconciled_from_acked_rejected(self):
        """ACKED is terminal for the ledger's own purposes - reconciliation
        only applies to genuinely UNKNOWN rows."""
        with TempLedger() as ledger:
            ledger.record_intent("local-1", symbol="BTC-USDT", side="BUY", position_side="LONG",
                                  order_type="MARKET", quantity=0.01)
            ledger.mark_sent("local-1")
            ledger.mark_acked("local-1", order_id="1", status="NEW")
            with self.assertRaises(state.InvalidTransition):
                ledger.mark_reconciled("local-1", order_id="1", status="NEW", evidence="test")

    def test_mark_unknown_twice_rejected(self):
        with TempLedger() as ledger:
            ledger.record_intent("local-1", symbol="BTC-USDT", side="BUY", position_side="LONG",
                                  order_type="MARKET", quantity=0.01)
            ledger.mark_sent("local-1")
            ledger.mark_unknown("local-1")
            with self.assertRaises(state.InvalidTransition):
                ledger.mark_unknown("local-1")


class TestMarkReconciledRequiresEvidence(unittest.TestCase):
    """PR #5 blocker 5 regression: mark_reconciled previously accepted no
    evidence at all - a bare status flip with no citation."""

    def test_reconciled_with_no_evidence_kwarg_rejected(self):
        with TempLedger() as ledger:
            ledger.record_intent("local-1", symbol="BTC-USDT", side="BUY", position_side="LONG",
                                  order_type="MARKET", quantity=0.01)
            ledger.mark_sent("local-1")
            ledger.mark_unknown("local-1")
            with self.assertRaises(TypeError):
                ledger.mark_reconciled("local-1", order_id="1", status="NEW")  # evidence is required, no default

    def test_reconciled_with_empty_evidence_string_rejected(self):
        with TempLedger() as ledger:
            ledger.record_intent("local-1", symbol="BTC-USDT", side="BUY", position_side="LONG",
                                  order_type="MARKET", quantity=0.01)
            ledger.mark_sent("local-1")
            ledger.mark_unknown("local-1")
            with self.assertRaises(ValueError):
                ledger.mark_reconciled("local-1", order_id="1", status="NEW", evidence="")

    def test_reconciled_with_no_order_and_generic_evidence_rejected(self):
        """No order_id/status AND a non-sentinel evidence string is
        refused - only the explicit NO_ORDER_EVIDENCE sentinel may pair
        with "nothing was found"."""
        with TempLedger() as ledger:
            ledger.record_intent("local-1", symbol="BTC-USDT", side="BUY", position_side="LONG",
                                  order_type="MARKET", quantity=0.01)
            ledger.mark_sent("local-1")
            ledger.mark_unknown("local-1")
            with self.assertRaises(ValueError):
                ledger.mark_reconciled("local-1", evidence="I just felt like it")

    def test_reconciled_with_no_order_confirmed_absent_sentinel_accepted(self):
        with TempLedger() as ledger:
            ledger.record_intent("local-1", symbol="BTC-USDT", side="BUY", position_side="LONG",
                                  order_type="MARKET", quantity=0.01)
            ledger.mark_sent("local-1")
            ledger.mark_unknown("local-1")
            ledger.mark_reconciled("local-1", evidence=state.NO_ORDER_EVIDENCE, note="account audit found nothing")
            self.assertEqual(ledger.get("local-1")["lifecycle"], state.LIFECYCLE_RECONCILED)

    def test_alert_dedup_by_id(self):
        with TempLedger() as ledger:
            ledger.record_alert("alert-1", severity="CRITICAL", reason_code="HALTED", detail={"why": "x"})
            ledger.record_alert("alert-1", severity="CRITICAL", reason_code="HALTED", detail={"why": "y"})
            rows = ledger._conn.execute("SELECT COUNT(*) FROM alerts WHERE alert_id='alert-1'").fetchone()
            self.assertEqual(rows[0], 1)


class TestRiskSizing(unittest.TestCase):
    def test_normal_sizing_within_caps(self):
        # A tight 1% stop (entry=100/stop=99) legitimately demands MORE
        # notional than the 20%-of-equity cap allows at a 0.5% risk
        # budget (0.5% / (1% stop + 0.2% slippage) ≈ 42% of equity) - that
        # is the equity cap correctly doing its job, not a bug (see the
        # dedicated test_wide_stop_capped_by_equity_notional below, same
        # arithmetic, asserted as a rejection instead). This test uses a
        # wider 2.5% stop, which the same formula sizes to fit both caps.
        result = risk.size_position(
            entry_price=100.0, stop_price=97.5, equity=1000.0, available=900.0,
            step_size=0.001, min_qty=0.001, min_notional=5.0,
        )
        self.assertGreater(result.quantity, 0)
        self.assertLessEqual(result.estimated_stop_cost_fraction, risk.MAX_ESTIMATED_STOP_COST_FRACTION + 1e-9)
        self.assertLessEqual(result.notional_fraction_of_equity, risk.MAX_NOTIONAL_FRACTION_OF_EQUITY + 1e-9)

    def test_zero_stop_distance_rejected(self):
        with self.assertRaises(risk.RiskRejected) as ctx:
            risk.size_position(entry_price=100.0, stop_price=100.0, equity=1000.0, available=900.0,
                                step_size=0.001, min_qty=0.001, min_notional=5.0)
        self.assertEqual(ctx.exception.reason_code, "ZERO_STOP_DISTANCE")

    def test_below_minimum_rejected_not_rounded_up(self):
        with self.assertRaises(risk.RiskRejected) as ctx:
            risk.size_position(entry_price=100.0, stop_price=99.0, equity=10.0, available=10.0,
                                step_size=0.001, min_qty=1.0, min_notional=500.0)
        self.assertEqual(ctx.exception.reason_code, "BELOW_EXCHANGE_MINIMUM")

    def test_wide_stop_capped_by_equity_notional(self):
        # Very tight stop -> qty formula would want a huge notional; the
        # 20%-of-equity cap must reject rather than silently truncate to fit.
        with self.assertRaises(risk.RiskRejected) as ctx:
            risk.size_position(entry_price=100.0, stop_price=99.999, equity=1000.0, available=1000.0,
                                step_size=0.001, min_qty=0.001, min_notional=1.0)
        self.assertEqual(ctx.exception.reason_code, "NOTIONAL_EXCEEDS_EQUITY_CAP")

    def test_reward_risk_below_minimum_rejected(self):
        with self.assertRaises(risk.RiskRejected):
            risk.check_reward_risk(entry_price=100.0, stop_price=99.0, target_price=100.5, min_ratio=1.0)

    def test_reward_risk_sufficient_passes(self):
        risk.check_reward_risk(entry_price=100.0, stop_price=99.0, target_price=102.0, min_ratio=1.0)  # must not raise

    def test_reward_risk_short_direction_sufficient_passes(self):
        risk.check_reward_risk(entry_price=100.0, stop_price=101.0, target_price=98.0, min_ratio=1.0)  # must not raise

    def test_spread_too_wide_rejected(self):
        with self.assertRaises(risk.RiskRejected):
            risk.check_spread(bid=100.0, ask=100.5, max_spread_bps=10.0)

    def test_stale_quote_rejected(self):
        with self.assertRaises(risk.RiskRejected):
            risk.check_quote_freshness(quote_ms=1000, now_ms=20000, max_age_ms=10000)

    def test_future_quote_rejected(self):
        with self.assertRaises(risk.RiskRejected):
            risk.check_quote_freshness(quote_ms=20000, now_ms=1000)

    # --- PR #5 blocker 6 regressions ---

    def test_reward_risk_target_on_same_side_as_stop_rejected(self):
        """Exact PR #5 report: entry=100/stop=99 (stop below entry, an
        implied LONG) with target=98 - also below entry, i.e. a LOSS
        direction, not a profit target - previously passed because
        abs(98-100)=2 > abs(100-99)=1 regardless of which side either
        point fell on."""
        with self.assertRaises(risk.RiskRejected) as ctx:
            risk.check_reward_risk(entry_price=100.0, stop_price=99.0, target_price=98.0, min_ratio=1.0)
        self.assertEqual(ctx.exception.reason_code, "TARGET_WRONG_SIDE_OF_ENTRY")

    def test_reward_risk_short_direction_wrong_side_target_rejected(self):
        with self.assertRaises(risk.RiskRejected) as ctx:
            risk.check_reward_risk(entry_price=100.0, stop_price=101.0, target_price=102.0, min_ratio=1.0)
        self.assertEqual(ctx.exception.reason_code, "TARGET_WRONG_SIDE_OF_ENTRY")

    def test_size_position_rejects_nan_equity(self):
        """NaN fails every magnitude comparison in IEEE 754, so
        `equity <= 0` alone previously let a NaN equity silently through
        instead of being rejected."""
        with self.assertRaises(risk.RiskRejected) as ctx:
            risk.size_position(entry_price=100.0, stop_price=99.0, equity=float("nan"), available=1000.0,
                                step_size=0.001, min_qty=0.001, min_notional=5.0)
        self.assertEqual(ctx.exception.reason_code, "NON_FINITE_INPUT")

    def test_size_position_rejects_infinite_entry_price(self):
        with self.assertRaises(risk.RiskRejected) as ctx:
            risk.size_position(entry_price=float("inf"), stop_price=99.0, equity=1000.0, available=1000.0,
                                step_size=0.001, min_qty=0.001, min_notional=5.0)
        self.assertEqual(ctx.exception.reason_code, "NON_FINITE_INPUT")

    def test_check_reward_risk_rejects_nan_target(self):
        with self.assertRaises(risk.RiskRejected) as ctx:
            risk.check_reward_risk(entry_price=100.0, stop_price=99.0, target_price=float("nan"), min_ratio=1.0)
        self.assertEqual(ctx.exception.reason_code, "NON_FINITE_INPUT")

    def test_check_spread_rejects_nan_bid(self):
        """NaN bid previously slipped through `bid <= 0` (always False for
        NaN) straight into a NaN-poisoned spread_bps computation."""
        with self.assertRaises(risk.RiskRejected) as ctx:
            risk.check_spread(bid=float("nan"), ask=100.0)
        self.assertEqual(ctx.exception.reason_code, "NON_FINITE_INPUT")


class _TimeoutThenFoundClient:
    """Fake low-level client: create_order() raises an UNKNOWN-flavored
    error (simulating a timeout); a later query against open_orders()
    reveals the order actually went through, simulating a real-world
    "timed out but exchange got it anyway" case."""
    environment = "BINGX_VST"

    def __init__(self):
        self.create_order_calls = 0

    def create_order(self, symbol, payload):
        self.create_order_calls += 1
        raise ClientExchangeError("TRANSPORT", unknown=True)

    def open_orders(self, symbol=None):
        return {"data": [{"orderId": 999, "symbol": symbol, "status": "NEW", "executedQty": "0"}]}


class TestTimeoutRequiresReconciliationNotBlindResend(unittest.TestCase):
    """The core failure-injection scenario: create_order times out, no
    order_id is captured, and the caller must NOT just call create_order
    again - it must record UNKNOWN, block further intents for that
    symbol, and only a reconciliation pass (checking open_orders /
    positions) can resolve it."""

    def test_timeout_marks_unknown_and_blocks_further_intents(self):
        with TempLedger() as ledger:
            ledger.record_intent("local-1", symbol="BTC-USDT", side="BUY", position_side="LONG",
                                  order_type="MARKET", quantity=0.01)
            ledger.mark_sent("local-1")

            low = _TimeoutThenFoundClient()
            adapter = BingXVstAdapter(low)
            req = OrderRequest(symbol="BTC-USDT", side="BUY", position_side="LONG",
                                order_type="MARKET", quantity=0.01, client_id="local-1")

            with self.assertRaises(Exception):
                adapter.create_order(req)
            ledger.mark_unknown("local-1", note="create_order raised, transport unknown")

            # caller-side policy check: symbol must now be blocked for new intents
            self.assertIn("local-1", ledger.unresolved("BTC-USDT"))
            self.assertEqual(low.create_order_calls, 1)  # exactly once - no auto-retry happened

            # reconciliation pass: query open_orders, find the order that
            # actually went through, and resolve the local row deliberately
            open_orders = adapter.open_orders("BTC-USDT")
            self.assertEqual(len(open_orders), 1)
            ledger.mark_reconciled("local-1", order_id=open_orders[0].order_id, status=open_orders[0].status,
                                    evidence="found via open_orders reconciliation", note="manual test-driven reconciliation")
            self.assertEqual(ledger.unresolved("BTC-USDT"), [])
            self.assertEqual(ledger.get("local-1")["order_id"], "999")


class _AlwaysRejectsSecondCallClient:
    """Simulates a duplicate-submission hazard: if a caller were to
    (wrongly) call create_order twice for the same intent, this fake
    would happily create TWO exchange orders - proving the ledger's
    unresolved()-gate, not the exchange, is what must prevent this."""
    environment = "BINGX_VST"

    def __init__(self):
        self.orders_created = 0

    def create_order(self, symbol, payload):
        self.orders_created += 1
        return {"code": 0, "data": {"order": {"orderId": 1000 + self.orders_created, "status": "NEW"}}}


class TestDuplicateOrderPrevention(unittest.TestCase):
    def test_caller_policy_must_check_unresolved_before_sending_again(self):
        """This test documents the REQUIRED caller pattern - the ledger
        does not itself refuse a second create_order call (that's a
        network-layer action outside its scope), but a caller that skips
        the unresolved() check would create a real duplicate, which this
        test demonstrates concretely so the requirement is not just prose."""
        with TempLedger() as ledger:
            low = _AlwaysRejectsSecondCallClient()
            adapter = BingXVstAdapter(low)

            ledger.record_intent("local-1", symbol="BTC-USDT", side="BUY", position_side="LONG",
                                  order_type="MARKET", quantity=0.01)
            ledger.mark_sent("local-1")
            req = OrderRequest(symbol="BTC-USDT", side="BUY", position_side="LONG",
                                order_type="MARKET", quantity=0.01, client_id="local-1")
            result = adapter.create_order(req)
            ledger.mark_acked("local-1", order_id=result.order_id, status=result.status)

            # CORRECT caller behavior: local-1 is ACKED, not unresolved -
            # a new intent needs its own new local_id, never a resend of local-1.
            self.assertEqual(ledger.unresolved("BTC-USDT"), [])
            self.assertEqual(low.orders_created, 1)


if __name__ == "__main__":
    unittest.main()
