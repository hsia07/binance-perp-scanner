"""Translates a Binance-origin strategy signal
(trading_core.strategy.evaluate's `plan` return value) into a BingX-ready
order plan.

Per the milestone spec's "market/execution separation" requirement: a
signal computed entirely from Binance candles must never be submitted to
BingX using Binance-side prices or sizing. This module:
  1. maps the Binance symbol to a BingX symbol (bingx_execution.symbol_map)
     and refuses outright if the mapping is unclear;
  2. fetches BingX's OWN live quote/mark/symbol_rules
     (bingx_execution.feed) and refuses on a stale/invalid quote or an
     untradable symbol;
  3. refuses if BingX's mark price has drifted too far from the price the
     signal's levels were computed against (cross-exchange deviation);
  4. re-derives entry/stop/target on BingX's own current mark (preserving
     the strategy's risk/reward geometry, never trusting the Binance
     absolute price levels outright) and re-checks reward:risk;
  5. re-sizes the position from a FRESH BingX account snapshot the caller
     provides, using BingX's own symbol_rules() (tick/step/min sizes) -
     never from a Binance-side balance or contract spec.
"""
from dataclasses import dataclass

from . import feed, risk
from .symbol_map import SymbolMappingError, binance_to_bingx


@dataclass(frozen=True)
class BingxPlan:
    symbol: str          # BingX symbol, e.g. "BTC-USDT"
    side: str            # "BUY" | "SELL"
    position_side: str   # "LONG" | "SHORT"
    quantity: float
    entry: float
    stop: float
    target: float
    expires_ms: int
    setup_id: str
    source_binance_symbol: str


def translate_signal(
    binance_plan: dict,
    *,
    adapter,
    account_equity: float,
    account_available: float,
    clock=None,
    max_deviation_bps: float = 50.0,
    max_quote_age_ms: int = 10_000,
    max_spread_bps: float = 10.0,
    min_reward_risk_ratio: float = 1.0,
) -> BingxPlan:
    """`binance_plan` must have the exact shape trading_core.strategy.
    evaluate() produces: symbol, side ("LONG"/"SHORT"), entry, stop,
    target, expires_ms, setup_id. `account_equity`/`account_available`
    must come from a FRESH adapter.account_snapshot() call the caller
    took itself - passed in explicitly rather than fetched here, so the
    caller controls exactly how fresh that snapshot is (matching this
    package's existing "explicit, caller-owned freshness" discipline).

    This function's output is NOT trusted at face value by
    bingx_execution.controller.Controller.start() - see
    bingx_execution/preflight.py, which independently re-derives and
    re-validates everything from fresh data right before any order is
    actually sent, since nothing stops a caller from constructing or
    mutating a BingxPlan directly without ever calling this function."""
    try:
        bingx_symbol = binance_to_bingx(binance_plan["symbol"])
    except SymbolMappingError as exc:
        raise ValueError(f"cannot translate signal for {binance_plan.get('symbol')!r}: {exc}") from exc

    side = binance_plan["side"]
    if side not in ("LONG", "SHORT"):
        raise ValueError(f"unrecognized strategy side: {side!r}")
    order_side = "BUY" if side == "LONG" else "SELL"

    snapshot = feed.fetch_execution_snapshot(
        adapter, bingx_symbol, clock=clock, max_quote_age_ms=max_quote_age_ms, max_spread_bps=max_spread_bps,
    )

    binance_reference_price = float(binance_plan["entry"])
    feed.check_cross_exchange_deviation(
        binance_reference_price=binance_reference_price, bingx_mark=snapshot.mark.price,
        max_deviation_bps=max_deviation_bps,
    )

    # Preserve the strategy's risk/reward geometry by scaling all three
    # levels by the same ratio (bingx_mark / binance_entry) rather than
    # trusting the Binance absolute price levels - deviation is already
    # bounded above, so this is a small, bounded adjustment onto BingX's
    # own current price, not a re-guess of where the market is.
    price_ratio = snapshot.mark.price / binance_reference_price
    entry = snapshot.mark.price
    stop = float(binance_plan["stop"]) * price_ratio
    target = float(binance_plan["target"]) * price_ratio

    risk.check_reward_risk(entry_price=entry, stop_price=stop, target_price=target, min_ratio=min_reward_risk_ratio)

    sizing = risk.size_position(
        entry_price=entry, stop_price=stop, equity=account_equity, available=account_available,
        step_size=snapshot.rules.step_size, min_qty=snapshot.rules.min_qty, min_notional=snapshot.rules.min_notional,
    )

    return BingxPlan(
        symbol=bingx_symbol,
        side=order_side,
        position_side=side,
        quantity=sizing.quantity,
        entry=entry,
        stop=stop,
        target=target,
        expires_ms=int(binance_plan["expires_ms"]),
        setup_id=str(binance_plan["setup_id"]),
        source_binance_symbol=binance_plan["symbol"],
    )
