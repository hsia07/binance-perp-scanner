"""Binance <-> BingX symbol mapping.

The scanner's strategy signals (trading_core.strategy.evaluate) are
produced entirely from Binance market data and use Binance's bare
BASEQUOTE symbol convention (e.g. "BTCUSDT", no separator - see
trading_core/models.py::Market.validate, which requires
`symbol.isalnum()`). BingX's own client/adapter (this package) uses a
hyphenated BASE-QUOTE convention (e.g. "BTC-USDT" - see
bingx_execution/client.py::valid_symbol's regex and every real endpoint
call in that module).

This is INFERENCE from the two exchanges' documented/observed symbol
shapes, not a verified 1:1 registry - BingX may list a contract under a
different base ticker, a different quote asset, or not at all. Callers
MUST still independently confirm the mapped symbol trades on BingX
(e.g. via BingXVstAdapter.symbol_rules()) before relying on it - this
module only produces a candidate, never a guarantee.
"""

# Quote assets this mapping is confident about. USDT is the only one
# with direct evidence in this package's own client.py docstring
# (every real cross-checked order/account example uses BingX's
# USDT-margined perpetuals). Anything else is refused rather than
# guessed at a split point.
_KNOWN_QUOTE_ASSETS = ("USDT",)


class SymbolMappingError(ValueError):
    """Raised when a symbol cannot be confidently mapped - never guess a
    split point for an unrecognized quote asset suffix."""


def binance_to_bingx(binance_symbol: str) -> str:
    """"BTCUSDT" -> "BTC-USDT". Refuses anything that doesn't cleanly end
    in a known quote asset with a non-empty, all-uppercase-alnum base."""
    if not binance_symbol or not binance_symbol.isalnum() or not binance_symbol.isupper():
        raise SymbolMappingError(f"not a well-formed Binance symbol: {binance_symbol!r}")
    for quote in _KNOWN_QUOTE_ASSETS:
        if binance_symbol.endswith(quote) and len(binance_symbol) > len(quote):
            base = binance_symbol[: -len(quote)]
            if base.isalnum():
                return f"{base}-{quote}"
    raise SymbolMappingError(
        f"cannot map {binance_symbol!r} to a BingX symbol - no recognized quote asset suffix "
        f"(known: {_KNOWN_QUOTE_ASSETS}); refusing to guess a split point"
    )


def bingx_to_binance(bingx_symbol: str) -> str:
    """"BTC-USDT" -> "BTCUSDT". The inverse mapping - used to log/compare
    against the originating Binance signal, never to originate a new
    signal (all signal generation stays on the Binance scanner side)."""
    if not bingx_symbol or "-" not in bingx_symbol:
        raise SymbolMappingError(f"not a well-formed BingX symbol: {bingx_symbol!r}")
    base, _, quote = bingx_symbol.partition("-")
    if not base.isalnum() or not quote.isalnum() or quote not in _KNOWN_QUOTE_ASSETS:
        raise SymbolMappingError(f"cannot map {bingx_symbol!r} back to a Binance symbol")
    return f"{base}{quote}"
