"""Exchange-neutral contracts for execution adapters.

Nothing in this package knows about Binance or BingX specifically. An
adapter (e.g. bingx_execution/adapter.py) implements ExchangeAdapter by
translating one real exchange's actual, verified API behavior into this
shape. The default for any capability this package cannot describe from
verified documentation is UNSUPPORTED / reject - never "assume it behaves
like some other exchange I've seen."
"""
from .interface import (
    AccountSnapshot,
    Capabilities,
    ExchangeAdapter,
    OrderRequest,
    OrderResult,
    SymbolRules,
    TimestampedPrice,
    TimestampedQuote,
)
from .errors import (
    ExchangeError,
    OrdersLocked,
    UnknownResult,
    UnsupportedCapability,
)

__all__ = [
    "AccountSnapshot", "Capabilities", "ExchangeAdapter", "OrderRequest", "OrderResult", "SymbolRules",
    "TimestampedPrice", "TimestampedQuote",
    "ExchangeError", "OrdersLocked", "UnknownResult", "UnsupportedCapability",
]
