"""Single-plan, single-symbol BingX execution controller.

Scope, deliberately narrower than execution_lab/controller.py's Binance
equivalent: BingX has no evidenced closePosition-algo / reduceOnly
mechanism (see bingx_execution/adapter.py's BINGX_VST_CAPABILITIES -
reduce_only_flag and close_position_flag are both False), so protection
here is two ordinary STOP_MARKET/TAKE_PROFIT_MARKET orders on the
position's own positionSide, sized to the observed filled quantity -
never assumed atomic, always independently confirmed by query.

Lifecycle: EMPTY -> ENTERING -> PROTECTING -> EXITING -> DONE, with
HALTED as an absorbing state any unexpected exception lands in. HALTED
does NOT mean existing exposure is abandoned - see resume_from_halt().

Independent review (a second round, against commit 034e04c) found and
this file now fixes:
  1. A partial entry fill left the position unprotected until the ENTIRE
     entry either fully filled or expired. _tick_entering now protects
     on ANY fill immediately, and _tick_protecting keeps re-polling the
     entry order (if not yet terminal) and resizing protection (cancel +
     replace under a fresh generation id) as more of it fills - handling
     the cancel/resize race explicitly rather than assuming it away.
  2. DONE was reachable whenever open_orders() came back empty, without
     ever checking the account's actual POSITION for this symbol -
     _finish_if_flat() now always re-confirms via a fresh
     account_snapshot(), and treats an unparseable/missing position
     amount as "not confirmed flat", never as zero.
  3. A HALTED controller had no designed way to keep managing existing
     exposure short of abandoning it - resume_from_halt() re-derives the
     correct phase from the ledger's actual current state (never
     assumed from the halted snapshot) and requires any unresolved
     ledger intent to be reconciled first; it reuses the SAME ledger/
     journal file, never a new one.
  4. Protective-leg (re)submission is deterministic and journal/ledger-
     consistent: a role's local_id is only ever written to the journal
     AFTER ledger.get() confirms the row exists, and the stop leg is
     fully resolved (or explicitly blocked) before the target leg is
     ever attempted in the same tick - closing the exact race an
     earlier review round found (stop times out -> symbol locked ->
     target's journal entry got written anyway with no matching ledger
     row -> next tick crashed reading it).
  5. start() now runs its own mandatory preflight (see preflight.py)
     rather than trusting the caller's BingxPlan at face value, and uses
     an injectable `clock` (never a stale pre-fetch timestamp) for every
     time-sensitive decision.

Default-refuse boundary (this milestone's explicit authorization limit):
start() refuses outright if the account already has ANY open order, or
any position row for the target symbol whose amount cannot be confirmed
as exactly zero - this controller never adopts existing manual positions
or unknown orders, and never auto-cancels or auto-closes them.
"""
import time
from typing import Optional

from exchange_core.interface import OrderRequest

from . import preflight, state
from .coordinator import Coordinator
from .journal import ControllerJournal


class Phase:
    EMPTY = "EMPTY"
    ENTERING = "ENTERING"
    PROTECTING = "PROTECTING"
    EXITING = "EXITING"
    DONE = "DONE"
    HALTED = "HALTED"


def _default_clock() -> int:
    return int(time.time() * 1000)


def _position_amount(row: dict) -> Optional[float]:
    """Defensive: BingX's positions() row shape is not fully verified -
    only "symbol" is cited as evidenced (see client.py's docstring).
    Probes a few plausible amount field names and returns None (never a
    guessed value) if none parse - callers MUST treat None as "cannot
    confirm zero", never as zero itself (point 2's explicit requirement:
    absence/unparseability of data is not proof of flat)."""
    for key in ("positionAmt", "positionAmount", "quantity", "positionSize"):
        if key in row:
            try:
                return float(row[key])
            except (TypeError, ValueError):
                return None
    return None


def _has_unconfirmed_or_nonzero_exposure(rows, symbol) -> bool:
    for row in rows:
        if not isinstance(row, dict) or row.get("symbol") != symbol:
            continue
        amount = _position_amount(row)
        if amount is None or abs(amount) > 1e-9:
            return True
    return False


class Controller:
    def __init__(self, adapter, ledger: "state.Ledger", coordinator: Optional[Coordinator] = None, *, clock=None):
        self._adapter = adapter
        self._ledger = ledger
        self._clock = clock or _default_clock
        self._coordinator = coordinator or Coordinator(adapter, ledger, clock=self._clock)
        self._journal = ControllerJournal(ledger.connection)

    def _read(self):
        return self._journal.read()

    def _save(self, phase, data):
        self._journal.save(phase, data)
        return {"phase": phase, "data": data}

    # --- start / resume ---

    def start(self, plan) -> dict:
        """`plan` is a bingx_execution.strategy_bridge.BingxPlan (or
        anything with the same fields). NOT trusted at face value - see
        preflight.validate_plan_before_submission(), which independently
        re-derives and re-validates everything from fresh BingX data
        right here, regardless of what the caller already checked."""
        current = self._read()
        if current["phase"] != Phase.EMPTY:
            raise ValueError(f"controller already has an active plan (phase={current['phase']!r}); finish or clear it first")

        existing_orders = self._adapter.open_orders(plan.symbol)
        if existing_orders:
            raise ValueError(
                f"{plan.symbol} already has {len(existing_orders)} open order(s) - "
                "refusing to start a new plan; this controller never adopts existing orders"
            )
        snapshot = self._adapter.account_snapshot()
        if _has_unconfirmed_or_nonzero_exposure(snapshot.positions, plan.symbol):
            raise ValueError(f"{plan.symbol} already has an existing or unconfirmed position - refusing to take it over")

        validated_plan = preflight.validate_plan_before_submission(plan, adapter=self._adapter, clock=self._clock)

        # Re-checked with the freshest possible clock reading, right
        # before the actual send - preflight already checked expiry
        # earlier in its own sequence, but real time elapses during its
        # network calls too.
        now_ms = self._clock()
        if now_ms >= validated_plan.expires_ms:
            raise preflight.PlanRejected("SIGNAL_EXPIRED_BEFORE_SUBMIT", {"now_ms": now_ms, "expires_ms": validated_plan.expires_ms})

        entry_local_id = f"entry-{validated_plan.setup_id}"
        data = {
            "symbol": validated_plan.symbol,
            "side": validated_plan.side,
            "position_side": validated_plan.position_side,
            "close_side": "SELL" if validated_plan.side == "BUY" else "BUY",
            "quantity": validated_plan.quantity,
            "entry_price": validated_plan.entry,
            "stop_price": validated_plan.stop,
            "target_price": validated_plan.target,
            "expires_ms": validated_plan.expires_ms,
            "entry_local_id": entry_local_id,
            "entry_terminal": False,
            "cumulative_filled_qty": 0.0,
            "stop_local_id": None, "stop_generation": 0,
            "target_local_id": None, "target_generation": 0,
        }
        self._save(Phase.ENTERING, data)
        req = OrderRequest(
            symbol=validated_plan.symbol, side=validated_plan.side, position_side=validated_plan.position_side,
            order_type="LIMIT", quantity=validated_plan.quantity, client_id=entry_local_id,
            price=validated_plan.entry, time_in_force="GTC",
        )
        try:
            self._coordinator.submit(req)
        except Exception:
            # Coordinator either (a) actually attempted the network call
            # and recorded UNKNOWN/REJECTED before this could raise - the
            # ledger row now exists, tick() reads it back on the next
            # call; or (b) never got that far at all (e.g. the execution
            # lock was held by another live process - see coordinator.py)
            # in which case NO ledger row exists. The check below tells
            # these apart.
            pass
        if self._ledger.get(entry_local_id) is None:
            # Case (b): nothing was ever actually attempted - rolling
            # back to EMPTY rather than leaving the journal claiming an
            # entry is in flight when it never was.
            self._save(Phase.EMPTY, {})
            raise RuntimeError(
                f"could not submit entry order for {entry_local_id!r} - the execution/symbol lock was "
                "unavailable before any network call was attempted; the plan was never started, retry"
            )
        return self._read()

    def resume_from_halt(self) -> dict:
        """Explicit, deliberate recovery from HALTED - tick() itself never
        leaves HALTED on its own. Refuses if any ledger intent for this
        symbol is still unresolved (a human must reconcile those first via
        Coordinator.find_reconciliation_candidates()/confirm_ownership()
        or confirm_no_order_was_created()). Re-derives the phase to
        resume into from the ledger's ACTUAL current state - never from
        trusting the halted journal snapshot at face value - and reuses
        this SAME ledger/journal file; it never opens or creates a new
        one. Existing exposure is picked back up, never abandoned."""
        current = self._read()
        if current["phase"] != Phase.HALTED:
            raise ValueError(f"resume_from_halt called but phase is {current['phase']!r}, not HALTED")
        data = {k: v for k, v in current["data"].items() if k not in ("halt_reason", "halt_detail")}
        symbol = data["symbol"]
        unresolved = self._ledger.unresolved(symbol)
        if unresolved:
            raise ValueError(
                f"cannot resume: {symbol} still has unresolved intent(s) {unresolved} - reconcile each one "
                "first (Coordinator.find_reconciliation_candidates()/confirm_ownership() or "
                "confirm_no_order_was_created()), then call resume_from_halt() again"
            )
        entry_row = self._ledger.get(data["entry_local_id"])
        if entry_row is not None and entry_row.get("order_id") is not None:
            order = self._adapter.query_order_by_id(symbol, entry_row["order_id"])
            if order is not None and order.filled_qty > data.get("cumulative_filled_qty", 0.0):
                data = {**data, "cumulative_filled_qty": order.filled_qty}
        if data.get("cumulative_filled_qty", 0.0) > 0:
            return self._save(Phase.PROTECTING, data)
        return self._save(Phase.ENTERING, data)

    # --- tick ---

    def tick(self, *, now_ms: int) -> dict:
        current = self._read()
        phase, data = current["phase"], current["data"]
        if phase in (Phase.EMPTY, Phase.DONE, Phase.HALTED):
            return current
        try:
            if phase == Phase.ENTERING:
                return self._tick_entering(data, now_ms)
            if phase == Phase.PROTECTING:
                return self._tick_protecting(data, now_ms)
            if phase == Phase.EXITING:
                return self._tick_exiting(data, now_ms)
            raise ValueError(f"unknown phase: {phase!r}")
        except Exception as exc:
            return self._save(Phase.HALTED, {**data, "halt_reason": type(exc).__name__, "halt_detail": str(exc)})

    # --- ENTERING ---

    def _tick_entering(self, data, now_ms):
        entry_row = self._ledger.get(data["entry_local_id"])
        if entry_row is None:
            raise RuntimeError("entry intent missing from ledger - cannot recover safely")
        if entry_row["lifecycle"] in (state.LIFECYCLE_UNKNOWN, state.LIFECYCLE_SENT):
            return self._read()
        order_id = entry_row["order_id"]
        if order_id is None:
            if entry_row["lifecycle"] == state.LIFECYCLE_REJECTED:
                return self._finish_if_flat(data, "ENTRY_REJECTED")
            if entry_row["lifecycle"] == state.LIFECYCLE_RECONCILED:
                return self._finish_if_flat(data, "ENTRY_CONFIRMED_NEVER_CREATED")
            raise RuntimeError(f"entry lifecycle {entry_row['lifecycle']!r} has no order_id - cannot proceed")

        order = self._adapter.query_order_by_id(data["symbol"], order_id)
        if order is None:
            raise RuntimeError("entry order not found on account by query - cannot proceed safely")
        if order.filled_qty > data["cumulative_filled_qty"] + 1e-12:
            data = {**data, "cumulative_filled_qty": order.filled_qty}
            self._save(Phase.ENTERING, data)

        if order.filled_qty > 0:
            # ANY fill - partial or full - requires protection
            # immediately; never wait for full fill or expiry.
            data = {**data, "entry_terminal": order.status == "FILLED"}
            self._save(Phase.PROTECTING, data)
            return self._tick_protecting(data, now_ms)

        if order.status in ("CANCELED", "REJECTED"):
            return self._finish_if_flat(data, "ENTRY_CLOSED_NO_FILL")

        if now_ms >= data["expires_ms"] and order.status in ("NEW", "PARTIALLY_FILLED"):
            cancel_result = self._adapter.cancel_order_by_id(data["symbol"], order_id)
            if cancel_result.status == "UNKNOWN":
                return self._read()  # re-check on a later tick; do not assume either outcome
            if cancel_result.filled_qty > 0:
                data = {**data, "cumulative_filled_qty": cancel_result.filled_qty, "entry_terminal": True}
                self._save(Phase.PROTECTING, data)
                return self._tick_protecting(data, now_ms)
            return self._finish_if_flat(data, "ENTRY_EXPIRED_NO_FILL")

        return self._read()

    # --- PROTECTING ---

    def _tick_protecting(self, data, now_ms):
        if not data.get("entry_terminal", False):
            data = self._poll_entry_while_protecting(data, now_ms)

        qty = data["cumulative_filled_qty"]
        if qty <= 0:
            if data.get("entry_terminal"):
                return self._finish_if_flat(data, "ENTRY_CLOSED_NO_FILL")
            return self._read()

        # Stop must be fully resolved (or explicitly blocked) BEFORE
        # target is ever attempted in the same tick - this is what
        # prevents target's journal entry from ever being written without
        # a matching ledger row (see module docstring, fix 4).
        data, blocked = self._ensure_leg_sized(data, "stop", "STOP_MARKET", data["stop_price"], qty)
        if blocked:
            return self._read()
        data, blocked = self._ensure_leg_sized(data, "target", "TAKE_PROFIT_MARKET", data["target_price"], qty)
        if blocked:
            return self._read()

        stop_row = self._ledger.get(data["stop_local_id"])
        target_row = self._ledger.get(data["target_local_id"])
        stop_hit = self._order_has_confirmed_fill(data["symbol"], stop_row)
        target_hit = self._order_has_confirmed_fill(data["symbol"], target_row)
        if stop_hit or target_hit:
            data = {**data, "exit_reason": "STOP_HIT" if stop_hit else "TARGET_HIT"}
            self._save(Phase.EXITING, data)
            return self._tick_exiting(data, now_ms)
        return self._read()

    def _poll_entry_while_protecting(self, data, now_ms):
        """Keeps monitoring the entry order for ADDITIONAL fills while it
        is not yet terminal, so protection can be resized upward - the
        already-confirmed quantity stays protected independently of
        whether the entry itself has finished."""
        entry_row = self._ledger.get(data["entry_local_id"])
        order_id = entry_row["order_id"] if entry_row else None
        if order_id is None:
            return {**data, "entry_terminal": True}
        order = self._adapter.query_order_by_id(data["symbol"], order_id)
        if order is None:
            raise RuntimeError("entry order not found on account by query - cannot proceed safely")
        if order.filled_qty > data["cumulative_filled_qty"] + 1e-12:
            data = {**data, "cumulative_filled_qty": order.filled_qty}
        if order.status == "FILLED":
            data = {**data, "entry_terminal": True}
        elif order.status in ("CANCELED", "REJECTED"):
            data = {**data, "entry_terminal": True}
        elif now_ms >= data["expires_ms"] and order.status in ("NEW", "PARTIALLY_FILLED"):
            cancel_result = self._adapter.cancel_order_by_id(data["symbol"], order_id)
            if cancel_result.status == "UNKNOWN":
                pass  # "is there more to protect" stays open; already-confirmed qty keeps being protected regardless
            else:
                if cancel_result.filled_qty > data["cumulative_filled_qty"]:
                    data = {**data, "cumulative_filled_qty": cancel_result.filled_qty}
                data = {**data, "entry_terminal": True}
        self._save(Phase.PROTECTING, data)
        return data

    def _ensure_leg_sized(self, data, role, order_type, trigger_price, qty):
        """Ensures the `role` ("stop"/"target") protective order exists and
        is sized to `qty`, cancel-and-replacing under a fresh generation
        id if stale. Returns (data, blocked). See module docstring fix 4
        for why local_id is only ever saved to the journal AFTER
        ledger.get() confirms the row exists."""
        local_id_key, gen_key = f"{role}_local_id", f"{role}_generation"
        local_id = data.get(local_id_key)

        if local_id is not None:
            row = self._ledger.get(local_id)
            if row is None:
                raise RuntimeError(f"journal/ledger inconsistency: {local_id_key}={local_id!r} has no ledger row")
            if row["lifecycle"] == state.LIFECYCLE_UNKNOWN:
                return data, True
            current_order_id = row["order_id"]
            if current_order_id is None:
                local_id = None  # e.g. REJECTED with no order_id - needs a fresh attempt
            else:
                order = self._adapter.query_order_by_id(data["symbol"], current_order_id)
                if order is None:
                    raise RuntimeError(f"{role} order not found on account by query - cannot proceed safely")
                if order.status in ("FILLED", "PARTIALLY_FILLED") and order.filled_qty > 0:
                    return data, False  # already (partially) triggered - the fill-check step handles this
                if order.status == "NEW":
                    if abs(float(row["quantity"]) - qty) <= 1e-9:
                        return data, False  # correctly sized and live
                    cancel_result = self._adapter.cancel_order_by_id(data["symbol"], current_order_id)
                    if cancel_result.status == "UNKNOWN":
                        return data, True  # never blindly resend while the cancel's outcome is unknown
                    if cancel_result.status != "CANCELED":
                        return data, False  # e.g. raced a real fill - let the fill-check step handle it next tick
                    if cancel_result.filled_qty > 0:
                        key = f"{role}_race_filled_qty"
                        data = {**data, key: data.get(key, 0.0) + cancel_result.filled_qty}
                    local_id = None  # fall through to (re)submission below
                elif order.status in ("CANCELED", "REJECTED"):
                    local_id = None  # terminal with no live protection - needs (re)submission

        if local_id is None:
            if self._ledger.unresolved(data["symbol"]):
                return data, True  # something else for this symbol is unresolved; do not attempt yet
            generation = data.get(gen_key, 0) + 1
            new_local_id = f"{role}-{data['entry_local_id']}-g{generation}"
            req = OrderRequest(symbol=data["symbol"], side=data["close_side"], position_side=data["position_side"],
                                order_type=order_type, quantity=qty, client_id=new_local_id, stop_price=trigger_price)
            try:
                self._coordinator.submit(req)
            except Exception:
                pass  # Coordinator already recorded UNKNOWN/REJECTED, or raised SymbolLocked with nothing recorded
            row = self._ledger.get(new_local_id)
            if row is None:
                return data, True  # SymbolLocked (or similar) - nothing recorded, retry later
            data = {**data, local_id_key: new_local_id, gen_key: generation}
            self._save(Phase.PROTECTING, data)
            if row["lifecycle"] == state.LIFECYCLE_UNKNOWN:
                return data, True

        return data, False

    def _order_has_confirmed_fill(self, symbol, row) -> bool:
        if row is None or row["order_id"] is None:
            return False
        order = self._adapter.query_order_by_id(symbol, row["order_id"])
        return order is not None and order.status in ("FILLED", "PARTIALLY_FILLED") and order.filled_qty > 0

    # --- EXITING ---

    def _tick_exiting(self, data, now_ms):
        # If the entry order is still live, cancel it too - once an exit
        # has been decided, no further entry fills may create additional,
        # unprotected exposure, and a still-open entry order would also
        # keep open_orders() non-empty forever, blocking DONE outright.
        if not data.get("entry_terminal", False):
            entry_row = self._ledger.get(data["entry_local_id"])
            if entry_row is not None and entry_row.get("order_id") is not None:
                entry_order = self._adapter.query_order_by_id(data["symbol"], entry_row["order_id"])
                if entry_order is None:
                    raise RuntimeError("entry order not found on account by query - cannot proceed safely")
                if entry_order.filled_qty > data["cumulative_filled_qty"] + 1e-12:
                    data = {**data, "cumulative_filled_qty": entry_order.filled_qty}
                    self._save(Phase.EXITING, data)
                if entry_order.status in ("NEW", "PARTIALLY_FILLED"):
                    cancel_result = self._adapter.cancel_order_by_id(data["symbol"], entry_row["order_id"])
                    if cancel_result.status == "UNKNOWN":
                        return self._read()  # retry cleanup on a later tick; never blindly resend
                    if cancel_result.filled_qty > data["cumulative_filled_qty"]:
                        data = {**data, "cumulative_filled_qty": cancel_result.filled_qty}
                    data = {**data, "entry_terminal": True}
                    self._save(Phase.EXITING, data)
                else:
                    data = {**data, "entry_terminal": True}
                    self._save(Phase.EXITING, data)

        other_role = "target" if data["exit_reason"] == "STOP_HIT" else "stop"
        other_local_id = data.get(f"{other_role}_local_id")
        if other_local_id is not None:
            other_row = self._ledger.get(other_local_id)
            if other_row is not None and other_row["lifecycle"] == state.LIFECYCLE_UNKNOWN:
                return self._read()  # must reconcile the other leg before declaring flat
            if other_row is not None and other_row["order_id"] is not None:
                order = self._adapter.query_order_by_id(data["symbol"], other_row["order_id"])
                if order is None:
                    raise RuntimeError(f"{other_role} order not found on account by query - cannot proceed safely")
                if order.status in ("NEW", "PARTIALLY_FILLED"):
                    cancel_result = self._adapter.cancel_order_by_id(data["symbol"], other_row["order_id"])
                    if cancel_result.status == "UNKNOWN":
                        return self._read()  # retry cleanup on a later tick
                    if cancel_result.filled_qty > 0:
                        # The "other" leg filled some quantity before the
                        # cancel took effect - a real cancel/fill race.
                        # Tracked for observability; the flatness check
                        # below is always the authority, never this
                        # package's own bookkeeping.
                        key = f"{other_role}_race_filled_qty"
                        data = {**data, key: data.get(key, 0.0) + cancel_result.filled_qty}
                        self._save(Phase.EXITING, data)

        return self._finish_if_flat(data, data["exit_reason"])

    # --- shared authoritative DONE gate ---

    def _finish_if_flat(self, data, reason):
        """The ONLY path to Phase.DONE. Never infers flatness from "no
        query result" or "open_orders() was empty" alone - always
        re-confirms via a fresh account_snapshot(), and treats an
        unparseable/missing position amount as NOT confirmed flat (point
        2's explicit requirement). If not confirmed, returns unchanged
        (the current phase's tick() will retry on the next call) rather
        than forcing DONE."""
        symbol = data["symbol"]
        open_orders_here = self._adapter.open_orders(symbol)
        if open_orders_here:
            return self._read()
        snapshot = self._adapter.account_snapshot()
        if _has_unconfirmed_or_nonzero_exposure(snapshot.positions, symbol):
            return self._read()
        return self._save(Phase.DONE, {**data, "reason": reason})
