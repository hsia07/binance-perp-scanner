"""Offline lifecycle and fault-injection tests for
bingx_execution/controller.py - the single-plan BingX execution state
machine wired to Coordinator/Ledger/preflight/lock.

FakeExchange tracks position amounts PER (symbol, position_side) - BingX
hedge mode can hold independent LONG and SHORT records on one symbol
(third-round review, point 6), never netted into one scalar. Closing
fills are capped at the currently-open amount for that side: BingX's own
over-close behavior (filling a reduce-direction order beyond the
position that actually exists) is UNVERIFIED, so this fake refuses to
silently model either "caps at available" or "flips to the opposite
side" - a test that would need that behavior has a construction bug, not
a real scenario this fake should paper over.
"""
import os
import subprocess
import sys
import tempfile
import threading
import unittest

from exchange_core.interface import AccountSnapshot, Capabilities, OrderResult, SymbolRules, TimestampedPrice, TimestampedQuote

from bingx_execution import coordinator as coordinator_mod, state
from bingx_execution import lock as lock_mod
from bingx_execution.controller import Controller, Phase
from bingx_execution.strategy_bridge import BingxPlan

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _rules(**overrides):
    fields = dict(symbol="BTC-USDT", tick_size=0.01, step_size=0.001, min_qty=0.001,
                  min_notional=1.0, quote_asset="USDT", contract_type="PERPETUAL", tradable=True)
    fields.update(overrides)
    return SymbolRules(**fields)


class FakeExchange:
    """Duck-types the subset of BingXVstAdapter that Controller/Coordinator/
    preflight actually call."""

    environment = "BINGX_VST"
    account_fingerprint = "acct-1"
    capabilities = Capabilities(hedge_mode=True, isolated_margin=True)

    def __init__(self, *, clock=None):
        self._orders = {}
        self._next_id = 1
        self.create_order_raises = None
        self.cancel_unknown_once_for = None
        self._race_fill_on_next_cancel = {}
        self._position_amt = {}  # (symbol, position_side) -> amount (non-negative) or a deliberately-unparseable value
        self._can_trade = True
        self._hedge_mode = True
        self._equity = 1000.0
        self._available = 1000.0
        self._account_observed_ms = 1000
        self._rules = {}
        self._quotes = {}
        self._clock = clock or (lambda: 1000)

    def _new_id(self):
        oid = str(self._next_id)
        self._next_id += 1
        return oid

    # --- test control ---

    def set_rules(self, symbol, **overrides):
        self._rules[symbol] = _rules(symbol=symbol, **overrides)

    def set_quote(self, symbol, *, bid=100.0, ask=100.02, mark=100.01, observed_ms=None):
        self._quotes[symbol] = (bid, ask, mark, observed_ms if observed_ms is not None else self._clock())

    def set_account(self, *, equity=None, available=None, can_trade=None, hedge_mode=None, observed_ms=None):
        if equity is not None:
            self._equity = equity
        if available is not None:
            self._available = available
        if can_trade is not None:
            self._can_trade = can_trade
        if hedge_mode is not None:
            self._hedge_mode = hedge_mode
        if observed_ms is not None:
            self._account_observed_ms = observed_ms

    def set_foreign_position(self, symbol, position_side="LONG", amount=0.5):
        self._position_amt[(symbol, position_side)] = amount

    def set_unparseable_position(self, symbol, position_side="LONG"):
        self._position_amt[(symbol, position_side)] = "NaN"

    def clear_position(self, symbol, position_side="LONG"):
        self._position_amt.pop((symbol, position_side), None)

    def position_amount(self, symbol, position_side="LONG"):
        amt = self._position_amt.get((symbol, position_side), 0.0)
        return amt if isinstance(amt, (int, float)) else None

    def fill(self, order_id, qty=None):
        row = self._orders[order_id]
        qty = row["quantity"] if qty is None else qty
        prior = row["filled_qty"]
        delta = qty - prior
        row["filled_qty"] = qty
        row["status"] = "FILLED" if qty >= row["quantity"] - 1e-9 else "PARTIALLY_FILLED"
        position_side = row["positionSide"]
        key = (row["symbol"], position_side)
        current = self._position_amt.get(key, 0.0)
        current = current if isinstance(current, (int, float)) else 0.0
        is_opening = (row["side"] == "BUY" and position_side == "LONG") or (row["side"] == "SELL" and position_side == "SHORT")
        if is_opening:
            self._position_amt[key] = current + delta
        else:
            if delta > current + 1e-9:
                raise AssertionError(
                    f"test bug: attempted to close {delta} of {key} but only {current} is currently open - "
                    "BingX's over-close behavior is unverified, this fake refuses to model it; fix the test's fill amounts"
                )
            self._position_amt[key] = max(0.0, current - delta)

    def set_status(self, order_id, status):
        self._orders[order_id]["status"] = status

    def schedule_race_fill_on_cancel(self, order_id, qty):
        """Simulates a fill landing in the split second between a caller's
        last query and its cancel call: the fill is applied exactly when
        cancel_order_by_id() is invoked, not visible to any query before
        that."""
        self._race_fill_on_next_cancel[order_id] = qty

    def order_row(self, order_id):
        return self._orders[order_id]

    # --- adapter interface ---

    def create_order(self, request):
        if self.create_order_raises is not None:
            exc, self.create_order_raises = self.create_order_raises, None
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
        if self.cancel_unknown_once_for == order_id:
            self.cancel_unknown_once_for = None
            row = self._orders.get(order_id, {"filled_qty": 0.0})
            return OrderResult(order_id=order_id, client_id="", status="UNKNOWN", filled_qty=row["filled_qty"], avg_price=None, native={})
        if order_id in self._race_fill_on_next_cancel:
            qty = self._race_fill_on_next_cancel.pop(order_id)
            self.fill(order_id, qty=qty)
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
        positions = []
        for (symbol, position_side), amt in self._position_amt.items():
            row = {"symbol": symbol, "positionSide": position_side}
            if isinstance(amt, (int, float)):
                if abs(amt) > 1e-9:
                    row["positionAmt"] = str(amt)
                    positions.append(row)
            else:
                row["positionAmt"] = amt  # deliberately unparseable, for the "cannot confirm flat" tests
                positions.append(row)
        return AccountSnapshot(observed_ms=self._account_observed_ms, equity=self._equity, available=self._available,
                                can_trade=self._can_trade, hedge_mode=self._hedge_mode,
                                positions=tuple(positions), open_orders=())

    def best_bid_ask(self, symbol):
        bid, ask, mark, observed_ms = self._quotes.get(symbol, (100.0, 100.02, 100.01, self._clock()))
        return TimestampedQuote(observed_ms=observed_ms, bid=bid, ask=ask)

    def mark_price(self, symbol):
        bid, ask, mark, observed_ms = self._quotes.get(symbol, (100.0, 100.02, 100.01, self._clock()))
        return TimestampedPrice(observed_ms=observed_ms, price=mark)

    def symbol_rules(self, symbol):
        return self._rules.get(symbol, _rules(symbol=symbol))


def _open_ledger(path):
    return state.Ledger(path, code_fingerprint="fp-1", account_fingerprint="acct-1", environment="BINGX_VST")


class TempLedgerFile:
    def __enter__(self):
        fd, self.path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        os.remove(self.path)
        self.ledger = _open_ledger(self.path)
        return self

    def __exit__(self, *exc):
        try:
            self.ledger.close()
        except Exception:
            pass
        for suffix in ("", "-wal", "-shm"):
            p = self.path + suffix
            if os.path.exists(p):
                os.remove(p)


def _plan(**overrides):
    fields = dict(
        symbol="BTC-USDT", side="BUY", position_side="LONG", quantity=0.05,
        entry=100.0, stop=97.5, target=105.0, expires_ms=100_000,
        setup_id="setup-1", source_binance_symbol="BTCUSDT",
    )
    fields.update(overrides)
    return BingxPlan(**fields)


def _short_plan(**overrides):
    fields = dict(
        symbol="BTC-USDT", side="SELL", position_side="SHORT", quantity=0.05,
        entry=100.0, stop=102.5, target=95.0, expires_ms=100_000,
        setup_id="setup-short-1", source_binance_symbol="BTCUSDT",
    )
    fields.update(overrides)
    return BingxPlan(**fields)


def _controller(exchange, ledger, clock=None):
    clock = clock or (lambda: 1000)
    return Controller(exchange, ledger, clock=clock)


class TestHappyPathStopHit(unittest.TestCase):
    def test_full_lifecycle_entry_fill_protect_stop_hit_flat(self):
        with TempLedgerFile() as db:
            exchange = FakeExchange()
            controller = _controller(exchange, db.ledger)
            controller.start(_plan())
            self.assertEqual(db.ledger.get("entry-setup-1")["lifecycle"], state.LIFECYCLE_ACKED)

            result = controller.tick(now_ms=1000)
            self.assertEqual(result["phase"], Phase.ENTERING)

            exchange.fill("1")  # entry fills fully
            result = controller.tick(now_ms=1000)
            self.assertEqual(result["phase"], Phase.PROTECTING)
            self.assertAlmostEqual(exchange.position_amount("BTC-USDT"), 0.05)

            exchange.fill("2")  # stop order (order_id "2") triggers
            result = controller.tick(now_ms=1000)
            self.assertEqual(result["phase"], Phase.DONE)
            self.assertEqual(result["data"]["reason"], "STOP_HIT")
            self.assertEqual(exchange.order_row("3")["status"], "CANCELED")  # target canceled as cleanup
            self.assertAlmostEqual(exchange.position_amount("BTC-USDT"), 0.0)


class TestHappyPathTargetHit(unittest.TestCase):
    def test_full_lifecycle_target_hit_cancels_stop(self):
        with TempLedgerFile() as db:
            exchange = FakeExchange()
            controller = _controller(exchange, db.ledger)
            controller.start(_plan())
            exchange.fill("1")
            controller.tick(now_ms=1000)  # -> PROTECTING, places stop(2)/target(3)
            exchange.fill("3")
            result = controller.tick(now_ms=1000)
            self.assertEqual(result["phase"], Phase.DONE)
            self.assertEqual(result["data"]["reason"], "TARGET_HIT")
            self.assertEqual(exchange.order_row("2")["status"], "CANCELED")
            self.assertAlmostEqual(exchange.position_amount("BTC-USDT"), 0.0)


class TestHappyPathShortSide(unittest.TestCase):
    """Point 6's explicit requirement: the simulator (and the controller
    logic it exercises) must handle SHORT-side positions distinctly from
    LONG, not just mirror LONG-side coverage by assumption."""

    def test_full_lifecycle_short_stop_hit_flat(self):
        with TempLedgerFile() as db:
            exchange = FakeExchange()
            controller = _controller(exchange, db.ledger)
            controller.start(_short_plan())
            exchange.fill("1")  # SELL entry fills - opens a SHORT position
            result = controller.tick(now_ms=1000)
            self.assertEqual(result["phase"], Phase.PROTECTING)
            self.assertAlmostEqual(exchange.position_amount("BTC-USDT", "SHORT"), 0.05)
            self.assertAlmostEqual(exchange.position_amount("BTC-USDT", "LONG"), 0.0)

            exchange.fill("2")  # stop (a BUY, closing the SHORT) triggers
            result = controller.tick(now_ms=1000)
            self.assertEqual(result["phase"], Phase.DONE)
            self.assertAlmostEqual(exchange.position_amount("BTC-USDT", "SHORT"), 0.0)

    def test_unrelated_long_position_does_not_block_a_short_plan(self):
        """Hedge mode holds LONG and SHORT independently - an existing
        LONG position on the same symbol must not be confused with, or
        block, a plan specifically for the SHORT side."""
        with TempLedgerFile() as db:
            exchange = FakeExchange()
            exchange.set_foreign_position("BTC-USDT", position_side="LONG", amount=0.2)
            controller = _controller(exchange, db.ledger)
            controller.start(_short_plan())  # must not raise - the LONG row is not this plan's concern
            self.assertEqual(controller._read()["phase"], Phase.ENTERING)


class TestPartialFillImmediateProtection(unittest.TestCase):
    """Point 1 regression: a partial entry fill previously left the
    position unprotected until the entry either fully filled or expired -
    reproduced by filling 40% and ticking well before expires_ms, which
    on e01ef71 stayed in ENTERING with no stop/target order at all."""

    def test_partial_fill_protected_immediately_not_waiting_for_expiry_or_full_fill(self):
        with TempLedgerFile() as db:
            exchange = FakeExchange()
            controller = _controller(exchange, db.ledger)
            controller.start(_plan(expires_ms=1_000_000))  # far future - protection must not depend on expiry
            exchange.fill("1", qty=0.02)  # 40% of 0.05
            result = controller.tick(now_ms=1000)  # nowhere near expires_ms
            self.assertEqual(result["phase"], Phase.PROTECTING)
            self.assertAlmostEqual(result["data"]["cumulative_filled_qty"], 0.02)
            stop_order_id = db.ledger.get(result["data"]["stop_local_id"])["order_id"]
            target_order_id = db.ledger.get(result["data"]["target_local_id"])["order_id"]
            self.assertAlmostEqual(exchange.order_row(stop_order_id)["quantity"], 0.02)
            self.assertAlmostEqual(exchange.order_row(target_order_id)["quantity"], 0.02)
            self.assertEqual(exchange.order_row("1")["status"], "PARTIALLY_FILLED")

    def test_additional_fill_after_protection_resizes_it(self):
        with TempLedgerFile() as db:
            exchange = FakeExchange()
            controller = _controller(exchange, db.ledger)
            controller.start(_plan(expires_ms=1_000_000))
            exchange.fill("1", qty=0.02)
            result = controller.tick(now_ms=1000)
            first_stop_id = result["data"]["stop_local_id"]
            first_stop_order_id = db.ledger.get(first_stop_id)["order_id"]
            self.assertEqual(result["data"]["stop_generation"], 1)

            exchange.fill("1", qty=0.05)  # entry now fully filled
            result = controller.tick(now_ms=1000)
            self.assertEqual(result["phase"], Phase.PROTECTING)
            self.assertEqual(result["data"]["stop_generation"], 2)  # resized under a new generation
            self.assertNotEqual(result["data"]["stop_local_id"], first_stop_id)
            new_stop_order_id = db.ledger.get(result["data"]["stop_local_id"])["order_id"]
            self.assertNotEqual(new_stop_order_id, first_stop_order_id)
            self.assertAlmostEqual(exchange.order_row(new_stop_order_id)["quantity"], 0.05)
            self.assertEqual(exchange.order_row(first_stop_order_id)["status"], "CANCELED")

    def test_resize_nets_out_race_fill_not_the_full_raw_entry_amount(self):
        """Exact third-round repro (point 1): entry fills 0.02
        (protected), grows to 0.05 (triggering a resize), and a race-fill
        of 0.005 lands on the OLD stop during the cancel-to-resize - the
        real remaining exposure is 0.045, but the prior version sized the
        new stop/target to the raw 0.05 cumulative entry fill, ignoring
        the 0.005 already closed."""
        with TempLedgerFile() as db:
            exchange = FakeExchange()
            controller = _controller(exchange, db.ledger)
            controller.start(_plan(expires_ms=1_000_000))
            exchange.fill("1", qty=0.02)
            result = controller.tick(now_ms=1000)
            first_stop_order_id = db.ledger.get(result["data"]["stop_local_id"])["order_id"]

            exchange.fill("1", qty=0.05)
            exchange.schedule_race_fill_on_cancel(first_stop_order_id, 0.005)
            result = controller.tick(now_ms=1000)

            self.assertEqual(result["phase"], Phase.PROTECTING)
            self.assertAlmostEqual(result["data"]["stop_race_filled_qty"], 0.005)
            new_stop_order_id = db.ledger.get(result["data"]["stop_local_id"])["order_id"]
            new_target_order_id = db.ledger.get(result["data"]["target_local_id"])["order_id"]
            self.assertAlmostEqual(exchange.order_row(new_stop_order_id)["quantity"], 0.045)
            self.assertAlmostEqual(exchange.order_row(new_target_order_id)["quantity"], 0.045)
            self.assertAlmostEqual(exchange.position_amount("BTC-USDT"), 0.045)

    def test_resize_cancel_race_fill_is_not_silently_discarded(self):
        with TempLedgerFile() as db:
            exchange = FakeExchange()
            controller = _controller(exchange, db.ledger)
            controller.start(_plan(expires_ms=1_000_000))
            exchange.fill("1", qty=0.02)
            result = controller.tick(now_ms=1000)
            first_stop_order_id = db.ledger.get(result["data"]["stop_local_id"])["order_id"]

            exchange.fill("1", qty=0.05)
            exchange.schedule_race_fill_on_cancel(first_stop_order_id, 0.01)
            result = controller.tick(now_ms=1000)
            self.assertGreater(result["data"].get("stop_race_filled_qty", 0.0), 0.0)

    def test_resize_cancel_returning_unknown_blocks_progress(self):
        with TempLedgerFile() as db:
            exchange = FakeExchange()
            controller = _controller(exchange, db.ledger)
            controller.start(_plan(expires_ms=1_000_000))
            exchange.fill("1", qty=0.02)
            result = controller.tick(now_ms=1000)
            first_stop_order_id = db.ledger.get(result["data"]["stop_local_id"])["order_id"]

            exchange.fill("1", qty=0.05)
            exchange.cancel_unknown_once_for = first_stop_order_id
            result = controller.tick(now_ms=1000)
            self.assertEqual(result["phase"], Phase.PROTECTING)
            self.assertEqual(result["data"]["stop_generation"], 1)  # NOT resubmitted this tick
            order_types = [row["type"] for row in exchange._orders.values() if row["symbol"] == "BTC-USDT" and row["type"] == "STOP_MARKET"]
            self.assertEqual(len(order_types), 1)  # exactly one stop order exists - no duplicate resend

    def test_protection_gap_observable_when_resubmission_stalls(self):
        """Point 1's "must explicitly handle the protection gap"
        requirement: when a cancel-to-resize succeeds but the
        resubmission then stalls (UNKNOWN), the gap must be OBSERVABLE
        in the journal, not silently assumed instantaneous."""
        with TempLedgerFile() as db:
            exchange = FakeExchange()
            controller = _controller(exchange, db.ledger)
            controller.start(_plan(expires_ms=1_000_000))
            exchange.fill("1", qty=0.02)
            result = controller.tick(now_ms=1000)
            self.assertIsNone(result["data"]["stop_protection_gap_since_ms"])  # clean first placement

            exchange.fill("1", qty=0.05)  # triggers a resize
            exchange.create_order_raises = TimeoutError("simulated resubmit timeout")
            result = controller.tick(now_ms=5000)
            self.assertEqual(result["phase"], Phase.PROTECTING)
            self.assertEqual(result["data"]["stop_protection_gap_since_ms"], 5000)  # gap opened, not yet closed


class TestProtectiveLegTimeoutJournalConsistency(unittest.TestCase):
    def test_stop_timeout_does_not_write_inconsistent_target_journal_entry(self):
        with TempLedgerFile() as db:
            exchange = FakeExchange()
            controller = _controller(exchange, db.ledger)
            controller.start(_plan())
            exchange.fill("1")
            exchange.create_order_raises = TimeoutError("simulated stop timeout")
            result = controller.tick(now_ms=1000)
            self.assertEqual(result["phase"], Phase.PROTECTING)
            self.assertIsNotNone(result["data"]["stop_local_id"])
            self.assertIsNone(result["data"]["target_local_id"])  # never attempted this tick
            self.assertEqual(db.ledger.get(result["data"]["stop_local_id"])["lifecycle"], state.LIFECYCLE_UNKNOWN)

            result = controller.tick(now_ms=1000)
            self.assertEqual(result["phase"], Phase.PROTECTING)
            self.assertIsNone(result["data"]["target_local_id"])

            coord = coordinator_mod.Coordinator(exchange, db.ledger, clock=lambda: 1000)
            self.assertEqual(coord.find_reconciliation_candidates(result["data"]["stop_local_id"]), [])
            coord.confirm_no_order_was_created(result["data"]["stop_local_id"], evidence="no matching open order found")

            result = controller.tick(now_ms=1000)
            self.assertEqual(result["phase"], Phase.PROTECTING)
            self.assertIsNotNone(result["data"]["target_local_id"])
            self.assertEqual(result["data"]["stop_generation"], 2)


class TestDoneRequiresConfirmedFlatness(unittest.TestCase):
    def test_done_blocked_while_position_still_shows_nonzero(self):
        with TempLedgerFile() as db:
            exchange = FakeExchange()
            controller = _controller(exchange, db.ledger)
            controller.start(_plan())
            exchange.fill("1")
            controller.tick(now_ms=1000)
            exchange.fill("2")

            # Simulate a residual the order bookkeeping alone would miss
            # (e.g. an untracked external adjustment).
            exchange.set_foreign_position("BTC-USDT", amount=0.01)
            result = controller.tick(now_ms=1000)
            self.assertEqual(result["phase"], Phase.EXITING)  # NOT DONE - position not confirmed flat

            # Since e01ef71, EXITING actively submits a cleanup order for
            # the confirmed residual rather than passively waiting - DONE
            # is only reached once that order actually fills.
            cleanup_local_id = result["data"].get("cleanup_local_id")
            self.assertIsNotNone(cleanup_local_id)
            cleanup_order_id = db.ledger.get(cleanup_local_id)["order_id"]
            exchange.fill(cleanup_order_id)
            result = controller.tick(now_ms=1000)
            self.assertEqual(result["phase"], Phase.DONE)

    def test_done_blocked_when_position_amount_unparseable(self):
        with TempLedgerFile() as db:
            exchange = FakeExchange()
            controller = _controller(exchange, db.ledger)
            controller.start(_plan())
            exchange.fill("1")
            controller.tick(now_ms=1000)
            exchange.fill("2")
            exchange.set_unparseable_position("BTC-USDT")
            result = controller.tick(now_ms=1000)
            self.assertEqual(result["phase"], Phase.EXITING)

    def test_nan_position_amount_never_treated_as_flat(self):
        """Exact third-round repro (point 6): float("nan") parses
        WITHOUT raising in Python, so a bare try/except alone previously
        let a literal "NaN" position amount through - and every magnitude
        comparison against NaN is False, so `abs(nan) > tolerance` was
        ALSO False, meaning NaN was silently treated as "no exposure"."""
        with TempLedgerFile() as db:
            exchange = FakeExchange()
            controller = _controller(exchange, db.ledger)
            controller.start(_plan())
            exchange.fill("1")
            controller.tick(now_ms=1000)
            exchange.fill("2")
            exchange._position_amt[("BTC-USDT", "LONG")] = "NaN"
            result = controller.tick(now_ms=1000)
            self.assertEqual(result["phase"], Phase.EXITING)  # NOT DONE

    def test_done_accounts_for_race_fill_on_the_cancelled_other_leg(self):
        with TempLedgerFile() as db:
            exchange = FakeExchange()
            controller = _controller(exchange, db.ledger)
            controller.start(_plan())
            exchange.fill("1")
            controller.tick(now_ms=1000)
            exchange.fill("2", qty=0.03)
            exchange.set_status("2", "FILLED")
            exchange.fill("3", qty=0.02)
            result = controller.tick(now_ms=1000)
            self.assertAlmostEqual(exchange.position_amount("BTC-USDT"), 0.0, places=6)
            self.assertEqual(result["phase"], Phase.DONE)
            self.assertGreater(result["data"].get("target_race_filled_qty", 0.0), 0.0)

    def test_tolerance_derived_from_step_size_not_an_arbitrary_constant(self):
        """Point 6: flatness tolerance must come from the symbol's own
        verified step_size, never a fixed constant that could swallow a
        real, valid small position for a coarser-precision contract."""
        with TempLedgerFile() as db:
            exchange = FakeExchange()
            exchange.set_rules("BTC-USDT", step_size=0.01, min_qty=0.01, min_notional=1.0)  # coarser than the old 1e-9-style constant
            controller = _controller(exchange, db.ledger)
            controller.start(_plan(quantity=0.05))
            exchange.fill("1")
            controller.tick(now_ms=1000)
            exchange.fill("2")
            # A residual of 0.003 is well below half the symbol's own
            # step_size (0.005) - must be treated as flat-at-precision,
            # not force an unfillable (below min_qty) cleanup attempt.
            exchange.set_foreign_position("BTC-USDT", amount=0.003)
            result = controller.tick(now_ms=1000)
            self.assertEqual(result["phase"], Phase.DONE)


class TestExitingActivelyClosesResidualExposure(unittest.TestCase):
    """Point 2 regression: EXITING could get permanently stuck with real
    residual exposure and zero open orders. Exact repro: the target
    partially triggers (0.02 of 0.05), and the exchange then CANCELS the
    unfillable remainder (rather than continuing to try to fill it) -
    both legs end up terminal with 0.03 of real exposure and nothing
    trying to close it."""

    def test_exiting_submits_a_cleanup_order_for_the_confirmed_residual(self):
        with TempLedgerFile() as db:
            exchange = FakeExchange()
            controller = _controller(exchange, db.ledger)
            controller.start(_plan())
            exchange.fill("1")  # entry fully fills: 0.05
            controller.tick(now_ms=1000)  # -> PROTECTING, stop=2, target=3

            exchange.fill("3", qty=0.02)  # target partially triggers
            exchange.set_status("3", "CANCELED")  # exchange gives up on the remainder
            result = controller.tick(now_ms=1000)

            self.assertAlmostEqual(exchange.position_amount("BTC-USDT"), 0.03)
            self.assertEqual(result["phase"], Phase.EXITING)  # not yet flat
            self.assertEqual(exchange.order_row("2")["status"], "CANCELED")  # the other leg (stop) was also canceled

            cleanup_local_id = result["data"].get("cleanup_local_id")
            self.assertIsNotNone(cleanup_local_id)
            cleanup_order_id = db.ledger.get(cleanup_local_id)["order_id"]
            self.assertAlmostEqual(exchange.order_row(cleanup_order_id)["quantity"], 0.03)
            self.assertEqual(exchange.order_row(cleanup_order_id)["type"], "MARKET")
            self.assertEqual(exchange.order_row(cleanup_order_id)["positionSide"], "LONG")

            exchange.fill(cleanup_order_id)
            result = controller.tick(now_ms=1000)
            self.assertEqual(result["phase"], Phase.DONE)
            self.assertAlmostEqual(exchange.position_amount("BTC-USDT"), 0.0)

    def test_cleanup_order_below_min_qty_halts_for_manual_intervention(self):
        """A residual too small to construct a valid closing order for is
        a genuine dead end - must HALT (requiring a human), never loop
        silently forever."""
        with TempLedgerFile() as db:
            exchange = FakeExchange()
            # min_qty (0.04) sits BETWEEN the entry quantity (0.05, which
            # must still pass preflight) and the eventual residual (0.03,
            # which must NOT be constructible as a valid closing order).
            exchange.set_rules("BTC-USDT", step_size=0.001, min_qty=0.04, min_notional=0.01)
            controller = _controller(exchange, db.ledger)
            controller.start(_plan(quantity=0.05))
            exchange.fill("1")
            controller.tick(now_ms=1000)
            exchange.fill("3", qty=0.02)
            exchange.set_status("3", "CANCELED")
            result = controller.tick(now_ms=1000)
            self.assertEqual(result["phase"], Phase.HALTED)

    def test_cleanup_never_duplicated_across_repeated_ticks(self):
        with TempLedgerFile() as db:
            exchange = FakeExchange()
            controller = _controller(exchange, db.ledger)
            controller.start(_plan())
            exchange.fill("1")
            controller.tick(now_ms=1000)
            exchange.fill("3", qty=0.02)
            exchange.set_status("3", "CANCELED")
            controller.tick(now_ms=1000)
            controller.tick(now_ms=1000)
            controller.tick(now_ms=1000)
            market_orders = [row for row in exchange._orders.values() if row["type"] == "MARKET"]
            self.assertEqual(len(market_orders), 1)  # exactly one cleanup order, never duplicated


class TestHaltNeverAbandonsExposureAndCanResume(unittest.TestCase):
    def _halt_with_unresolved_stop(self, db, exchange, controller):
        controller.start(_plan(expires_ms=1_000_000))
        exchange.fill("1", qty=0.02)
        exchange.create_order_raises = TimeoutError("simulated stop timeout")
        result = controller.tick(now_ms=1000)
        self.assertEqual(result["phase"], Phase.PROTECTING)
        stop_local_id = result["data"]["stop_local_id"]
        self.assertEqual(db.ledger.get(stop_local_id)["lifecycle"], state.LIFECYCLE_UNKNOWN)

        original_query = exchange.query_order_by_id

        def raising_query(symbol, order_id):
            raise ValueError("simulated malformed response")
        exchange.query_order_by_id = raising_query
        result = controller.tick(now_ms=1000)
        self.assertEqual(result["phase"], Phase.HALTED)
        return stop_local_id, original_query

    def test_resume_refused_while_unresolved_intent_exists(self):
        with TempLedgerFile() as db:
            exchange = FakeExchange()
            controller = _controller(exchange, db.ledger)
            self._halt_with_unresolved_stop(db, exchange, controller)
            with self.assertRaises(ValueError):
                controller.resume_from_halt()

    def test_resume_reconciled_then_continues_to_done(self):
        with TempLedgerFile() as db:
            exchange = FakeExchange()
            controller = _controller(exchange, db.ledger)
            stop_local_id, original_query = self._halt_with_unresolved_stop(db, exchange, controller)

            exchange.query_order_by_id = original_query
            coord = coordinator_mod.Coordinator(exchange, db.ledger, clock=lambda: 1000)
            coord.confirm_no_order_was_created(stop_local_id, evidence="account audit found nothing")

            resumed = controller.resume_from_halt()
            self.assertEqual(resumed["phase"], Phase.PROTECTING)
            self.assertAlmostEqual(resumed["data"]["cumulative_filled_qty"], 0.02)

            result = controller.tick(now_ms=1000)
            self.assertEqual(result["phase"], Phase.PROTECTING)
            self.assertEqual(result["data"]["stop_generation"], 2)
            self.assertIsNotNone(result["data"]["target_local_id"])

            exchange.fill(db.ledger.get(result["data"]["stop_local_id"])["order_id"])
            result = controller.tick(now_ms=1000)
            self.assertEqual(result["phase"], Phase.DONE)

    def test_resume_when_not_halted_rejected(self):
        with TempLedgerFile() as db:
            exchange = FakeExchange()
            controller = _controller(exchange, db.ledger)
            with self.assertRaises(ValueError):
                controller.resume_from_halt()

    def test_halted_diagnostics_observable_without_resuming(self):
        """Point 2's explicit requirement: HALTED must not mean existing
        exposure goes unmonitored - halted_diagnostics() is callable
        WITHOUT resume_from_halt(), and reports the ledger/exchange state
        as it actually is."""
        with TempLedgerFile() as db:
            exchange = FakeExchange()
            controller = _controller(exchange, db.ledger)
            stop_local_id, _ = self._halt_with_unresolved_stop(db, exchange, controller)

            report = controller.halted_diagnostics()
            self.assertEqual(report["phase"], Phase.HALTED)
            self.assertEqual(report["symbol"], "BTC-USDT")
            self.assertIn(stop_local_id, report["unresolved_intents"])
            self.assertAlmostEqual(report["cumulative_filled_qty"], 0.02)
            # Calling this must not itself change anything.
            self.assertEqual(controller._read()["phase"], Phase.HALTED)

    def test_halted_diagnostics_callable_with_no_active_plan(self):
        with TempLedgerFile() as db:
            exchange = FakeExchange()
            controller = _controller(exchange, db.ledger)
            report = controller.halted_diagnostics()
            self.assertEqual(report["phase"], Phase.EMPTY)


class TestPreflightIntegration(unittest.TestCase):
    def test_inverted_geometry_plan_rejected(self):
        with TempLedgerFile() as db:
            exchange = FakeExchange()
            controller = _controller(exchange, db.ledger)
            bad_plan = _plan(side="BUY", position_side="LONG", entry=100.0, stop=102.5, target=95.0)
            with self.assertRaises(Exception):
                controller.start(bad_plan)
            self.assertEqual(controller._read()["phase"], Phase.EMPTY)
            self.assertEqual(exchange._orders, {})

    def test_expired_plan_rejected(self):
        with TempLedgerFile() as db:
            exchange = FakeExchange()
            controller = _controller(exchange, db.ledger, clock=lambda: 200_000)
            with self.assertRaises(Exception):
                controller.start(_plan(expires_ms=100_000))
            self.assertEqual(exchange._orders, {})

    def test_unconfirmed_trade_permission_rejected(self):
        with TempLedgerFile() as db:
            exchange = FakeExchange()
            exchange._can_trade = None
            controller = _controller(exchange, db.ledger)
            with self.assertRaises(Exception):
                controller.start(_plan())
            self.assertEqual(exchange._orders, {})

    def test_quantity_and_price_are_quantized_before_the_real_send(self):
        with TempLedgerFile() as db:
            exchange = FakeExchange()
            exchange.set_rules("BTC-USDT", tick_size=1.0, step_size=0.01, min_qty=0.01, min_notional=1.0)
            controller = _controller(exchange, db.ledger)
            controller.start(_plan(quantity=0.0567, entry=100.23))
            sent = exchange.order_row("1")
            self.assertAlmostEqual(sent["quantity"], 0.05)
            self.assertAlmostEqual(sent["price"], 100.0)

    def test_extreme_notional_relative_to_tiny_equity_rejected(self):
        """Exact third-round repro (point 3): equity=1, available=1, a
        perfectly valid-direction plan with quantity=1000/entry=100 (a
        $100,000 notional order) previously passed every check - nothing
        enforced an upper bound on order size at all."""
        with TempLedgerFile() as db:
            exchange = FakeExchange()
            exchange.set_account(equity=1.0, available=1.0)
            exchange.set_rules("BTC-USDT", step_size=0.001, min_qty=0.001, min_notional=0.01)
            controller = _controller(exchange, db.ledger)
            with self.assertRaises(Exception):
                controller.start(_plan(quantity=1000.0, entry=100.0, stop=97.5, target=105.0))
            self.assertEqual(exchange._orders, {})

    def test_isolated_margin_not_confirmed_rejected(self):
        with TempLedgerFile() as db:
            exchange = FakeExchange()
            exchange.capabilities = Capabilities(hedge_mode=True, isolated_margin=False)
            controller = _controller(exchange, db.ledger)
            with self.assertRaises(Exception):
                controller.start(_plan())
            self.assertEqual(exchange._orders, {})


class TestRealAdapterUnverifiedCapabilitiesStillBlockPreflight(unittest.TestCase):
    """Explicit instruction: the REAL adapter currently reports
    can_trade=None and hedge_mode=None (never verified) - preflight must
    keep refusing on that basis, and this must never be "fixed" by
    hardcoding True just to make things run. This test exercises the
    REAL BingXVstAdapter (with a fake low-level client, no network) to
    prove the actual production code path, not just FakeExchange's own
    test double, refuses."""

    def test_real_adapter_with_unverified_capabilities_blocks_start(self):
        from bingx_execution.adapter import BingXVstAdapter

        class FakeLowLevelClient:
            environment = "BINGX_VST"
            account_fingerprint = "acct-1"

            def __getattr__(self, name):
                if name == "clock":
                    return lambda: 1000  # BingXVstAdapter._now_ms() calls self._client.clock()
                def method(*args, **kwargs):
                    if name == "balance":
                        return {"data": {"balance": {"equity": "1000", "availableMargin": "1000"}}}
                    if name == "positions":
                        return {"data": []}
                    if name == "open_orders":
                        return {"data": []}
                    if name == "server_time_ms":
                        return 1000
                    if name == "contracts":
                        return {"data": [{
                            "symbol": "BTC-USDT", "tickSize": "0.01", "stepSize": "0.001",
                            "minQty": "0.001", "minNotional": "1.0", "quoteCoin": "USDT",
                            "contractType": "PERPETUAL", "status": "TRADING",
                        }]}
                    if name == "premium_index":
                        return {"data": {"markPrice": "100.0"}}
                    if name == "book_ticker":
                        return {"data": {"bidPrice": "99.99", "askPrice": "100.01"}}
                    raise AssertionError(f"unexpected call: {name}")
                return method

        adapter = BingXVstAdapter(FakeLowLevelClient())
        with TempLedgerFile() as db:
            controller = _controller(adapter, db.ledger)
            with self.assertRaises(Exception) as ctx:
                controller.start(_plan())
            # must be refused specifically on unconfirmed trade permission
            # (can_trade=None from the real adapter - see adapter.py),
            # never on some unrelated failure.
            self.assertIn("TRADE_PERMISSION_NOT_CONFIRMED", repr(ctx.exception))
            self.assertEqual(controller._read()["phase"], Phase.EMPTY)


class TestEntryRejected(unittest.TestCase):
    def test_entry_found_rejected_on_query_ends_done_with_no_fill(self):
        with TempLedgerFile() as db:
            exchange = FakeExchange()
            controller = _controller(exchange, db.ledger)
            controller.start(_plan())
            exchange.set_status("1", "REJECTED")
            result = controller.tick(now_ms=1000)
            self.assertEqual(result["phase"], Phase.DONE)
            self.assertEqual(result["data"]["reason"], "ENTRY_CLOSED_NO_FILL")

    def test_immediate_submission_rejection_ends_done(self):
        with TempLedgerFile() as db:
            exchange = FakeExchange()
            controller = _controller(exchange, db.ledger)
            original_create_order = exchange.create_order

            def rejecting_create_order(request):
                result = original_create_order(request)
                exchange._orders[result.order_id]["status"] = "REJECTED"
                return OrderResult(order_id=result.order_id, client_id=result.client_id, status="REJECTED",
                                    filled_qty=0.0, avg_price=None, native=result.native)
            exchange.create_order = rejecting_create_order

            controller.start(_plan())
            self.assertEqual(db.ledger.get("entry-setup-1")["lifecycle"], state.LIFECYCLE_REJECTED)
            result = controller.tick(now_ms=1000)
            self.assertEqual(result["phase"], Phase.DONE)
            self.assertEqual(result["data"]["reason"], "ENTRY_REJECTED")


class TestUnknownPositionFaultInjection(unittest.TestCase):
    def test_start_refuses_when_open_orders_already_exist(self):
        with TempLedgerFile() as db:
            exchange = FakeExchange()
            controller = _controller(exchange, db.ledger)
            exchange._orders["999"] = {"order_id": "999", "symbol": "BTC-USDT", "side": "SELL",
                                        "positionSide": "SHORT", "type": "LIMIT", "quantity": 1.0,
                                        "filled_qty": 0.0, "status": "NEW", "stop_price": None, "price": 50.0,
                                        "origQty": "1.0"}
            with self.assertRaises(ValueError):
                controller.start(_plan())
            self.assertEqual(controller._read()["phase"], Phase.EMPTY)

    def test_start_refuses_when_existing_position_row_present(self):
        with TempLedgerFile() as db:
            exchange = FakeExchange()
            exchange.set_foreign_position("BTC-USDT")
            controller = _controller(exchange, db.ledger)
            with self.assertRaises(ValueError):
                controller.start(_plan())
            self.assertEqual(controller._read()["phase"], Phase.EMPTY)


class TestPrecisionErrorFaultInjection(unittest.TestCase):
    def test_halted_on_unexpected_exception_never_silently_continues(self):
        with TempLedgerFile() as db:
            exchange = FakeExchange()
            controller = _controller(exchange, db.ledger)
            controller.start(_plan())

            def raising_query(symbol, order_id):
                raise ValueError("simulated malformed response")
            exchange.query_order_by_id = raising_query

            result = controller.tick(now_ms=1000)
            self.assertEqual(result["phase"], Phase.HALTED)
            self.assertEqual(result["data"]["halt_reason"], "ValueError")

            result2 = controller.tick(now_ms=2000)
            self.assertEqual(result2["phase"], Phase.HALTED)


class TestDuplicateEventFaultInjection(unittest.TestCase):
    def test_ticking_repeatedly_never_places_duplicate_protective_orders(self):
        with TempLedgerFile() as db:
            exchange = FakeExchange()
            controller = _controller(exchange, db.ledger)
            controller.start(_plan())
            exchange.fill("1")
            controller.tick(now_ms=1000)
            controller.tick(now_ms=1000)
            controller.tick(now_ms=1000)
            order_types = sorted(row["type"] for row in exchange._orders.values())
            self.assertEqual(order_types, ["LIMIT", "STOP_MARKET", "TAKE_PROFIT_MARKET"])


class TestRestartWithRealCloseAndReopen(unittest.TestCase):
    def test_real_close_and_reopen_resumes_protecting_and_reaches_done(self):
        fd, path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        os.remove(path)
        try:
            ledger_a = _open_ledger(path)
            exchange = FakeExchange()
            controller_a = _controller(exchange, ledger_a)
            controller_a.start(_plan())
            exchange.fill("1")
            controller_a.tick(now_ms=1000)
            ledger_a.close()

            ledger_b = _open_ledger(path)
            controller_b = _controller(exchange, ledger_b)
            resumed = controller_b._read()
            self.assertEqual(resumed["phase"], Phase.PROTECTING)
            self.assertEqual(resumed["data"]["stop_local_id"], "stop-entry-setup-1-g1")

            exchange.fill(ledger_b.get(resumed["data"]["stop_local_id"])["order_id"])
            result = controller_b.tick(now_ms=1000)
            self.assertEqual(result["phase"], Phase.DONE)
            ledger_b.close()
        finally:
            for suffix in ("", "-wal", "-shm"):
                p = path + suffix
                if os.path.exists(p):
                    os.remove(p)


class TestControllerLockCoversFullSequence(unittest.TestCase):
    """Point 4's exact repro: the first start() passed its EMPTY/existing-
    order checks, then WHILE it was inside preflight's account/market
    fetches (before ever reaching Coordinator.submit()), a second start()
    interleaved and completed - both ended up ACKED, with the single-row
    journal silently keeping only the last writer's plan. Uses a REAL
    background thread (not just sequential mocking) so the interleaving
    is genuine, not simulated."""

    def test_second_start_blocked_while_first_is_mid_preflight(self):
        """sqlite3 connections default to check_same_thread=True, so
        ledger_a (and everything built on it) is created and used
        ENTIRELY inside thread_a - a connection touched from a different
        thread than the one that created it raises on its own. Final
        state is verified afterward via a fresh connection from the main
        thread, once thread_a has finished and closed its own."""
        fd, path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        os.remove(path)
        try:
            exchange = FakeExchange()

            reached = threading.Event()
            release = threading.Event()
            original_symbol_rules = exchange.symbol_rules

            def paused_symbol_rules(symbol):
                reached.set()
                release.wait(timeout=5)
                return original_symbol_rules(symbol)
            exchange.symbol_rules = paused_symbol_rules

            errors = []

            def run_a():
                try:
                    ledger_a = _open_ledger(path)
                    controller_a = _controller(exchange, ledger_a)
                    controller_a.start(_plan())
                    ledger_a.close()
                except Exception as exc:  # pragma: no cover - surfaced via `errors`
                    errors.append(exc)

            thread_a = threading.Thread(target=run_a)
            thread_a.start()
            self.assertTrue(reached.wait(timeout=5), "controller_a never reached its (locked) preflight window")

            # controller_a is now INSIDE its start() call, holding the
            # execution lock, mid-preflight - a second start() must be
            # refused immediately, not allowed to interleave.
            ledger_b = _open_ledger(path)
            controller_b = _controller(exchange, ledger_b)
            with self.assertRaises(Exception):
                controller_b.start(_plan())
            self.assertEqual(controller_b._read()["phase"], Phase.EMPTY)
            ledger_b.close()

            release.set()
            thread_a.join(timeout=5)
            self.assertEqual(errors, [])

            ledger_check = _open_ledger(path)
            from bingx_execution.journal import ControllerJournal
            final_journal = ControllerJournal(ledger_check.connection)
            final_state = final_journal.read()
            self.assertEqual(final_state["phase"], Phase.ENTERING)
            self.assertEqual(final_state["data"]["entry_local_id"], "entry-setup-1")
            self.assertEqual(ledger_check.get("entry-setup-1")["lifecycle"], state.LIFECYCLE_ACKED)
            ledger_check.close()
        finally:
            for suffix in ("", "-wal", "-shm"):
                p = path + suffix
                if os.path.exists(p):
                    os.remove(p)

    def test_two_processes_racing_to_start_the_same_symbol_are_serialized(self):
        fd, path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        os.remove(path)
        try:
            ledger_a = _open_ledger(path)
            ledger_b = _open_ledger(path)
            exchange = FakeExchange()
            controller_a = _controller(exchange, ledger_a)
            controller_b = _controller(exchange, ledger_b)

            coord_a = coordinator_mod.Coordinator(exchange, ledger_a, clock=lambda: 1000)
            coord_a._lock.acquire()
            try:
                with self.assertRaises(RuntimeError):
                    controller_b.start(_plan())
                self.assertEqual(controller_b._read()["phase"], Phase.EMPTY)
                self.assertEqual(exchange._orders, {})
            finally:
                coord_a._lock.release()

            controller_a.start(_plan())
            self.assertEqual(controller_a._read()["phase"], Phase.ENTERING)
            ledger_a.close()
            ledger_b.close()
        finally:
            for suffix in ("", "-wal", "-shm"):
                p = path + suffix
                if os.path.exists(p):
                    os.remove(p)


def _run_crash_injection_subprocess(db_path: str, boundary: str) -> str:
    """Spawns a genuinely separate OS process that starts a plan and
    "crashes" (process exit, no cleanup) at one of several persistence
    boundaries around submit() - proving the NEXT process to open the
    same ledger file can always recover safely (SENT stuck forever is
    caught by unresolved(); an outcome recorded before the crash is
    exactly what tick() would see; nothing is ever silently resent)."""
    script = f"""
import sys
sys.path.insert(0, {_REPO_ROOT!r})
from bingx_execution import state
from bingx_execution.coordinator import Coordinator
from exchange_core.interface import OrderRequest, OrderResult

class CrashExchange:
    environment = "BINGX_VST"
    account_fingerprint = "acct-1"
    def create_order(self, request):
        if {boundary!r} == "before_network_call":
            raise SystemExit(1)  # crash before create_order() ever runs
        result = OrderResult(order_id="999", client_id=request.client_id, status="NEW", filled_qty=0.0, avg_price=None, native={{}})
        if {boundary!r} == "after_network_call_before_persist":
            import os
            os._exit(1)  # the exchange "already responded" but the process dies before mark_acked() runs
        return result

ledger = state.Ledger({db_path!r}, code_fingerprint="fp-1", account_fingerprint="acct-1", environment="BINGX_VST")
coord = Coordinator(CrashExchange(), ledger, clock=lambda: 1000)
req = OrderRequest(symbol="BTC-USDT", side="BUY", position_side="LONG", order_type="LIMIT",
                    quantity=0.01, client_id="entry-crash-1", price=100.0)
try:
    coord.submit(req)
except SystemExit:
    raise
except Exception:
    pass
print("SUBMIT_RETURNED")
"""
    result = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=30, cwd=_REPO_ROOT)
    return result.stdout.strip()


class TestCrashInjectionAtPersistenceBoundaries(unittest.TestCase):
    """Real, separate-process crash injection (not just an in-process
    exception) at the two persistence boundaries around a network call:
    before it's ever attempted, and after the exchange responded but
    before the outcome could be persisted."""

    def test_crash_before_network_call_leaves_a_recoverable_sent_row(self):
        fd, path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        os.remove(path)
        try:
            _run_crash_injection_subprocess(path, "before_network_call")
            ledger = _open_ledger(path)
            row = ledger.get("entry-crash-1")
            self.assertIsNotNone(row)
            self.assertEqual(row["lifecycle"], state.LIFECYCLE_SENT)  # stuck exactly where the crash happened

            exchange = FakeExchange()
            coord = coordinator_mod.Coordinator(exchange, ledger, clock=lambda: 1000)
            coord.recover_stale_sent("entry-crash-1", note="recovered after simulated crash")
            self.assertEqual(ledger.get("entry-crash-1")["lifecycle"], state.LIFECYCLE_UNKNOWN)
            ledger.close()
        finally:
            for suffix in ("", "-wal", "-shm"):
                p = path + suffix
                if os.path.exists(p):
                    os.remove(p)

    def test_crash_after_exchange_response_before_persist_is_recoverable_via_candidates(self):
        """"The exchange actually created the order, the process just
        crashed before recording it" - recovery must find it via the
        normal evidence-based candidate path, never assume/guess."""
        fd, path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        os.remove(path)
        try:
            _run_crash_injection_subprocess(path, "after_network_call_before_persist")
            ledger = _open_ledger(path)
            row = ledger.get("entry-crash-1")
            self.assertEqual(row["lifecycle"], state.LIFECYCLE_SENT)

            exchange = FakeExchange()
            # Simulate that the order really is sitting on the exchange
            # (matching what CrashExchange "sent" before dying).
            exchange._orders["999"] = {
                "order_id": "999", "symbol": "BTC-USDT", "side": "BUY", "positionSide": "LONG",
                "type": "LIMIT", "quantity": 0.01, "filled_qty": 0.0, "status": "NEW",
                "stop_price": None, "price": 100.0, "origQty": "0.01",
            }
            # The crashed subprocess's own execution-lock row still shows
            # heartbeat_ms=1000 (never released) - recovery must use a
            # clock reading far enough past stale_after_ms to correctly
            # treat that dead holder's lock as reclaimable.
            coord = coordinator_mod.Coordinator(exchange, ledger, clock=lambda: 1000 + 30_001)
            coord.recover_stale_sent("entry-crash-1", note="recovered after simulated crash")
            candidates = coord.find_reconciliation_candidates("entry-crash-1")
            self.assertEqual([c.order_id for c in candidates], ["999"])
            coord.confirm_ownership("entry-crash-1", "999", evidence="matched by type/price/qty against the real open order")
            self.assertEqual(ledger.get("entry-crash-1")["order_id"], "999")
            ledger.close()
        finally:
            for suffix in ("", "-wal", "-shm"):
                p = path + suffix
                if os.path.exists(p):
                    os.remove(p)


if __name__ == "__main__":
    unittest.main()
