"""Real order-submission coordinator wiring the intent ledger
(bingx_execution.state.Ledger) to an exchange adapter.

External review (PR #5 blocker 5) found the ledger alone was not enough:
unresolved() existed but nothing consulted it before allowing a new
intent, mark_reconciled() accepted no evidence, and nothing stopped a
reconciliation pass from just grabbing the first same-symbol open order
and calling it a day. This module is the missing enforcement layer:

  - Coordinator.submit() ALWAYS checks unresolved() for the request's
    symbol before recording anything or touching the network - a locked
    symbol raises SymbolLocked with zero side effects.
  - Coordinator.__init__ verifies the adapter's own account/environment
    identity matches what the ledger was opened with (BindingMismatch on
    any mismatch) - a coordinator can never be pointed at a ledger that
    belongs to a different account or environment.
  - Coordinator.reconcile_unknown() only resolves an UNKNOWN row when
    real order evidence (side/position_side/quantity match against
    open_orders()) singles out EXACTLY ONE candidate; zero or multiple
    matches raise AmbiguousReconciliation rather than guessing.

This module never places an order on its own initiative - it only wraps
a single, caller-driven create_order() call with the ledger bookkeeping
around it. It does not decide WHEN to trade; that remains the caller's
(strategy/controller) responsibility.
"""
from typing import Optional

from exchange_core.interface import OrderRequest

from . import state


class SymbolLocked(RuntimeError):
    """A prior intent for this symbol is unresolved (SENT or UNKNOWN).
    Refusing to submit a new intent until an explicit reconcile_unknown()
    (or other deliberate resolution) clears it - this is the enforcement
    point PR #5 blocker 5 found missing entirely."""


class BindingMismatch(RuntimeError):
    """The adapter passed to this Coordinator does not match the account/
    environment the ledger was opened with."""


class AmbiguousReconciliation(RuntimeError):
    """Zero, or more than one, open order plausibly corresponds to an
    UNKNOWN intent. Refusing to guess which one it was/is - this is the
    exact failure mode PR #5 blocker 5 called out ("do not assume the
    first open order belongs to an unknown attempt")."""


class Coordinator:
    """One instance == one (adapter, ledger) pair, verified to belong to
    the same account and environment at construction time."""

    def __init__(self, adapter, ledger: "state.Ledger"):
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

    def submit(self, request: OrderRequest) -> str:
        """Enforces the symbol lock, then records intent -> sent -> exactly
        one create_order() call -> a terminal-or-UNKNOWN mark. Returns the
        local_id (== request.client_id) for later lookup. Raises
        SymbolLocked BEFORE recording anything or touching the network if
        a prior intent for this symbol is unresolved."""
        unresolved = self._ledger.unresolved(request.symbol)
        if unresolved:
            raise SymbolLocked(
                f"{request.symbol} has unresolved intent(s) {unresolved} - "
                "reconcile_unknown() (or other deliberate resolution) required before submitting more"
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

    def reconcile_unknown(self, local_id: str) -> dict:
        """Evidence-based reconciliation for exactly one UNKNOWN local_id.
        Queries the account's real open orders for the intent's symbol and
        matches on side/position_side/quantity read from each candidate's
        native (adapter-specific) order fields - never on symbol alone,
        and never just picking whichever order happens to come first.

        Returns {"local_id", "order_id", "status"} on a confirmed single
        match. Raises AmbiguousReconciliation on zero or multiple matches
        (manual account-level audit required in either case) and never
        marks the row RECONCILED in that situation - it stays UNKNOWN and
        the symbol stays locked."""
        row = self._ledger.get(local_id)
        if row is None:
            raise KeyError(local_id)
        if row["lifecycle"] != state.LIFECYCLE_UNKNOWN:
            raise ValueError(f"local_id {local_id!r} is not UNKNOWN (lifecycle={row['lifecycle']!r}) - nothing to reconcile")

        symbol = row["symbol"]
        open_orders = self._adapter.open_orders(symbol)
        matches = [o for o in open_orders if _matches_intent(o, row)]

        if len(matches) == 0:
            raise AmbiguousReconciliation(
                f"no open order for {symbol} matches unresolved intent {local_id!r} "
                "(side/position_side/quantity) - cannot confirm whether an order was ever created "
                "(it may have been rejected before an id was captured, or already closed/filled); "
                "requires a manual account-level audit (check positions()/trade history too), "
                "not an automatic resolution - if that audit genuinely confirms nothing was ever "
                "created, call ledger.mark_reconciled(..., evidence=state.NO_ORDER_EVIDENCE) directly"
            )
        if len(matches) > 1:
            raise AmbiguousReconciliation(
                f"{len(matches)} open orders for {symbol} match intent {local_id!r} equally well on "
                "side/position_side/quantity - refusing to guess which one; manual reconciliation required"
            )

        match = matches[0]
        self._ledger.mark_reconciled(
            local_id,
            order_id=match.order_id,
            status=match.status,
            evidence="matched exactly one open_orders() row by side/position_side/quantity",
        )
        return {"local_id": local_id, "order_id": match.order_id, "status": match.status}


def _matches_intent(order_result, ledger_row) -> bool:
    """Defensive, evidence-only matcher. `order_result.native` is the
    adapter-specific raw row (see exchange_core.interface.OrderResult) -
    probed for plausible field names, never assumed to have a fixed
    shape. Any field that can't be read as expected counts as NOT a
    match rather than a loose match - false negatives here just mean a
    human looks at it; false positives would silently misattribute a
    real order to the wrong intent."""
    native = order_result.native if isinstance(order_result.native, dict) else {}
    native_side = native.get("side")
    if native_side != ledger_row["side"]:
        return False
    expected_position_side = ledger_row["position_side"]
    if expected_position_side:
        native_position_side = native.get("positionSide")
        if native_position_side != expected_position_side:
            return False
    native_qty = native.get("origQty", native.get("quantity"))
    if native_qty is None:
        return False
    try:
        if abs(float(native_qty) - float(ledger_row["quantity"])) > 1e-9:
            return False
    except (TypeError, ValueError):
        return False
    return True
