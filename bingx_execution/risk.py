"""Pre-trade risk checks for the BingX execution layer.

Caps mirror the Binance draft's own documented, already-conservative
testnet limits (docs/TESTNET_EXECUTION_GUIDE.md: 0.5% estimated stop
cost, 20% notional-of-equity, 80% of available balance) - reused as
numbers, not as code, since sizing here must go through BingX's own
symbol_rules() (tick/step/minQty/minNotional), not Binance's. Unknown or
zero risk inputs reject rather than silently defaulting to zero risk.
"""
from dataclasses import dataclass
from decimal import Decimal, ROUND_DOWN
from typing import Optional


MAX_ESTIMATED_STOP_COST_FRACTION = 0.005   # of equity
MAX_NOTIONAL_FRACTION_OF_EQUITY = 0.20
MAX_NOTIONAL_FRACTION_OF_AVAILABLE = 0.80
ASSUMED_ENTRY_SLIPPAGE_FRACTION = 0.002    # 0.2% of entry price, added to stop-distance cost estimate


class RiskRejected(RuntimeError):
    def __init__(self, reason_code, detail=None):
        self.reason_code = reason_code
        self.detail = detail
        super().__init__(f"{reason_code}: {detail}")


@dataclass(frozen=True)
class SizingResult:
    quantity: float
    estimated_stop_cost_fraction: float
    notional_fraction_of_equity: float
    notional_fraction_of_available: float


def _round_down_to_step(value: Decimal, step: Decimal) -> Decimal:
    if step <= 0:
        raise ValueError("step must be positive")
    return (value / step).to_integral_value(rounding=ROUND_DOWN) * step


def size_position(
    *,
    entry_price: float,
    stop_price: float,
    equity: float,
    available: float,
    step_size: float,
    min_qty: float,
    min_notional: float,
) -> SizingResult:
    """Quantity is derived from stop distance + assumed slippage, rounded
    DOWN to step_size - never rounded up to satisfy a minimum (per this
    project's standing rule: a minimum that can't be met without adding
    risk means REJECT, not "round up anyway")."""
    if equity <= 0 or available <= 0:
        raise RiskRejected("EMPTY_OR_INVALID_ACCOUNT", {"equity": equity, "available": available})
    if entry_price <= 0 or stop_price <= 0:
        raise RiskRejected("INVALID_PRICE", {"entry_price": entry_price, "stop_price": stop_price})
    if entry_price == stop_price:
        raise RiskRejected("ZERO_STOP_DISTANCE")

    stop_distance_fraction = abs(entry_price - stop_price) / entry_price
    per_unit_risk_fraction = stop_distance_fraction + ASSUMED_ENTRY_SLIPPAGE_FRACTION
    budget = equity * MAX_ESTIMATED_STOP_COST_FRACTION

    raw_qty = Decimal(str(budget)) / (Decimal(str(entry_price)) * Decimal(str(per_unit_risk_fraction)))
    qty = _round_down_to_step(raw_qty, Decimal(str(step_size)))

    notional = float(qty) * entry_price
    if float(qty) < min_qty or notional < min_notional:
        raise RiskRejected("BELOW_EXCHANGE_MINIMUM", {
            "quantity": float(qty), "min_qty": min_qty, "notional": notional, "min_notional": min_notional,
        })

    notional_frac_equity = notional / equity
    notional_frac_available = notional / available
    if notional_frac_equity > MAX_NOTIONAL_FRACTION_OF_EQUITY:
        raise RiskRejected("NOTIONAL_EXCEEDS_EQUITY_CAP", {"fraction": notional_frac_equity, "cap": MAX_NOTIONAL_FRACTION_OF_EQUITY})
    if notional_frac_available > MAX_NOTIONAL_FRACTION_OF_AVAILABLE:
        raise RiskRejected("NOTIONAL_EXCEEDS_AVAILABLE_CAP", {"fraction": notional_frac_available, "cap": MAX_NOTIONAL_FRACTION_OF_AVAILABLE})

    estimated_stop_cost_fraction = float(qty) * entry_price * per_unit_risk_fraction / equity
    if estimated_stop_cost_fraction > MAX_ESTIMATED_STOP_COST_FRACTION:
        # Rounding down to step_size can only ever reduce risk below the
        # raw budget target, so this branch existing at all would signal
        # a bug in the rounding above - kept as a hard invariant check.
        raise RiskRejected("STOP_COST_EXCEEDS_BUDGET_AFTER_ROUNDING", {"fraction": estimated_stop_cost_fraction})

    return SizingResult(
        quantity=float(qty),
        estimated_stop_cost_fraction=estimated_stop_cost_fraction,
        notional_fraction_of_equity=notional_frac_equity,
        notional_fraction_of_available=notional_frac_available,
    )


def check_reward_risk(*, entry_price: float, stop_price: float, target_price: float, min_ratio: float = 1.0) -> None:
    """Reward/risk computed on raw price distance only - fee/slippage
    netting (if desired) is the caller's responsibility using its own
    explicit cost assumptions, never silently folded in here."""
    risk = abs(entry_price - stop_price)
    reward = abs(target_price - entry_price)
    if risk <= 0:
        raise RiskRejected("ZERO_STOP_DISTANCE")
    ratio = reward / risk
    if ratio <= min_ratio:
        raise RiskRejected("REWARD_RISK_TOO_LOW", {"ratio": ratio, "min_ratio": min_ratio})


def check_spread(*, bid: float, ask: float, max_spread_bps: float = 10.0) -> None:
    if bid <= 0 or ask <= 0 or bid > ask:
        raise RiskRejected("INVALID_QUOTE", {"bid": bid, "ask": ask})
    mid = (bid + ask) / 2
    spread_bps = (ask - bid) / mid * 10_000
    if spread_bps > max_spread_bps:
        raise RiskRejected("SPREAD_TOO_WIDE", {"spread_bps": spread_bps, "max_spread_bps": max_spread_bps})


def check_quote_freshness(*, quote_ms: int, now_ms: int, max_age_ms: int = 10_000) -> None:
    age = now_ms - quote_ms
    if age < 0:
        raise RiskRejected("QUOTE_FROM_THE_FUTURE", {"quote_ms": quote_ms, "now_ms": now_ms})
    if age > max_age_ms:
        raise RiskRejected("STALE_QUOTE", {"age_ms": age, "max_age_ms": max_age_ms})
