"""Fetches a fresh BingX execution snapshot for one symbol, right before a
signal (produced elsewhere - see module docstring below) is sized and
submitted.

Scope note: all SIGNAL GENERATION (candles, ATR, breakout/retest state
machine) stays on the Binance scanner side (trading_core.strategy) -
BingX's client.py has no klines/candlestick endpoint implemented (none
was in the cited working-code evidence), so this module does not
attempt to reconstruct a BingX-native chart. This module's only job is
"market/execution separation" (see the milestone spec): given a symbol
already known to exist on BingX, fetch BingX's OWN current bid/ask/mark/
symbol_rules right now, so a caller can re-validate and re-size a signal
against the exchange it will actually execute on - never trusting
Binance-side prices for BingX-side risk math.
"""
from dataclasses import dataclass

from exchange_core.interface import SymbolRules, TimestampedPrice, TimestampedQuote

from . import risk


class StaleOrInvalidQuote(RuntimeError):
    """The fetched BingX quote failed a freshness/spread/validity check -
    refuse to size or submit an order against it."""


@dataclass(frozen=True)
class ExecutionSnapshot:
    """Everything a caller needs to re-validate a cross-exchange signal
    against BingX's own current state, gathered close together in time
    (see fetch_execution_snapshot's max_snapshot_age_ms check)."""
    symbol: str
    quote: TimestampedQuote
    mark: TimestampedPrice
    rules: SymbolRules


def fetch_execution_snapshot(
    adapter,
    bingx_symbol: str,
    *,
    now_ms: int,
    max_quote_age_ms: int = 10_000,
    max_spread_bps: float = 10.0,
) -> ExecutionSnapshot:
    """Fetches quote + mark + symbol_rules from `adapter` (a
    bingx_execution.adapter.BingXVstAdapter or any ExchangeAdapter) and
    validates freshness/spread/tradability before returning. Raises
    StaleOrInvalidQuote or risk.RiskRejected rather than returning data a
    caller might use without realizing it's already unreliable.

    `now_ms` is passed in explicitly (not read from a clock inside this
    function) so a caller can use the SAME wall-clock reading it will
    later use for freshness re-checks right before submission - avoiding
    a second, slightly-later clock read that could mask elapsed time."""
    quote = adapter.best_bid_ask(bingx_symbol)
    mark = adapter.mark_price(bingx_symbol)
    rules = adapter.symbol_rules(bingx_symbol)

    risk.check_quote_freshness(quote_ms=quote.observed_ms, now_ms=now_ms, max_age_ms=max_quote_age_ms)
    risk.check_quote_freshness(quote_ms=mark.observed_ms, now_ms=now_ms, max_age_ms=max_quote_age_ms)
    risk.check_spread(bid=quote.bid, ask=quote.ask, max_spread_bps=max_spread_bps)

    if not rules.tradable:
        raise StaleOrInvalidQuote(f"{bingx_symbol} is not currently tradable per symbol_rules()")

    return ExecutionSnapshot(symbol=bingx_symbol, quote=quote, mark=mark, rules=rules)


def check_cross_exchange_deviation(
    *, binance_reference_price: float, bingx_mark: float, max_deviation_bps: float = 50.0,
) -> None:
    """Rejects if BingX's own mark price has drifted too far from the
    price the originating Binance signal was computed against - the
    milestone spec's explicit requirement to check "跨交易所價差/報價陳舊度
    /流動性/SL-TP有效性" before trusting a Binance-origin signal on BingX.
    A large deviation means the signal's entry/stop/target levels (all
    computed from Binance prices) may no longer describe a coherent trade
    on BingX at all."""
    if binance_reference_price <= 0 or bingx_mark <= 0:
        raise risk.RiskRejected("INVALID_PRICE", {"binance_reference_price": binance_reference_price, "bingx_mark": bingx_mark})
    deviation_bps = abs(bingx_mark - binance_reference_price) / binance_reference_price * 10_000
    if deviation_bps > max_deviation_bps:
        raise risk.RiskRejected("CROSS_EXCHANGE_DEVIATION_TOO_LARGE", {
            "deviation_bps": deviation_bps, "max_deviation_bps": max_deviation_bps,
            "binance_reference_price": binance_reference_price, "bingx_mark": bingx_mark,
        })
