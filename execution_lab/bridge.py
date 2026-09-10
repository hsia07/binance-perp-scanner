"""Causal strategy -> frozen risk-sized plan -> supervised demo controller.

This is a one-plan forward experiment, not a historical-backtest order runner.
Strategy outputs are produced here from validated observations, not arbitrary
AI/scanner JSON. Source/config and full input are recorded before any order.
"""
from dataclasses import asdict
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
from math import lcm

from trading_core.feed import PublicFeed
from trading_core.models import Config, digest
from trading_core.strategy import evaluate
from .client import OrdersLocked, number
from .controller import Plan, positive


class DemoMarketFeed(PublicFeed):
    def __init__(self, client):
        super().__init__()
        self.client = client

    def get(self, path, **params):
        # Use the demo client's fixed origin/allowlist; never PublicFeed.BASE.
        return self.client.request("GET", path, params, signed=False)


def sized_plan(signal, filters, equity, available):
    tick = Decimal(filters["PRICE_FILTER"]["tickSize"])
    if not tick.is_finite() or tick <= 0:
        raise ValueError("invalid price increment")
    long = signal["side"] == "LONG"
    def rounded(value, up):
        return (Decimal(str(value)) / tick).to_integral_value(rounding=ROUND_CEILING if up else ROUND_FLOOR) * tick
    # Limit entry never becomes more aggressive; stops round outward, targets inward.
    entry = rounded(signal["entry"], not long)
    stop = rounded(signal["stop"], not long)
    target = rounded(signal["target"], not long)
    cost = entry * Decimal("0.002")
    risk = abs(entry - stop) + cost
    if entry <= 0 or risk <= 0 or abs(target - entry) - cost <= risk:
        raise ValueError("rounded net reward/risk must exceed one")
    equity, available = Decimal(str(positive(equity))), Decimal(str(positive(available)))
    maximum = min(equity * Decimal("0.0049") / risk, equity * Decimal("0.199") / entry,
                  available * Decimal("0.79") / entry)
    increments = [Decimal(filters[name]["stepSize"]) for name in ("LOT_SIZE", "MARKET_LOT_SIZE")]
    if any(not x.is_finite() or x <= 0 for x in increments):
        raise ValueError("invalid quantity increment")
    scale = 10 ** max(0, *[-x.as_tuple().exponent for x in increments])
    step = Decimal(lcm(*[int(x * scale) for x in increments])) / scale
    quantity = (maximum / step).to_integral_value(rounding=ROUND_FLOOR) * step
    for name in ("LOT_SIZE", "MARKET_LOT_SIZE"):
        quantity = min(quantity, (Decimal(filters[name]["maxQty"]) / step).to_integral_value(rounding=ROUND_FLOOR) * step)
        if quantity < Decimal(filters[name]["minQty"]):
            raise ValueError("risk-sized quantity below exchange minimum")
    if quantity * min(entry, stop) < Decimal(filters["MIN_NOTIONAL"]["notional"]):
        raise ValueError("risk-sized notional below exchange minimum")
    plan = Plan(signal["symbol"], "BUY" if long else "SELL", number(quantity), number(entry), number(stop),
                number(target), signal["expires_ms"])
    plan.validate()
    return plan


class StrategyBridge:
    def __init__(self, controller):
        self.controller = controller
        self.client, self.journal = controller.client, controller.journal
        self.config = Config()  # Fixed research hypothesis; no runtime risk override.

    def observe(self, market):
        if not self.client.orders_enabled:
            raise OrdersLocked("strategy-to-demo writes require explicit enable")
        market.validate()
        now = self.client.clock()
        if market.interval_ms != 3600000 or not 0 <= now - market.quote_ms <= 10000 or not 0 <= now - market.asof_ms <= 10000:
            raise ValueError("fresh 1H market observations required; historical input cannot trade")
        if (market.ask - market.bid) / market.mark * 10000 > 10:
            raise ValueError("spread exceeds strategy entry limit")
        with self.journal.lock():
            state = self.journal.read()
            if state["phase"] != "EMPTY":
                return "EXECUTION_ALREADY_STARTED"
            if state.get("signal"):
                return "SIGNAL_ALREADY_RESERVED"  # No crash-recovery resubmission.
            if state.get("strategy_symbol", market.symbol) != market.symbol:
                raise ValueError("one symbol per strategy experiment")
            if market.asof_ms <= state.get("last_market_ms", 0):
                return "DUPLICATE_OR_OLD_MARKET"
            setup, signal, reason = evaluate(market, state.get("setup"), self.config)
            state.update(strategy_symbol=market.symbol, setup=setup, last_market_ms=market.asof_ms,
                         strategy_config=asdict(self.config), market_input=market.to_dict(), strategy_reason=reason)
            if signal:
                # TTL is anchored to the confirmation close, not delayed observation time.
                signal["expires_ms"] = signal["signal_bar_ms"] + 1 + self.config.order_ttl_ms
                if now >= signal["expires_ms"] or abs(market.mark - signal["entry"]) > signal["atr"]:
                    state["strategy_reason"] = "SIGNAL_STALE_OR_PRICE_MOVED"
                    self.journal.save(state, "STRATEGY_REJECTED")
                    return state["strategy_reason"]
                state["candidate_signal"] = signal
                self.journal.save(state, "STRATEGY_SIGNAL_OBSERVED")
                snap = self.controller._snapshot()
                plan = sized_plan(signal, self.client.filters(market.symbol), snap["equity"], snap["available"])
                state["signal"] = {"id": digest([signal["setup_id"], signal["signal_bar_ms"], signal["strategy_version"]]),
                                   "expires_ms": signal["expires_ms"], "raw": signal, "plan": asdict(plan)}
            self.journal.save(state, "STRATEGY_" + reason)
        if signal:
            # Controller repeats risk/account/expiry checks using fresh exchange data.
            self.controller.start(plan, signal_id=state["signal"]["id"])
            return "STRATEGY_ORDER_SUBMITTED"
        return reason
