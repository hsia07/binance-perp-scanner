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
does NOT mean existing exposure is abandoned - see resume_from_halt()
and halted_diagnostics().

A THIRD round of independent review (against commit e01ef71, which had
already fixed a first round of partial-fill/flatness/halt/journal/
ownership/locking gaps) found and this file now additionally fixes:

  1. Resizing protection used the raw cumulative entry fill as the new
     order quantity, never subtracting exposure already closed by a
     race-fill during a cancel-for-resize - so after entry grew to 0.05
     with 0.005 already closed via a race, new stop/target orders were
     still sized to the full 0.05 instead of the true remaining 0.045.
     _remaining_exposure() now nets out ALL tracked race-fills (across
     every generation, on both legs) before sizing a (re)submission, and
     _ensure_leg_sized()/_ensure_cleanup_order() track an explicit
     "*_protection_gap_since_ms" marker across the cancel-to-resubmit
     window so an unprotected gap is observable, not silently assumed
     away.
  2. EXITING could get permanently stuck with real residual exposure and
     zero open orders (e.g. the triggering leg's remainder gets CANCELED
     by the exchange rather than continuing to try to fill) - nothing
     ever submitted a new order to actually close it, so _finish_if_flat
     just kept finding "not flat" forever with no path forward.
     _tick_exiting now submits an explicit MARKET cleanup order for the
     CONFIRMED (account-snapshot-sourced, never this package's own
     bookkeeping) residual amount whenever no open order is already
     trying to close it. HALTED also gained halted_diagnostics(): a
     read-only reconciliation/protection-state report callable at any
     time (including while HALTED) so existing exposure is observably
     monitored, not just theoretically resumable.
  3. (carried from the prior round) resume_from_halt() - see below.
  4. start()/tick()/resume_from_halt() now each hold the SAME
     ExecutionLock instance as this Controller's Coordinator (see
     Coordinator.lock) for their ENTIRE duration, re-reading journal
     state immediately AFTER acquiring - previously only
     Coordinator.submit() itself was lock-protected, so two Controllers
     racing on the same ledger file could both pass their own EMPTY/
     existing-order checks and both reach ACKED, with the single-row
     journal silently keeping only the last writer's plan. The lock is
     reentrant (see lock.py) so a Controller-held lock composes safely
     with the Coordinator.submit() calls nested inside it.
  5. (carried from the prior round) journal/ledger consistency for
     protective-leg submission - see _ensure_leg_sized().
  6. _position_amount() treated a non-finite ("NaN") position amount as
     successfully parsed (Python's float("nan") does not raise), and the
     zero-exposure check used a fixed 1e-9 tolerance unrelated to the
     symbol's own tradable precision - both fixed: non-finite amounts
     are now explicitly rejected (never "confirmed" anything), and
     flatness tolerance is now derived from the symbol's own step_size
     (captured at start() time), never an arbitrary constant. Position
     rows are also now matched by position_side where present, since
     BingX hedge mode can hold independent LONG and SHORT records on the
     same symbol - an unrelated position on the OTHER side must never
     block or confuse this plan's own exposure accounting.

Default-refuse boundary (this milestone's explicit authorization limit):
start() refuses outright if the account already has ANY open order, or
any position row (matching this plan's own position_side where a row
states one) for the target symbol whose amount cannot be confirmed as
effectively zero at the symbol's own precision - this controller never
adopts existing manual positions or unknown orders, and never
auto-cancels or auto-closes them.
"""
import math
import time
from typing import Optional

from exchange_core.interface import OrderRequest

from . import preflight, state
from .coordinator import Coordinator
from .journal import ControllerJournal
from .lock import LockHeld, LockLost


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
    guessed value) if none parse OR the parsed value is not finite -
    `float("nan")` and `float("inf")` both "succeed" in Python without
    raising, so a bare try/except alone previously let a literal "NaN"
    position amount through as if it had been successfully confirmed.
    Callers MUST treat None as "cannot confirm zero", never as zero
    itself (point 2's explicit requirement: absence/unparseability of
    data is not proof of flat)."""
    for key in ("positionAmt", "positionAmount", "quantity", "positionSize"):
        if key in row:
            try:
                value = float(row[key])
            except (TypeError, ValueError):
                return None
            if not math.isfinite(value):
                return None
            return value
    return None


def _has_unconfirmed_or_nonzero_exposure(rows, symbol, *, position_side=None, tolerance: float = 1e-9) -> bool:
    """`tolerance` should be derived from the symbol's own step_size (see
    Controller._flatness_tolerance()) - a fixed constant unrelated to the
    contract's actual precision could swallow a real, valid small
    position. `position_side`, when given, skips rows explicitly stating
    a DIFFERENT side (BingX hedge mode can hold independent LONG and
    SHORT records on one symbol) - a row with no positionSide field at
    all is conservatively treated as possibly-relevant (never skipped)."""
    for row in rows:
        if not isinstance(row, dict) or row.get("symbol") != symbol:
            continue
        if position_side is not None:
            row_side = row.get("positionSide")
            if row_side is not None and row_side != position_side:
                continue
        amount = _position_amount(row)
        if amount is None or abs(amount) > tolerance:
            return True
    return False


class Controller:
    def __init__(self, adapter, ledger: "state.Ledger", coordinator: Optional[Coordinator] = None, *, clock=None):
        self._adapter = adapter
        self._ledger = ledger
        self._clock = clock or _default_clock
        self._coordinator = coordinator or Coordinator(adapter, ledger, clock=self._clock)
        # Sharing the Coordinator's EXACT lock instance (not just the same
        # DB row) is what makes reentrancy work across the two layers -
        # see lock.py and Coordinator.lock's docstrings.
        self._lock = self._coordinator.lock
        self._journal = ControllerJournal(ledger.connection)

    def _read(self):
        return self._journal.read()

    def _save(self, phase, data):
        self._journal.save(phase, data)
        return {"phase": phase, "data": data}

    def _flatness_tolerance(self, data) -> float:
        step_size = data.get("step_size")
        if step_size is None or not math.isfinite(step_size) or step_size <= 0:
            return 1e-9  # no verified step_size available yet (e.g. before start() stored one) - minimal float-noise floor only
        return step_size / 2

    # --- start / resume ---

    def start(self, plan) -> dict:
        """`plan` is a bingx_execution.strategy_bridge.BingxPlan (or
        anything with the same fields). NOT trusted at face value - see
        preflight.validate_plan_before_submission(), which independently
        re-derives and re-validates everything from fresh BingX data
        right here, regardless of what the caller already checked.

        Holds this Controller's execution lock for the ENTIRE method
        (point 4) - re-reading journal state only AFTER acquiring it, so
        a concurrent start() on another Controller sharing this ledger
        file is serialized, never interleaved with this one's own
        checks/preflight/submission."""
        with self._lock.held():
            current = self._read()
            if current["phase"] != Phase.EMPTY:
                raise ValueError(f"controller already has an active plan (phase={current['phase']!r}); finish or clear it first")

            existing_orders = self._adapter.open_orders(plan.symbol)
            if existing_orders:
                raise ValueError(
                    f"{plan.symbol} already has {len(existing_orders)} open order(s) - "
                    "refusing to start a new plan; this controller never adopts existing orders"
                )
            rules = self._adapter.symbol_rules(plan.symbol)
            tolerance = (rules.step_size / 2) if math.isfinite(rules.step_size) and rules.step_size > 0 else 1e-9
            snapshot = self._adapter.account_snapshot()
            if _has_unconfirmed_or_nonzero_exposure(snapshot.positions, plan.symbol, position_side=plan.position_side, tolerance=tolerance):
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
                "step_size": rules.step_size,
                "min_qty": rules.min_qty,
                "stop_local_id": None, "stop_generation": 0, "stop_protection_gap_since_ms": None,
                "target_local_id": None, "target_generation": 0, "target_protection_gap_since_ms": None,
                "cleanup_local_id": None, "cleanup_generation": 0,
            }
            self._save(Phase.ENTERING, data)
            req = OrderRequest(
                symbol=validated_plan.symbol, side=validated_plan.side, position_side=validated_plan.position_side,
                order_type="LIMIT", quantity=validated_plan.quantity, client_id=entry_local_id,
                price=validated_plan.entry, time_in_force="GTC",
            )
            try:
                self._coordinator.submit(req)
            except LockLost:
                raise
            except Exception:
                # Coordinator either (a) actually attempted the network call
                # and recorded UNKNOWN/REJECTED before this could raise - the
                # ledger row now exists, tick() reads it back on the next
                # call; or (b) never got that far at all. The check below
                # tells these apart.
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
        one. Existing exposure is picked back up, never abandoned. Holds
        the execution lock for its entire duration (point 4), same as
        start()/tick()."""
        with self._lock.held():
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

    def halted_diagnostics(self) -> dict:
        """Read-only reconciliation/protection-state report, callable at
        ANY time - including while HALTED, and without requiring
        resume_from_halt() first. Point 2's explicit requirement: HALTED
        must not mean existing exposure goes unmonitored. Never mutates
        phase or journal state. Every sub-check is independently
        try/excepted so one failing probe (e.g. a malformed account
        response) doesn't prevent reporting what CAN still be observed."""
        current = self._read()
        data = current["data"]
        report: dict = {"phase": current["phase"]}
        if "symbol" not in data:
            report["note"] = "no active plan"
            return report
        symbol = data["symbol"]
        report["symbol"] = symbol
        report["position_side"] = data.get("position_side")
        report["cumulative_filled_qty"] = data.get("cumulative_filled_qty")
        try:
            report["unresolved_intents"] = self._ledger.unresolved(symbol)
        except Exception as exc:
            report["unresolved_intents_error"] = repr(exc)
        try:
            snapshot = self._adapter.account_snapshot()
            report["confirmed_remaining_position"] = self._confirmed_remaining_position(snapshot, data)
        except Exception as exc:
            report["position_check_error"] = repr(exc)
        try:
            report["open_orders_count"] = len(self._adapter.open_orders(symbol))
        except Exception as exc:
            report["open_orders_error"] = repr(exc)
        for role in ("stop", "target", "cleanup"):
            local_id = data.get(f"{role}_local_id")
            if local_id:
                row = self._ledger.get(local_id)
                report[f"{role}_lifecycle"] = row["lifecycle"] if row else "MISSING_FROM_LEDGER"
            gap_since = data.get(f"{role}_protection_gap_since_ms")
            if gap_since is not None:
                report[f"{role}_protection_gap_since_ms"] = gap_since
        return report

    # --- tick ---

    def tick(self, *, now_ms: int) -> dict:
        """Holds the execution lock for its entire duration (point 4),
        re-reading journal state only AFTER acquiring. A failure to
        acquire (LockHeld: another live holder; LockLost: this instance
        was superseded by a stale-timeout takeover) is treated as
        transient - this tick is simply skipped (unchanged state
        returned), never a reason to HALT, since neither condition means
        anything is actually wrong with the plan itself."""
        try:
            self._lock.acquire()
        except (LockHeld, LockLost):
            return self._read()
        try:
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
        finally:
            self._lock.release()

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

    def _remaining_exposure(self, data) -> float:
        """The entry's cumulative fill MINUS every race-fill already
        tracked against it (across every generation, both legs) - never
        double-counted, since each generation's race-fill is recorded
        exactly once, at the moment its cancel-to-resize call reports it.
        This is what a (re)submitted protective order must actually be
        sized to, not the raw entry fill - the exact gap an earlier
        round's fix missed (point 1)."""
        closed = data.get("stop_race_filled_qty", 0.0) + data.get("target_race_filled_qty", 0.0)
        return max(0.0, data["cumulative_filled_qty"] - closed)

    def _tick_protecting(self, data, now_ms):
        if not data.get("entry_terminal", False):
            data = self._poll_entry_while_protecting(data, now_ms)

        remaining = self._remaining_exposure(data)
        if remaining <= self._flatness_tolerance(data):
            if data["cumulative_filled_qty"] <= self._flatness_tolerance(data):
                # Nothing has ever filled - not yet reachable normally
                # (this phase requires a fill to enter), but fail safe.
                if data.get("entry_terminal"):
                    return self._finish_if_flat(data, "ENTRY_CLOSED_NO_FILL")
                return self._read()
            # Fully closed via tracked race-fills alone, without either
            # leg ever registering a traditional "hit" - go straight to
            # the authoritative flatness confirmation.
            return self._finish_if_flat(data, "CLOSED_VIA_RACE_FILLS")

        # Stop must be fully resolved (or explicitly blocked) BEFORE
        # target is ever attempted in the same tick - this is what
        # prevents target's journal entry from ever being written without
        # a matching ledger row (see module docstring, fix 5).
        data, blocked = self._ensure_leg_sized(data, "stop", "STOP_MARKET", data["stop_price"], remaining, now_ms)
        if blocked:
            return self._read()
        # Re-derive remaining exposure AFTER the stop leg's own processing -
        # a cancel-to-resize on the STOP could itself have just recorded a
        # new race-fill, which the target leg's sizing must also reflect,
        # not the value computed before the stop leg was ever touched
        # (point 1's exact repro - the raw stale value would otherwise
        # carry through to target's resubmission too).
        remaining = self._remaining_exposure(data)
        if remaining <= self._flatness_tolerance(data):
            return self._finish_if_flat(data, "CLOSED_VIA_RACE_FILLS")
        data, blocked = self._ensure_leg_sized(data, "target", "TAKE_PROFIT_MARKET", data["target_price"], remaining, now_ms)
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

    def _ensure_leg_sized(self, data, role, order_type, trigger_price, qty, now_ms):
        """Ensures the `role` ("stop"/"target") protective order exists and
        is sized to `qty` (the NET remaining exposure - see
        _remaining_exposure()), cancel-and-replacing under a fresh
        generation id if stale. Returns (data, blocked). See module
        docstring fix 5 for why local_id is only ever saved to the
        journal AFTER ledger.get() confirms the row exists. Tracks
        "{role}_protection_gap_since_ms" across the cancel-to-resubmit
        window (fix 1) so an unprotected gap is observable rather than
        silently assumed instantaneous."""
        local_id_key, gen_key, gap_key = f"{role}_local_id", f"{role}_generation", f"{role}_protection_gap_since_ms"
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
                if order.filled_qty > 0:
                    # Already (partially) triggered - the fill-check step
                    # (_order_has_confirmed_fill) handles this. Checked on
                    # filled_qty directly, not the status label: a
                    # STOP_MARKET/TAKE_PROFIT_MARKET that triggered and
                    # then had its unfillable remainder CANCELED by the
                    # exchange still carries a real prior fill and must
                    # never be treated as "terminal with no protection,
                    # needs a fresh resubmission" (point 2's exact repro).
                    return data, False
                if order.status == "NEW":
                    if abs(float(row["quantity"]) - qty) <= self._flatness_tolerance(data):
                        return data, False  # correctly sized and live
                    data = {**data, gap_key: now_ms}
                    self._save(Phase.PROTECTING, data)
                    cancel_result = self._adapter.cancel_order_by_id(data["symbol"], current_order_id)
                    if cancel_result.status == "UNKNOWN":
                        return data, True  # never blindly resend while the cancel's outcome is unknown
                    if cancel_result.status != "CANCELED":
                        return data, False  # e.g. raced a real fill - let the fill-check step handle it next tick
                    if cancel_result.filled_qty > 0:
                        # Point 1's exact repro: this race-fill was
                        # DISCOVERED just now, mid-tick - `qty` (the
                        # caller-supplied target size) was computed BEFORE
                        # this cancel call and does not yet reflect it.
                        # Track it for the NEXT tick's _remaining_exposure()
                        # AND recompute the size for THIS resubmission
                        # right now, or the new order would still be sized
                        # to the stale, pre-race amount.
                        key = f"{role}_race_filled_qty"
                        data = {**data, key: data.get(key, 0.0) + cancel_result.filled_qty}
                        self._save(Phase.PROTECTING, data)
                        qty = qty - cancel_result.filled_qty
                        if qty <= self._flatness_tolerance(data):
                            # Fully closed via this race-fill alone -
                            # nothing left to (re)submit for this leg. The
                            # NEXT tick's _remaining_exposure() will see
                            # the updated race-fill total from the top and
                            # route to the flatness check, rather than
                            # this call submitting a bogus near-zero order.
                            return data, False
                    local_id = None  # fall through to (re)submission below
                elif order.status in ("CANCELED", "REJECTED"):
                    local_id = None  # terminal with no live protection - needs (re)submission

        if local_id is None:
            data = {**data, gap_key: data.get(gap_key) or now_ms}
            self._save(Phase.PROTECTING, data)
            if self._ledger.unresolved(data["symbol"]):
                return data, True  # something else for this symbol is unresolved; do not attempt yet
            generation = data.get(gen_key, 0) + 1
            new_local_id = f"{role}-{data['entry_local_id']}-g{generation}"
            req = OrderRequest(symbol=data["symbol"], side=data["close_side"], position_side=data["position_side"],
                                order_type=order_type, quantity=qty, client_id=new_local_id, stop_price=trigger_price)
            try:
                self._coordinator.submit(req)
            except LockLost:
                raise
            except Exception:
                pass  # Coordinator already recorded UNKNOWN/REJECTED, or raised SymbolLocked with nothing recorded
            row = self._ledger.get(new_local_id)
            if row is None:
                return data, True  # SymbolLocked (or similar) - nothing recorded, retry later
            data = {**data, local_id_key: new_local_id, gen_key: generation}
            if row["lifecycle"] != state.LIFECYCLE_UNKNOWN:
                data = {**data, gap_key: None}  # protection confirmed live - gap closed
            self._save(Phase.PROTECTING, data)
            if row["lifecycle"] == state.LIFECYCLE_UNKNOWN:
                return data, True

        return data, False

    def _order_has_confirmed_fill(self, symbol, row) -> bool:
        """Checked on filled_qty directly, never on the status label alone
        - a triggered protective order whose unfillable remainder the
        exchange later CANCELED still carries a real prior fill and must
        still count as a hit (see the matching note in
        _ensure_leg_sized())."""
        if row is None or row["order_id"] is None:
            return False
        order = self._adapter.query_order_by_id(symbol, row["order_id"])
        return order is not None and order.filled_qty > 0

    # --- EXITING ---

    def _confirmed_remaining_position(self, snapshot, data) -> Optional[float]:
        """Reads the CONFIRMED remaining amount for this plan's own
        (symbol, position_side) from a fresh account_snapshot() -
        source-of-truth, never this package's own fill bookkeeping.
        Returns None if unconfirmable (no matching row is treated as
        confirmed-zero; more than one matching row, or an unparseable
        amount, is NOT confirmed)."""
        symbol, position_side = data["symbol"], data["position_side"]
        rows = [
            r for r in snapshot.positions
            if isinstance(r, dict) and r.get("symbol") == symbol and r.get("positionSide") in (None, position_side)
        ]
        if not rows:
            return 0.0
        if len(rows) > 1:
            return None
        return _position_amount(rows[0])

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

        # Point 2 fix: DONE is never reached just because open_orders()
        # happens to be empty. If there's still a CONFIRMED, nonzero
        # residual position and nothing is already trying to close it,
        # actively submit a cleanup order for exactly that confirmed
        # amount - never just wait for it to somehow resolve itself.
        open_orders_here = self._adapter.open_orders(data["symbol"])
        if open_orders_here:
            return self._read()
        snapshot = self._adapter.account_snapshot()
        residual = self._confirmed_remaining_position(snapshot, data)
        if residual is None:
            return self._read()  # cannot confirm - retry, never assume flat
        if abs(residual) <= self._flatness_tolerance(data):
            return self._save(Phase.DONE, {**data, "reason": data["exit_reason"]})
        return self._ensure_cleanup_order(data, abs(residual), now_ms)

    def _ensure_cleanup_order(self, data, residual_qty, now_ms):
        """Actively closes a CONFIRMED residual position via a MARKET
        order sized to exactly that confirmed amount - the missing piece
        that let EXITING get stuck forever (point 2). If the residual is
        below the symbol's own min_qty, no valid closing order can even
        be constructed - that is a genuine dead end requiring manual
        intervention, so this raises (HALTing) rather than looping
        silently forever."""
        local_id = data.get("cleanup_local_id")
        if local_id is not None:
            row = self._ledger.get(local_id)
            if row is None:
                raise RuntimeError(f"journal/ledger inconsistency: cleanup_local_id={local_id!r} has no ledger row")
            if row["lifecycle"] == state.LIFECYCLE_UNKNOWN:
                return self._read()
            if row["order_id"] is not None:
                order = self._adapter.query_order_by_id(data["symbol"], row["order_id"])
                if order is None:
                    raise RuntimeError("cleanup order not found on account by query - cannot proceed safely")
                if order.status in ("NEW", "PARTIALLY_FILLED"):
                    return self._read()  # already in flight - wait and re-check flatness next tick
            local_id = None  # terminal (or REJECTED-with-no-id) - the flatness re-check next tick decides what's left

        min_qty = data.get("min_qty", 0.0)
        if residual_qty < min_qty:
            raise RuntimeError(
                f"residual exposure {residual_qty} for {data['symbol']} is below the symbol's own min_qty "
                f"{min_qty} - cannot construct a valid closing order; this requires manual intervention"
            )
        if self._ledger.unresolved(data["symbol"]):
            return self._read()
        generation = data.get("cleanup_generation", 0) + 1
        new_local_id = f"cleanup-{data['entry_local_id']}-g{generation}"
        req = OrderRequest(symbol=data["symbol"], side=data["close_side"], position_side=data["position_side"],
                            order_type="MARKET", quantity=residual_qty, client_id=new_local_id)
        try:
            self._coordinator.submit(req)
        except LockLost:
            raise
        except Exception:
            pass
        row = self._ledger.get(new_local_id)
        if row is None:
            return self._read()  # nothing recorded (e.g. symbol lock) - retry later
        data = {**data, "cleanup_local_id": new_local_id, "cleanup_generation": generation}
        self._save(Phase.EXITING, data)
        return self._read()

    # --- shared authoritative DONE gate ---

    def _finish_if_flat(self, data, reason):
        """The ONLY path to Phase.DONE outside of _tick_exiting's own
        cleanup-confirmed path. Never infers flatness from "no query
        result" or "open_orders() was empty" alone - always re-confirms
        via a fresh account_snapshot(), using this plan's own
        position_side and step_size-derived tolerance (point 6), and
        treats an unparseable/missing/non-finite position amount as NOT
        confirmed flat. If not confirmed, returns unchanged (the current
        phase's tick() will retry on the next call) rather than forcing
        DONE."""
        symbol = data["symbol"]
        open_orders_here = self._adapter.open_orders(symbol)
        if open_orders_here:
            return self._read()
        snapshot = self._adapter.account_snapshot()
        if _has_unconfirmed_or_nonzero_exposure(
            snapshot.positions, symbol, position_side=data.get("position_side"), tolerance=self._flatness_tolerance(data)
        ):
            return self._read()
        return self._save(Phase.DONE, {**data, "reason": reason})
