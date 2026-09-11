"""Offline lifecycle and fault-injection tests for
bingx_execution/controller.py - the single-plan BingX execution state
machine wired to Coordinator/Ledger/preflight.

FakeExchange tracks a real net position amount per symbol (updated by
every fill, partial fill, cancel-with-race-fill), not just order status
strings - so a test can assert directly on "is the account actually
flat" the same way _finish_if_flat() itself checks, per this round's
explicit requirement that the fake track exposure consistently rather
than just phase labels.
"""
import os
import sqlite3
import tempfile
import unittest

from exchange_core.interface import AccountSnapshot, Capabilities, OrderResult, SymbolRules, TimestampedPrice, TimestampedQuote

from bingx_execution import coordinator as coordinator_mod, state
from bingx_execution.controller import Controller, Phase
from bingx_execution.strategy_bridge import BingxPlan


def _rules(**overrides):
    fields = dict(symbol="BTC-USDT", tick_size=0.01, step_size=0.001, min_qty=0.001,
                  min_notional=1.0, quote_asset="USDT", contract_type="PERPETUAL", tradable=True)
    fields.update(overrides)
    return SymbolRules(**fields)


class FakeExchange:
    """Duck-types the subset of BingXVstAdapter that Controller/Coordinator/
    preflight actually call. Tracks a real net position amount per symbol,
    updated consistently by every fill/cancel-with-race-fill - not just
    order status strings."""

    environment = "BINGX_VST"
    account_fingerprint = "acct-1"
    capabilities = Capabilities(hedge_mode=True)

    def __init__(self, *, clock=None):
        self._orders = {}
        self._next_id = 1
        self.create_order_raises = None
        self.cancel_unknown_once_for = None
        self._race_fill_on_next_cancel = {}
        self._position_amt = {}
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

    def set_foreign_position(self, symbol, amount=0.5):
        self._position_amt[symbol] = amount

    def set_unparseable_position(self, symbol):
        self._position_amt[symbol] = "not-a-number"

    def clear_position(self, symbol):
        self._position_amt.pop(symbol, None)

    def position_amount(self, symbol):
        amt = self._position_amt.get(symbol, 0.0)
        return amt if isinstance(amt, (int, float)) else None

    def fill(self, order_id, qty=None):
        row = self._orders[order_id]
        qty = row["quantity"] if qty is None else qty
        prior = row["filled_qty"]
        delta = qty - prior
        row["filled_qty"] = qty
        row["status"] = "FILLED" if qty >= row["quantity"] - 1e-9 else "PARTIALLY_FILLED"
        sign = 1.0 if row["side"] == "BUY" else -1.0
        current = self._position_amt.get(row["symbol"], 0.0)
        current = current if isinstance(current, (int, float)) else 0.0
        self._position_amt[row["symbol"]] = current + sign * delta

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
        for symbol, amt in self._position_amt.items():
            row = {"symbol": symbol}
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


class TestPartialFillImmediateProtection(unittest.TestCase):
    """Point 1 regression: a partial entry fill previously left the
    position unprotected until the entry either fully filled or expired -
    reproduced by filling 40% and ticking well before expires_ms, which
    on 034e04c stayed in ENTERING with no stop/target order at all."""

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
            # entry order itself is still open (not expired, not canceled) -
            # protection did not require it to be terminal.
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
            self.assertEqual(exchange.order_row(first_stop_order_id)["status"], "CANCELED")  # old, stale-sized order was canceled

    def test_resize_cancel_race_fill_is_not_silently_discarded(self):
        """The old, stale-sized protective order fills a small amount
        exactly during the cancel-to-resize race - must be reflected in
        the tracked exposure, never silently dropped."""
        with TempLedgerFile() as db:
            exchange = FakeExchange()
            controller = _controller(exchange, db.ledger)
            controller.start(_plan(expires_ms=1_000_000))
            exchange.fill("1", qty=0.02)
            result = controller.tick(now_ms=1000)
            first_stop_order_id = db.ledger.get(result["data"]["stop_local_id"])["order_id"]

            exchange.fill("1", qty=0.05)  # more of the entry filled -> triggers a resize
            exchange.schedule_race_fill_on_cancel(first_stop_order_id, 0.01)  # fills exactly as the cancel-to-resize call happens
            result = controller.tick(now_ms=1000)
            # a race-fill on the stop means the position was reduced by
            # that much already - tracked for observability, and the
            # exchange's own position amount (the ultimate authority)
            # reflects it directly.
            self.assertGreater(result["data"].get("stop_race_filled_qty", 0.0), 0.0)

    def test_resize_cancel_returning_unknown_blocks_progress(self):
        """The cancel-to-resize call itself times out (UNKNOWN) - must
        never blindly resend a new order while that outcome is unknown."""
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


class TestProtectiveLegTimeoutJournalConsistency(unittest.TestCase):
    """The exact bug report: stop submission times out (UNKNOWN, symbol
    locked) - target must NEVER be attempted in the same tick (which
    previously wrote target_local_id into the journal with no matching
    ledger row, crashing the NEXT tick with a KeyError-shaped failure)."""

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

            # further ticks must not crash and must not attempt target either,
            # while stop remains UNKNOWN.
            result = controller.tick(now_ms=1000)
            self.assertEqual(result["phase"], Phase.PROTECTING)
            self.assertIsNone(result["data"]["target_local_id"])

            # reconcile the stop (confirmed no order was ever created)
            coord = coordinator_mod.Coordinator(exchange, db.ledger, clock=lambda: 1000)
            self.assertEqual(coord.find_reconciliation_candidates(result["data"]["stop_local_id"]), [])
            coord.confirm_no_order_was_created(result["data"]["stop_local_id"], evidence="no matching open order found")

            result = controller.tick(now_ms=1000)
            self.assertEqual(result["phase"], Phase.PROTECTING)
            self.assertIsNotNone(result["data"]["target_local_id"])  # now attempted successfully
            self.assertEqual(result["data"]["stop_generation"], 2)  # a fresh stop attempt was also made


class TestDoneRequiresConfirmedFlatness(unittest.TestCase):
    """Point 2 regression: DONE was reachable whenever open_orders() came
    back empty, without ever checking the account's actual position."""

    def test_done_blocked_while_position_still_shows_nonzero(self):
        with TempLedgerFile() as db:
            exchange = FakeExchange()
            controller = _controller(exchange, db.ledger)
            controller.start(_plan())
            exchange.fill("1")
            controller.tick(now_ms=1000)  # -> PROTECTING
            exchange.fill("2")  # stop hits

            # Simulate a residual position the order bookkeeping alone
            # would miss (e.g. an untracked external adjustment) -
            # _finish_if_flat must independently re-check the account.
            exchange.set_foreign_position("BTC-USDT", amount=0.01)
            result = controller.tick(now_ms=1000)
            self.assertEqual(result["phase"], Phase.EXITING)  # NOT DONE - position not confirmed flat

            exchange.clear_position("BTC-USDT")
            result = controller.tick(now_ms=1000)
            self.assertEqual(result["phase"], Phase.DONE)

    def test_done_blocked_when_position_amount_unparseable(self):
        """Point 2's explicit requirement: absence/unparseability of data
        is not proof of flat."""
        with TempLedgerFile() as db:
            exchange = FakeExchange()
            controller = _controller(exchange, db.ledger)
            controller.start(_plan())
            exchange.fill("1")
            controller.tick(now_ms=1000)
            exchange.fill("2")
            exchange.set_unparseable_position("BTC-USDT")
            result = controller.tick(now_ms=1000)
            self.assertEqual(result["phase"], Phase.EXITING)  # never forced to DONE on unparseable data

    def test_done_accounts_for_race_fill_on_the_cancelled_other_leg(self):
        """The stop only PARTIALLY triggers (0.03 of the 0.05 protected),
        and the target races a fill for exactly the REMAINING 0.02 right
        as exit cleanup tries to cancel it - a realistic race (both legs
        protect the SAME position, so between them they can fill at most
        the protected quantity). DONE must only be reached once the
        account is ACTUALLY confirmed flat, accounting for that
        race-fill, not just because open_orders() went empty."""
        with TempLedgerFile() as db:
            exchange = FakeExchange()
            controller = _controller(exchange, db.ledger)
            controller.start(_plan())
            exchange.fill("1")
            controller.tick(now_ms=1000)  # -> PROTECTING, stop=2, target=3, both sized to 0.05
            exchange.fill("2", qty=0.03)  # stop partially triggers -> exit_reason STOP_HIT
            exchange.set_status("2", "FILLED")  # a triggered STOP_MARKET is a market order - settles at whatever it filled, terminal even if less than requested
            exchange.fill("3", qty=0.02)  # target races the REMAINING 0.02 right as it's being canceled
            result = controller.tick(now_ms=1000)
            self.assertAlmostEqual(exchange.position_amount("BTC-USDT"), 0.0, places=6)
            self.assertEqual(result["phase"], Phase.DONE)
            self.assertGreater(result["data"].get("target_race_filled_qty", 0.0), 0.0)


class TestHaltNeverAbandonsExposureAndCanResume(unittest.TestCase):
    """Point 3 regression: HALTED had no designed way to keep managing
    existing exposure - resume_from_halt() must reuse the SAME ledger/
    journal file (never a new one) and refuse until any unresolved
    intent is explicitly reconciled."""

    def _halt_with_unresolved_stop(self, db, exchange, controller):
        """A natural sequence that leaves BOTH an UNKNOWN ledger row AND
        the controller HALTED: the entry only partially fills (so
        entry_terminal stays False and _tick_protecting keeps re-polling
        it every tick), the stop submission times out (UNKNOWN) on the
        first protecting tick, and the entry's OWN re-poll query raises
        on the second tick - reached BEFORE _ensure_leg_sized's own
        short-circuit on the stop's UNKNOWN row, so the halt and the
        unresolved intent coexist exactly as a real crash-mid-recovery
        scenario would leave them."""
        controller.start(_plan(expires_ms=1_000_000))
        exchange.fill("1", qty=0.02)  # partial - entry_terminal stays False
        exchange.create_order_raises = TimeoutError("simulated stop timeout")
        result = controller.tick(now_ms=1000)  # -> PROTECTING, stop UNKNOWN
        self.assertEqual(result["phase"], Phase.PROTECTING)
        stop_local_id = result["data"]["stop_local_id"]
        self.assertEqual(db.ledger.get(stop_local_id)["lifecycle"], state.LIFECYCLE_UNKNOWN)

        original_query = exchange.query_order_by_id

        def raising_query(symbol, order_id):
            raise ValueError("simulated malformed response")
        exchange.query_order_by_id = raising_query
        result = controller.tick(now_ms=1000)  # entry re-poll (entry_terminal still False) raises -> HALTED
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
            self.assertEqual(resumed["phase"], Phase.PROTECTING)  # existing exposure picked back up, never abandoned
            self.assertAlmostEqual(resumed["data"]["cumulative_filled_qty"], 0.02)

            result = controller.tick(now_ms=1000)
            self.assertEqual(result["phase"], Phase.PROTECTING)
            self.assertEqual(result["data"]["stop_generation"], 2)  # a fresh stop attempt now succeeds
            self.assertIsNotNone(result["data"]["target_local_id"])  # target, never attempted before, now is too

            exchange.fill(db.ledger.get(result["data"]["stop_local_id"])["order_id"])
            result = controller.tick(now_ms=1000)
            self.assertEqual(result["phase"], Phase.DONE)

    def test_resume_when_not_halted_rejected(self):
        with TempLedgerFile() as db:
            exchange = FakeExchange()
            controller = _controller(exchange, db.ledger)
            with self.assertRaises(ValueError):
                controller.resume_from_halt()


class TestPreflightIntegration(unittest.TestCase):
    """Point 4 regression: start() previously trusted the caller's
    BingxPlan at face value - a LONG plan with stop above entry and
    target below entry, past its own expires_ms, still produced a BUY
    order outright."""

    def test_inverted_geometry_plan_rejected(self):
        with TempLedgerFile() as db:
            exchange = FakeExchange()
            controller = _controller(exchange, db.ledger)
            bad_plan = _plan(side="BUY", position_side="LONG", entry=100.0, stop=102.5, target=95.0)
            with self.assertRaises(Exception):
                controller.start(bad_plan)
            self.assertEqual(controller._read()["phase"], Phase.EMPTY)
            self.assertEqual(exchange._orders, {})  # no order was ever sent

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
            exchange._can_trade = None  # explicitly unverified - set_account() treats None as "leave unchanged"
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
            self.assertAlmostEqual(sent["quantity"], 0.05)  # rounded down to step_size
            self.assertAlmostEqual(sent["price"], 100.0)    # rounded to tick_size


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
    """Point 6's explicit requirement: a restart test must actually close
    and reopen the database, not just build a second Controller on the
    SAME still-open connection."""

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
            controller_a.tick(now_ms=1000)  # -> PROTECTING
            ledger_a.close()  # genuine close - simulates the process exiting

            ledger_b = _open_ledger(path)  # genuine reopen - a NEW connection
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

    def test_two_processes_racing_to_start_the_same_symbol_are_serialized(self):
        """Two Controllers on genuinely separate connections to the SAME
        ledger file, both trying to start() a plan for the same symbol at
        "the same time" - only one may actually record the entry intent."""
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
                # nothing was actually attempted - journal rolled back, no order sent
                self.assertEqual(controller_b._read()["phase"], Phase.EMPTY)
                self.assertEqual(exchange._orders, {})
            finally:
                coord_a._lock.release()

            controller_a.start(_plan())  # now free - must succeed
            self.assertEqual(controller_a._read()["phase"], Phase.ENTERING)
            ledger_a.close()
            ledger_b.close()
        finally:
            for suffix in ("", "-wal", "-shm"):
                p = path + suffix
                if os.path.exists(p):
                    os.remove(p)


if __name__ == "__main__":
    unittest.main()
