"""Real order-submission coordinator wiring the intent ledger
(bingx_execution.state.Ledger) to an exchange adapter.

External review (PR #5 blocker 5) found the ledger alone was not enough:
unresolved() existed but nothing consulted it before allowing a new
intent, mark_reconciled() accepted no evidence, and nothing stopped a
reconciliation pass from just grabbing the first same-symbol open order
and calling it a day. A SECOND round of independent review then found
that even the fixed version had two real gaps, both closed here:

  - The unresolved()-check-then-record_intent() sequence in submit() was
    two separate statements, not one atomic unit - two processes could
    each pass the check before either committed, producing two real
    orders for one intended symbol lock. submit() now acquires
    bingx_execution.lock.ExecutionLock for its ENTIRE
    record_intent -> network call -> resolve sequence, using SQLite's own
    single-writer guarantee (via a BEGIN IMMEDIATE transaction inside the
    lock) to make lock acquisition itself atomic across processes.
  - Matching only on side/position_side/quantity let an unrelated LIMIT
    order at a different price get matched to an unresolved STOP_MARKET
    intent, since neither order TYPE nor price/trigger price were ever
    checked. Matching now additionally excludes on order type and
    price/stop_price where the intent's own order_type calls for one.
    Even a single surviving candidate is still not treated as PROVEN
    ownership - see find_reconciliation_candidates()/confirm_ownership()
    below, which deliberately split "narrowed candidates" from "a human
    (or a process a human trusts) decided this candidate IS the order" -
    BingX has no caller-supplied order ID (see client.py), so this
    package can never achieve better than "not excluded by everything we
    know", and pretending a unique candidate is proof would overstate
    that.

This module never places an order on its own initiative - it only wraps
a single, caller-driven create_order() call with the ledger bookkeeping
around it. It does not decide WHEN to trade; that remains the caller's
(strategy/controller) responsibility.
"""
from typing import List, Optional

from exchange_core.interface import OrderRequest, OrderResult

from . import state
from .lock import ExecutionLock, LockHeld, LockLost


class SymbolLocked(RuntimeError):
    """A prior intent for this symbol is unresolved (SENT or UNKNOWN).
    Refusing to submit a new intent until an explicit
    confirm_ownership()/confirm_no_order_was_created() call (or a direct,
    evidence-based ledger.mark_reconciled()) clears it - this is the
    enforcement point PR #5 blocker 5 found missing entirely."""


class BindingMismatch(RuntimeError):
    """The adapter passed to this Coordinator does not match the account/
    environment the ledger was opened with."""


class AmbiguousReconciliation(RuntimeError):
    """Zero, or more than one, open order is a plausible candidate for an
    UNKNOWN intent. Refusing to guess - this is the exact failure mode PR
    #5 blocker 5 called out ("do not assume the first open order belongs
    to an unknown attempt")."""


class OwnershipNotConfirmed(RuntimeError):
    """confirm_ownership() was called with an order_id that is not among
    the candidates find_reconciliation_candidates() would return - never
    let a caller confirm ownership of an order this package has already
    excluded (wrong type/price/side/etc)."""


class Coordinator:
    """One instance == one (adapter, ledger) pair, verified to belong to
    the same account and environment at construction time."""

    def __init__(self, adapter, ledger: "state.Ledger", *, clock=None, lock_stale_after_ms: int = 30_000):
        account_fingerprint = getattr(adapter, "account_fingerprint", None)
        if not account_fingerprint:
            raise BindingMismatch(
                "adapter does not expose a non-empty account_fingerprint attribute - "
                "required so this coordinator can verify it matches the ledger's binding"
            )
        if account_fingerprint != ledger.account_fingerprint:
            raise BindingMismatch(
                f"adapter account_fingerprint {account_fingerprint!r} does not match "
                f"ledger binding {ledger.account_fingerprint!r}"
            )
        if adapter.environment != ledger.environment:
            raise BindingMismatch(
                f"adapter environment {adapter.environment!r} does not match "
                f"ledger binding {ledger.environment!r}"
            )
        self._adapter = adapter
        self._ledger = ledger
        self._lock = ExecutionLock(ledger.connection, stale_after_ms=lock_stale_after_ms, clock=clock)

    @property
    def lock(self) -> ExecutionLock:
        """Exposed so bingx_execution.controller.Controller can share this
        EXACT lock instance (not just point at the same DB row) - the
        lock's reentrancy is tracked in-memory per-instance, so a
        Controller method wrapping a whole sequence that internally calls
        submit() only composes safely if both hold the SAME object."""
        return self._lock

    def submit(self, request: OrderRequest) -> str:
        """Acquires the execution lock for the ENTIRE sequence below (see
        module docstring), enforces the symbol lock, then records
        intent -> sent -> exactly one create_order() call -> a
        terminal-or-UNKNOWN mark. Returns the local_id (== request.
        client_id) for later lookup.

        Raises LockHeld immediately (before touching the ledger or the
        network at all) if another holder currently owns the execution
        lock - a live concurrent submit() elsewhere always wins the race,
        never both. Raises SymbolLocked BEFORE recording anything or
        touching the network if a prior intent for this symbol is
        unresolved."""
        with self._lock.held():
            unresolved = self._ledger.unresolved(request.symbol)
            if unresolved:
                raise SymbolLocked(
                    f"{request.symbol} has unresolved intent(s) {unresolved} - "
                    "find_reconciliation_candidates() + confirm_ownership()/confirm_no_order_was_created() "
                    "required before submitting more"
                )
            local_id = request.client_id
            self._ledger.record_intent(
                local_id,
                symbol=request.symbol,
                side=request.side,
                position_side=request.position_side,
                order_type=request.order_type,
                quantity=request.quantity,
                price=request.price,
                stop_price=request.stop_price,
                reduce_only=request.reduce_only,
            )
            self._ledger.mark_sent(local_id)
            try:
                result = self._adapter.create_order(request)
            except Exception as exc:
                self._ledger.mark_unknown(local_id, note=f"create_order raised: {exc!r}")
                raise
            if result.order_id is None or result.status == "UNKNOWN":
                self._ledger.mark_unknown(local_id, note="create_order returned without a recognizable order id/status")
            elif result.status == "REJECTED":
                self._ledger.mark_rejected(local_id, note=f"order_id={result.order_id} status=REJECTED")
            else:
                self._ledger.mark_acked(local_id, order_id=result.order_id, status=result.status)
            return local_id

    def find_reconciliation_candidates(self, local_id: str) -> List[OrderResult]:
        """Read-only: returns the open orders NOT EXCLUDED by everything
        this package knows about the unresolved intent (side,
        position_side, order_type, quantity, and price/stop_price where
        the order_type calls for one). Narrows candidates; NEVER proves
        ownership - a single-element result is not "the" order, only "an
        order this package cannot rule out". Use confirm_ownership() to
        make an explicit, deliberate attribution from these candidates."""
        row = self._ledger.get(local_id)
        if row is None:
            raise KeyError(local_id)
        if row["lifecycle"] != state.LIFECYCLE_UNKNOWN:
            raise ValueError(f"local_id {local_id!r} is not UNKNOWN (lifecycle={row['lifecycle']!r}) - nothing to reconcile")
        open_orders = self._adapter.open_orders(row["symbol"])
        return [o for o in open_orders if _is_plausible_candidate(o, row)]

    def confirm_ownership(self, local_id: str, order_id: str, *, evidence: str) -> dict:
        """The ONLY way an UNKNOWN row becomes RECONCILED with a real
        order_id - always an explicit, caller-asserted decision, never
        automatic (even when find_reconciliation_candidates() returns
        exactly one candidate - see module docstring for why this package
        cannot itself prove ownership). Raises OwnershipNotConfirmed if
        `order_id` is not among the actual candidates - refusing to let a
        caller confirm ownership of an order this package has already
        excluded on type/price/side/etc."""
        with self._lock.held():
            candidates = self.find_reconciliation_candidates(local_id)
            match = next((o for o in candidates if o.order_id == order_id), None)
            if match is None:
                raise OwnershipNotConfirmed(
                    f"order_id {order_id!r} is not among the plausible candidates for {local_id!r} "
                    f"({len(candidates)} candidate(s) found) - refusing to confirm ownership of an "
                    "excluded or unrelated order"
                )
            self._ledger.mark_reconciled(local_id, order_id=match.order_id, status=match.status, evidence=evidence)
            return {"local_id": local_id, "order_id": match.order_id, "status": match.status}

    def confirm_no_order_was_created(self, local_id: str, *, evidence: str) -> dict:
        """The explicit, evidence-based counterpart to confirm_ownership()
        for the opposite conclusion: after an account-level audit (open
        orders, positions, trade history) genuinely confirms no order was
        ever created for this intent. Requires find_reconciliation_
        candidates() to be empty - if there ARE candidates, the caller
        must resolve via confirm_ownership() instead of asserting
        absence."""
        with self._lock.held():
            candidates = self.find_reconciliation_candidates(local_id)
            if candidates:
                raise AmbiguousReconciliation(
                    f"{len(candidates)} plausible candidate(s) exist for {local_id!r} - "
                    "cannot confirm absence; resolve via confirm_ownership() or narrow further"
                )
            self._ledger.mark_reconciled(local_id, evidence=state.NO_ORDER_EVIDENCE, note=evidence)
            return {"local_id": local_id, "order_id": None, "status": None}

    def recover_stale_sent(self, local_id: str, *, note: str = "recovered from a SENT row with no live lock holder") -> None:
        """A row can be stuck in SENT forever if the process that called
        submit() crashed between mark_sent() committing and the network
        call's outcome being recorded (either before the request reached
        the exchange, or after a real response was received but before
        this process could persist it) - no exception handler ever ran to
        mark it UNKNOWN, and unresolved() alone already blocks new
        submissions for that symbol but has no way to move the row
        forward on its own.

        This explicitly transitions such a row to UNKNOWN so it enters
        the normal find_reconciliation_candidates()/confirm_ownership()
        path. Only allowed when the execution lock is currently free or
        stale (i.e. NOT held by a live process) - a live holder might
        genuinely still be mid-flight through that exact submit() call,
        and this must never race it."""
        row = self._ledger.get(local_id)
        if row is None:
            raise KeyError(local_id)
        if row["lifecycle"] != state.LIFECYCLE_SENT:
            raise ValueError(f"local_id {local_id!r} is not SENT (lifecycle={row['lifecycle']!r}) - nothing to recover")
        try:
            self._lock.acquire()
        except LockHeld as exc:
            raise LockHeld(
                f"cannot recover {local_id!r}: the execution lock is currently held by a live process - {exc}"
            ) from exc
        try:
            self._ledger.mark_unknown(local_id, note=note)
        finally:
            self._lock.release()


def _is_plausible_candidate(order_result: OrderResult, ledger_row: dict) -> bool:
    """Defensive, exclusion-only matcher - NEVER proof of ownership (see
    Coordinator.find_reconciliation_candidates()'s docstring). `native` is
    the adapter-specific raw row (see exchange_core.interface.OrderResult)
    - probed for plausible field names, never assumed to have a fixed
    shape. Any field that can't be read as expected excludes the
    candidate rather than being treated as a loose/partial match - false
    negatives here just mean a human looks at more candidates; false
    positives would silently misattribute a real order."""
    native = order_result.native if isinstance(order_result.native, dict) else {}

    if native.get("side") != ledger_row["side"]:
        return False

    expected_position_side = ledger_row["position_side"]
    if expected_position_side and native.get("positionSide") != expected_position_side:
        return False

    expected_type = ledger_row["order_type"]
    native_type = native.get("type")
    if expected_type is not None and native_type is not None and native_type != expected_type:
        return False

    native_qty = native.get("origQty", native.get("quantity"))
    if native_qty is None:
        return False
    try:
        if abs(float(native_qty) - float(ledger_row["quantity"])) > 1e-9:
            return False
    except (TypeError, ValueError):
        return False

    # Independent review's exact failure case: an unrelated LIMIT order at
    # a different price was matched to a STOP_MARKET intent because price
    # and trigger price were never checked at all. Exclude on whichever
    # price field the intent's own order_type actually uses.
    if expected_type in ("LIMIT",) and ledger_row.get("price") is not None:
        native_price = native.get("price")
        if native_price is None or not _prices_match(native_price, ledger_row["price"]):
            return False
    if expected_type in ("STOP_MARKET", "TAKE_PROFIT_MARKET") and ledger_row.get("stop_price") is not None:
        native_stop_price = native.get("stopPrice")
        if native_stop_price is None or not _prices_match(native_stop_price, ledger_row["stop_price"]):
            return False

    return True


def _prices_match(native_value, ledger_value, *, tolerance: float = 1e-9) -> bool:
    try:
        return abs(float(native_value) - float(ledger_value)) <= tolerance
    except (TypeError, ValueError):
        return False
