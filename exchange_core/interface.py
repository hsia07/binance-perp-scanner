"""The exchange-neutral contract every adapter (BingX, and the existing
Binance-demo execution_lab, if it is ever migrated onto this contract)
must implement.

Design rule this whole package follows: a capability is UNSUPPORTED
unless a specific adapter has verified evidence for it (official docs,
or a working-code + log cross-check like the BingX VST evidence this
milestone gathered). Nothing here assumes "it probably works like
Binance" - see Capabilities below.
"""
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Optional, Tuple


@dataclass(frozen=True)
class Capabilities:
    """Every flag defaults to False. An adapter sets a flag True only for
    a capability it has concrete, citable evidence for (official doc
    section, or - where official docs were unreachable - a verified
    working-code + real-log cross-check, explicitly logged as such in the
    adapter's own module docstring). A caller (risk/controller layer)
    MUST check the relevant flag before relying on exchange-side behavior
    and raise UnsupportedCapability rather than silently hoping the
    exchange happens to behave like some other one.
    """
    hedge_mode: bool = False                  # exchange can hold independent LONG and SHORT on one symbol
    one_way_mode: bool = False                 # exchange supports a single net position per symbol
    isolated_margin: bool = False
    cross_margin: bool = False
    reduce_only_flag: bool = False             # exchange honors an explicit reduce-only order flag
    close_position_flag: bool = False          # exchange supports "close the whole position" semantics distinct from reduce-only
    stop_market_order: bool = False
    take_profit_market_order: bool = False
    # sl_tp_attach_request_accepted vs atomic_sl_tp_attach are deliberately
    # separate, differently-strong claims - conflating them was a real
    # mistake caught in external review (see docs/BINGX_ADAPTER_STATUS.md).
    # "request accepted" only means the create-order endpoint does not
    # reject a stopLoss/takeProfit parameter attached to an entry order.
    # "atomic attach" means there is actual evidence of no unprotected
    # window between fill and SL/TP becoming active - a caller needing
    # genuine atomic protection must check atomic_sl_tp_attach, never
    # infer it from sl_tp_attach_request_accepted alone.
    sl_tp_attach_request_accepted: bool = False
    atomic_sl_tp_attach: bool = False
    conditional_orders_are_separate_book: bool = False  # exchange tracks stop/algo orders in a separate query/cancel surface from regular orders
    owned_client_order_id: bool = False        # exchange accepts and echoes back a caller-supplied client order id
    order_query_by_client_id: bool = False
    user_data_stream: bool = False             # exchange has a private WebSocket for order/account push updates
    partial_fill_reporting: bool = False        # exchange reports cumulative filled quantity on a still-open order


@dataclass(frozen=True)
class SymbolRules:
    """Same field shape as trading_core.models.Market's own tick/step/min
    fields, deliberately - so a mapper from this to that struct is a
    straight rename, not a redesign."""
    symbol: str
    tick_size: float
    step_size: float
    min_qty: float
    min_notional: float
    quote_asset: str
    contract_type: str
    tradable: bool


@dataclass(frozen=True)
class TimestampedPrice:
    """observed_ms is when THIS adapter retrieved the value (its own local
    clock), not necessarily an exchange-supplied per-quote timestamp
    (whether an exchange even returns one is adapter/evidence-specific -
    see the owning adapter's module docstring). Still sufficient for a
    freshness check against local wall-clock elapsed time."""
    observed_ms: int
    price: float


@dataclass(frozen=True)
class TimestampedQuote:
    observed_ms: int
    bid: float
    ask: float


@dataclass(frozen=True)
class AccountSnapshot:
    observed_ms: int
    equity: float
    available: float
    can_trade: Optional[bool]       # None = permission to trade could not be independently confirmed from any response field - caller must treat None as "cannot verify", never as True
    hedge_mode: Optional[bool]      # None = adapter could not determine this (never guess)
    positions: Tuple[dict, ...]     # raw, adapter-native position rows - caller must not assume a Binance shape
    open_orders: Tuple[dict, ...]
    open_conditional_orders: Tuple[dict, ...] = ()


@dataclass(frozen=True)
class OrderRequest:
    """`client_id` is this CALLER's own local tracking key, persisted by
    the caller BEFORE the create call ("intent before send"). Whether the
    underlying exchange accepts/echoes it back is capability-dependent
    (Capabilities.owned_client_order_id) - if False (as verified for
    BingX this milestone: the real client this was built from assigns its
    own numeric order ID and never accepts a caller ID), the adapter must
    NOT send this field to the exchange and must document that an UNKNOWN
    create-order outcome cannot be re-identified by client_id alone -
    only by the caller's own local intent record plus an account
    reconciliation pass."""
    symbol: str
    side: str                        # "BUY" | "SELL" - neutral, adapters translate to their own enum if different
    position_side: Optional[str]     # "LONG" | "SHORT" | None (one-way mode)
    order_type: str                  # "MARKET" | "LIMIT" | "STOP_MARKET" | "TAKE_PROFIT_MARKET"
    quantity: float
    client_id: str
    price: Optional[float] = None
    stop_price: Optional[float] = None
    reduce_only: bool = False
    close_position: bool = False
    time_in_force: Optional[str] = None


@dataclass(frozen=True)
class OrderResult:
    """`native_status`/`native` are kept for audit logging - callers
    outside the owning adapter must branch on `status` only, which is
    restricted to this fixed, exchange-neutral vocabulary."""
    STATUSES = frozenset({"NEW", "FILLED", "PARTIALLY_FILLED", "CANCELED", "REJECTED", "UNKNOWN"})

    order_id: Optional[str]
    client_id: str
    status: str
    filled_qty: float
    avg_price: Optional[float]
    native_status: Optional[str] = None
    native: Optional[dict] = field(default=None, repr=False)

    def __post_init__(self):
        if self.status not in self.STATUSES:
            raise ValueError(f"non-neutral order status: {self.status!r}")


class ExchangeAdapter(ABC):
    """One instance = one exchange, one environment (e.g. BingX VST). An
    adapter must never silently fall back to a different environment than
    the one it was constructed for."""

    @property
    @abstractmethod
    def environment(self) -> str:
        """A fixed, human-readable identity string, e.g. "BINGX_VST" -
        used for audit logging and for account-fingerprint isolation
        (never for branching trading logic)."""

    @property
    @abstractmethod
    def capabilities(self) -> Capabilities:
        ...

    @abstractmethod
    def server_time_ms(self) -> int:
        ...

    @abstractmethod
    def account_snapshot(self) -> AccountSnapshot:
        ...

    @abstractmethod
    def symbol_rules(self, symbol: str) -> SymbolRules:
        ...

    @abstractmethod
    def mark_price(self, symbol: str) -> TimestampedPrice:
        ...

    @abstractmethod
    def best_bid_ask(self, symbol: str) -> TimestampedQuote:
        ...

    @abstractmethod
    def create_order(self, request: OrderRequest) -> OrderResult:
        ...

    @abstractmethod
    def query_order(self, symbol: str, client_id: str) -> Optional[OrderResult]:
        """Returns None only if the adapter's exchange has confirmed the
        order does not exist (not for a query failure - that must raise)."""

    @abstractmethod
    def cancel_order(self, symbol: str, client_id: str) -> OrderResult:
        ...

    @abstractmethod
    def open_orders(self, symbol: str) -> Tuple[OrderResult, ...]:
        ...
