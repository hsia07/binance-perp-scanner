"""The mandatory, non-bypassable validation gate applied right before
Controller.start() ever constructs an entry OrderRequest.

Independent review found that strategy_bridge.translate_signal() does
real validation, but a BingxPlan is a plain dataclass - nothing stops a
caller (or a bug) from constructing or mutating one directly and handing
it to Controller.start() without ever going through translate_signal().
The reported repro: a LONG plan with its stop ABOVE entry and target
BELOW entry, and an already-expired expires_ms, still produced a BUY
order - because nothing at the actual send boundary re-checked any of
it; the code only ever relied on a caller following the docstring.

This module re-derives and re-validates EVERYTHING from a FRESH adapter
query taken right now, not whatever was true when the plan was built:
direction/SL-TP geometry, signal expiry, tick/step/min-size quantization
(re-verifying direction and reward:risk again AFTER quantization, since
rounding could in principle push a level the wrong way), and account
permission/position-mode/funds/data-freshness - treating any UNVERIFIED
capability (can_trade/hedge_mode are Optional[bool], None until BingX
evidence proves otherwise - see adapter.py) as NOT permission to trade,
never as an assumed yes.
"""
from dataclasses import replace
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_UP
import math
import time

from . import feed, risk


def _default_clock() -> int:
    return int(time.time() * 1000)


class PlanRejected(RuntimeError):
    def __init__(self, reason_code, detail=None):
        self.reason_code = reason_code
        self.detail = detail
        super().__init__(f"{reason_code}: {detail}")


def _quantize_price(value: float, tick_size: float) -> float:
    if tick_size <= 0:
        raise PlanRejected("INVALID_TICK_SIZE", {"tick_size": tick_size})
    q = (Decimal(str(value)) / Decimal(str(tick_size))).to_integral_value(rounding=ROUND_HALF_UP) * Decimal(str(tick_size))
    return float(q)


def _quantize_qty_down(value: float, step_size: float) -> float:
    """Never rounds UP - matches this project's standing rule (risk.py's
    own size_position): a quantity that can't be met without adding
    unrequested size means reject, not silently round up."""
    if step_size <= 0:
        raise PlanRejected("INVALID_STEP_SIZE", {"step_size": step_size})
    q = (Decimal(str(value)) / Decimal(str(step_size))).to_integral_value(rounding=ROUND_DOWN) * Decimal(str(step_size))
    return float(q)


def validate_plan_before_submission(plan, *, adapter, clock=None, max_quote_age_ms: int = 10_000, max_spread_bps: float = 10.0):
    """Re-validates and re-quantizes `plan` against FRESH BingX data.
    Returns a possibly-adjusted plan (same type, via dataclasses.replace)
    with quantity/entry/stop/target snapped to the symbol's real
    tick/step sizes. Raises PlanRejected - never silently proceeds - on
    any failure. Callers must use the RETURNED plan, not the original,
    for the actual order submission."""
    clock = clock or _default_clock

    if plan.side not in ("BUY", "SELL"):
        raise PlanRejected("INVALID_SIDE", {"side": plan.side})
    if plan.position_side not in ("LONG", "SHORT"):
        raise PlanRejected("INVALID_POSITION_SIDE", {"position_side": plan.position_side})
    if (plan.side == "BUY") != (plan.position_side == "LONG"):
        raise PlanRejected("SIDE_POSITION_SIDE_MISMATCH", {"side": plan.side, "position_side": plan.position_side})

    if not math.isfinite(plan.quantity) or plan.quantity <= 0:
        raise PlanRejected("INVALID_QUANTITY", {"quantity": plan.quantity})
    for name, value in (("entry", plan.entry), ("stop", plan.stop), ("target", plan.target)):
        if not math.isfinite(value) or value <= 0:
            raise PlanRejected("INVALID_PRICE", {"field": name, "value": value})

    if type(plan.expires_ms) is not int:
        raise PlanRejected("INVALID_EXPIRY_TYPE", {"expires_ms": plan.expires_ms})

    # Direction + SL/TP geometry, independent of whatever produced this
    # plan - the exact repro this fix targets: a LONG with stop above
    # entry and target below entry (i.e. SHORT-shaped geometry on a BUY
    # order) must be rejected here even if nothing upstream caught it.
    risk.check_reward_risk(entry_price=plan.entry, stop_price=plan.stop, target_price=plan.target, min_ratio=1.0)
    if plan.position_side == "LONG":
        if not (plan.stop < plan.entry < plan.target):
            raise PlanRejected("GEOMETRY_INCONSISTENT_WITH_POSITION_SIDE", {
                "position_side": "LONG", "stop": plan.stop, "entry": plan.entry, "target": plan.target,
            })
    else:
        if not (plan.target < plan.entry < plan.stop):
            raise PlanRejected("GEOMETRY_INCONSISTENT_WITH_POSITION_SIDE", {
                "position_side": "SHORT", "stop": plan.stop, "entry": plan.entry, "target": plan.target,
            })

    # Fresh market data - never trust a caller-supplied snapshot for the
    # actual send decision. fetch_execution_snapshot already enforces
    # freshness/spread/tradability on its own (raising risk.RiskRejected
    # or feed.StaleOrInvalidQuote respectively) - deliberately not
    # duplicated here, since a second, redundant tradability check after
    # this call could never actually be reached.
    snapshot = feed.fetch_execution_snapshot(
        adapter, plan.symbol, clock=clock, max_quote_age_ms=max_quote_age_ms, max_spread_bps=max_spread_bps,
    )

    # Fresh account state - permission, position mode, funds, and its own
    # data freshness. "Unverified" (None) is treated as NOT permission to
    # trade, never as an assumed yes - see this module's docstring.
    account = adapter.account_snapshot()
    now_ms = clock()
    if now_ms - account.observed_ms > max_quote_age_ms:
        raise PlanRejected("STALE_ACCOUNT_SNAPSHOT", {"observed_ms": account.observed_ms, "now_ms": now_ms})
    if account.can_trade is not True:
        raise PlanRejected("TRADE_PERMISSION_NOT_CONFIRMED", {"can_trade": account.can_trade})
    if adapter.capabilities.hedge_mode and account.hedge_mode is not True:
        raise PlanRejected("HEDGE_MODE_NOT_CONFIRMED", {"hedge_mode": account.hedge_mode})
    if not math.isfinite(account.equity) or account.equity <= 0:
        raise PlanRejected("INVALID_ACCOUNT_EQUITY", {"equity": account.equity})
    if not math.isfinite(account.available) or account.available <= 0:
        raise PlanRejected("INVALID_ACCOUNT_AVAILABLE", {"available": account.available})
    # Second-round review: leverage/margin semantics for a specific
    # symbol are not something this package has a verified field for at
    # all (AccountSnapshot carries no per-symbol leverage) - the one
    # margin-mode capability this package DOES have evidence for
    # (isolated_margin) must be True, or refuse outright rather than
    # silently assume 1x/isolated behavior the sizing math below depends
    # on. If this capability is ever (correctly) demoted to False for a
    # future adapter, this refuses instead of pretending nothing changed.
    if not adapter.capabilities.isolated_margin:
        raise PlanRejected("MARGIN_MODE_NOT_CONFIRMED", {"isolated_margin": adapter.capabilities.isolated_margin})

    # Signal expiry - re-checked here with the freshest possible clock
    # reading (after all the network calls above), and Controller.start()
    # re-checks it again immediately before the actual submit() call.
    if clock() >= plan.expires_ms:
        raise PlanRejected("SIGNAL_EXPIRED", {"now_ms": clock(), "expires_ms": plan.expires_ms})

    rules = snapshot.rules
    entry_q = _quantize_price(plan.entry, rules.tick_size)
    stop_q = _quantize_price(plan.stop, rules.tick_size)
    target_q = _quantize_price(plan.target, rules.tick_size)
    qty_q = _quantize_qty_down(plan.quantity, rules.step_size)

    if qty_q < rules.min_qty:
        raise PlanRejected("BELOW_MIN_QTY", {"quantity": qty_q, "min_qty": rules.min_qty})
    notional = qty_q * entry_q
    if notional < rules.min_notional:
        raise PlanRejected("BELOW_MIN_NOTIONAL", {"notional": notional, "min_notional": rules.min_notional})

    # Second-round review's exact repro: equity=1/available=1 with
    # quantity=1000/entry=100 (a $100,000 notional order) passed every
    # check above - nothing enforced an UPPER bound on order size at all.
    # Reuse risk.py's own caps (the same ones size_position() enforces
    # when IT derives a quantity) to validate a quantity this function
    # did NOT derive itself, since preflight receives an already-sized
    # plan and must verify it fits, not just re-derive a different one.
    notional_frac_equity = notional / account.equity
    if notional_frac_equity > risk.MAX_NOTIONAL_FRACTION_OF_EQUITY:
        raise PlanRejected("NOTIONAL_EXCEEDS_EQUITY_CAP", {
            "notional": notional, "equity": account.equity, "fraction": notional_frac_equity,
            "cap": risk.MAX_NOTIONAL_FRACTION_OF_EQUITY,
        })
    notional_frac_available = notional / account.available
    if notional_frac_available > risk.MAX_NOTIONAL_FRACTION_OF_AVAILABLE:
        raise PlanRejected("NOTIONAL_EXCEEDS_AVAILABLE_CAP", {
            "notional": notional, "available": account.available, "fraction": notional_frac_available,
            "cap": risk.MAX_NOTIONAL_FRACTION_OF_AVAILABLE,
        })
    stop_distance_fraction = abs(entry_q - stop_q) / entry_q
    estimated_stop_cost_fraction = qty_q * entry_q * (stop_distance_fraction + risk.ASSUMED_ENTRY_SLIPPAGE_FRACTION) / account.equity
    if estimated_stop_cost_fraction > risk.MAX_ESTIMATED_STOP_COST_FRACTION:
        raise PlanRejected("ESTIMATED_STOP_COST_EXCEEDS_BUDGET", {
            "estimated_stop_cost_fraction": estimated_stop_cost_fraction, "cap": risk.MAX_ESTIMATED_STOP_COST_FRACTION,
        })

    # Re-verify direction/reward:risk AFTER quantization - rounding could
    # in principle push a level the wrong way for a razor-thin plan.
    risk.check_reward_risk(entry_price=entry_q, stop_price=stop_q, target_price=target_q, min_ratio=1.0)
    if plan.position_side == "LONG":
        if not (stop_q < entry_q < target_q):
            raise PlanRejected("QUANTIZED_GEOMETRY_INCONSISTENT", {"stop": stop_q, "entry": entry_q, "target": target_q})
    else:
        if not (target_q < entry_q < stop_q):
            raise PlanRejected("QUANTIZED_GEOMETRY_INCONSISTENT", {"stop": stop_q, "entry": entry_q, "target": target_q})

    return replace(plan, entry=entry_q, stop=stop_q, target=target_q, quantity=qty_q)
