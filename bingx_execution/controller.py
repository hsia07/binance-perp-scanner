"""Single-plan, single-symbol BingX execution controller.

Scope, deliberately narrower than execution_lab/controller.py's Binance
equivalent: BingX has no evidenced closePosition-algo / reduceOnly
mechanism (see bingx_execution/adapter.py's BINGX_VST_CAPABILITIES -
reduce_only_flag and close_position_flag are both False), so protection
here is two ordinary STOP_MARKET/TAKE_PROFIT_MARKET orders on the
position's own positionSide, sized to the observed filled quantity -
never assumed atomic, always independently confirmed by query.

Lifecycle: EMPTY -> ENTERING -> PROTECTING -> EXITING -> DONE, with
HALTED as an absorbing state any unexpected exception lands in (never
silently retried - a human must look and clear it explicitly by
starting a fresh Controller against a fresh ledger, exactly like the
ledger's own account/environment binding refuses silent reuse).

Default-refuse boundary (this milestone's explicit authorization limit):
start() refuses outright if the account already has ANY open order or
ANY position row for the target symbol - this controller never adopts
existing manual positions or unknown orders, and never auto-cancels or
auto-closes them.
"""
from dataclasses import asdict
from typing import Optional

from exchange_core.interface import OrderRequest

from . import state
from .coordinator import Coordinator
from .journal import ControllerJournal


class Phase:
    EMPTY = "EMPTY"
    ENTERING = "ENTERING"
    PROTECTING = "PROTECTING"
    EXITING = "EXITING"
    DONE = "DONE"
    HALTED = "HALTED"


_TERMINAL_ORDER_STATUSES = frozenset({"FILLED", "CANCELED", "REJECTED"})


def _symbol_has_any_row(rows, symbol) -> bool:
    """Defensive: BingX's positions() row shape is not fully verified
    (see client.py docstring), so this checks only the one field name
    (`symbol`) actually cited as evidenced there - any row matching is
    treated as existing exposure, regardless of whether its amount can be
    parsed as zero, per this controller's default-refuse boundary."""
    for row in rows:
        if isinstance(row, dict) and row.get("symbol") == symbol:
            return True
    return False


class Controller:
    def __init__(self, adapter, ledger: "state.Ledger", coordinator: Optional[Coordinator] = None):
        self._adapter = adapter
        self._ledger = ledger
        self._coordinator = coordinator or Coordinator(adapter, ledger)
        self._journal = ControllerJournal(ledger.connection)

    def _read(self):
        return self._journal.read()

    def _save(self, phase, data):
        self._journal.save(phase, data)
        return {"phase": phase, "data": data}

    def start(self, plan) -> dict:
        """`plan` is a bingx_execution.strategy_bridge.BingxPlan (or
        anything with the same fields) - already symbol-mapped, re-priced
        and re-sized against BingX's own live data by the caller."""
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
        if _symbol_has_any_row(snapshot.positions, plan.symbol):
            raise ValueError(f"{plan.symbol} already has an existing position row - refusing to take it over")

        entry_local_id = f"entry-{plan.setup_id}"
        data = {
            "symbol": plan.symbol,
            "side": plan.side,
            "position_side": plan.position_side,
            "close_side": "SELL" if plan.side == "BUY" else "BUY",
            "quantity": plan.quantity,
            "entry_price": plan.entry,
            "stop_price": plan.stop,
            "target_price": plan.target,
            "expires_ms": plan.expires_ms,
            "entry_local_id": entry_local_id,
            "cumulative_filled_qty": 0.0,
            "stop_local_id": None,
            "target_local_id": None,
        }
        self._save(Phase.ENTERING, data)
        req = OrderRequest(
            symbol=plan.symbol, side=plan.side, position_side=plan.position_side, order_type="LIMIT",
            quantity=plan.quantity, client_id=entry_local_id, price=plan.entry, time_in_force="GTC",
        )
        try:
            self._coordinator.submit(req)
        except Exception:
            # Coordinator already recorded the outcome (UNKNOWN/REJECTED)
            # in the ledger before this call could raise - tick() reads
            # that back on the next call rather than retrying here.
            pass
        return self._read()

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
            # UNKNOWN requires an explicit, evidence-based
            # coordinator.reconcile_unknown() call from the caller - tick()
            # itself never guesses. SENT-with-no-resolution should not
            # normally be observed (Coordinator.submit resolves
            # synchronously) but is treated as "wait" rather than an error.
            return self._read()
        order_id = entry_row["order_id"]
        if order_id is None:
            if entry_row["lifecycle"] == state.LIFECYCLE_REJECTED:
                return self._save(Phase.DONE, {**data, "reason": "ENTRY_REJECTED"})
            if entry_row["lifecycle"] == state.LIFECYCLE_RECONCILED:
                # A human reconciled this UNKNOWN row and confirmed (via
                # coordinator.reconcile_unknown finding zero matches, or a
                # direct account audit) that no order was ever created.
                return self._save(Phase.DONE, {**data, "reason": "ENTRY_CONFIRMED_NEVER_CREATED"})
            raise RuntimeError(f"entry lifecycle {entry_row['lifecycle']!r} has no order_id - cannot proceed")

        order = self._adapter.query_order_by_id(data["symbol"], order_id)
        if order is None:
            raise RuntimeError("entry order not found on account by query - cannot proceed safely")
        if order.filled_qty > data["cumulative_filled_qty"] + 1e-12:
            data = {**data, "cumulative_filled_qty": order.filled_qty}
            self._save(Phase.ENTERING, data)

        if order.status == "FILLED":
            self._save(Phase.PROTECTING, data)
            return self._tick_protecting(data, now_ms)
        if order.status in ("CANCELED", "REJECTED"):
            if data["cumulative_filled_qty"] > 0:
                self._save(Phase.PROTECTING, data)
                return self._tick_protecting(data, now_ms)
            return self._save(Phase.DONE, {**data, "reason": "ENTRY_CLOSED_NO_FILL"})

        if now_ms >= data["expires_ms"] and order.status in ("NEW", "PARTIALLY_FILLED"):
            cancel_result = self._adapter.cancel_order_by_id(data["symbol"], order_id)
            if cancel_result.status == "UNKNOWN":
                return self._read()  # re-check on a later tick; do not assume either outcome
            if cancel_result.filled_qty > data["cumulative_filled_qty"]:
                data = {**data, "cumulative_filled_qty": cancel_result.filled_qty}
            if data["cumulative_filled_qty"] > 0:
                self._save(Phase.PROTECTING, data)
                return self._tick_protecting(data, now_ms)
            return self._save(Phase.DONE, {**data, "reason": "ENTRY_EXPIRED_NO_FILL"})

        return self._read()

    # --- PROTECTING ---

    def _tick_protecting(self, data, now_ms):
        qty = data["cumulative_filled_qty"]
        if qty <= 0:
            raise RuntimeError("PROTECTING phase reached with zero filled quantity - invariant violated")

        if data.get("stop_local_id") is None:
            stop_local_id = f"stop-{data['entry_local_id']}"
            data = {**data, "stop_local_id": stop_local_id}
            self._save(Phase.PROTECTING, data)
            req = OrderRequest(symbol=data["symbol"], side=data["close_side"], position_side=data["position_side"],
                                order_type="STOP_MARKET", quantity=qty, client_id=stop_local_id, stop_price=data["stop_price"])
            try:
                self._coordinator.submit(req)
            except Exception:
                pass

        if data.get("target_local_id") is None:
            target_local_id = f"target-{data['entry_local_id']}"
            data = {**data, "target_local_id": target_local_id}
            self._save(Phase.PROTECTING, data)
            req = OrderRequest(symbol=data["symbol"], side=data["close_side"], position_side=data["position_side"],
                                order_type="TAKE_PROFIT_MARKET", quantity=qty, client_id=target_local_id, stop_price=data["target_price"])
            try:
                self._coordinator.submit(req)
            except Exception:
                pass

        stop_row = self._ledger.get(data["stop_local_id"])
        target_row = self._ledger.get(data["target_local_id"])
        if stop_row["lifecycle"] == state.LIFECYCLE_UNKNOWN or target_row["lifecycle"] == state.LIFECYCLE_UNKNOWN:
            return self._read()  # requires explicit reconciliation before proceeding

        stop_hit = self._order_has_confirmed_fill(data["symbol"], stop_row)
        target_hit = self._order_has_confirmed_fill(data["symbol"], target_row)
        if stop_hit or target_hit:
            data = {**data, "exit_reason": "STOP_HIT" if stop_hit else "TARGET_HIT"}
            self._save(Phase.EXITING, data)
            return self._tick_exiting(data, now_ms)
        return self._read()

    def _order_has_confirmed_fill(self, symbol, row) -> bool:
        if row["order_id"] is None:
            return False
        order = self._adapter.query_order_by_id(symbol, row["order_id"])
        return order is not None and order.status in ("FILLED", "PARTIALLY_FILLED") and order.filled_qty > 0

    # --- EXITING ---

    def _tick_exiting(self, data, now_ms):
        other_role_key = "target_local_id" if data["exit_reason"] == "STOP_HIT" else "stop_local_id"
        other_local_id = data[other_role_key]
        other_row = self._ledger.get(other_local_id)
        if other_row is not None and other_row["order_id"] is not None:
            order = self._adapter.query_order_by_id(data["symbol"], other_row["order_id"])
            if order is not None and order.status in ("NEW", "PARTIALLY_FILLED"):
                cancel_result = self._adapter.cancel_order_by_id(data["symbol"], other_row["order_id"])
                if cancel_result.status == "UNKNOWN":
                    return self._read()  # retry cleanup on a later tick

        open_orders_here = self._adapter.open_orders(data["symbol"])
        if open_orders_here:
            return self._read()  # cleanup still in flight; try again next tick

        return self._save(Phase.DONE, {**data, "reason": data["exit_reason"]})
