"""Exchange-neutral error taxonomy. An adapter's job is to translate its
own exchange's specific error codes into exactly these - never let a
caller branch on a raw Binance or BingX error code outside the adapter
that owns that exchange's semantics.
"""


class ExchangeError(RuntimeError):
    """A request reached the exchange and it said no (or the transport
    failed). `native_code` is preserved for audit logging only - callers
    outside the owning adapter must not branch on it.

    `unknown` = True means the outcome of a WRITE (order create/cancel)
    could not be confirmed (timeout, 5xx, disconnect). Per this project's
    standing rule: unknown is never treated as failure and never
    auto-retried by resending the same intent - the caller must query.
    """

    def __init__(self, native_code, *, unknown=False, message=None):
        self.native_code = native_code
        self.unknown = unknown
        super().__init__(message or f"exchange request failed: code={native_code!r} unknown={unknown}")


class OrdersLocked(RuntimeError):
    """Raised by an adapter itself (not the exchange) when a caller tries
    a write without explicit, boolean order-permission having been set at
    construction time. Mirrors execution_lab/client.py's existing
    TESTNET_ORDERS_LOCKED pattern - carried forward unchanged as a
    project-wide safety convention, not something a BingX adapter gets to
    relax."""


class UnsupportedCapability(RuntimeError):
    """Raised when a caller asks an adapter to do something that
    capability discovery (Capabilities, see interface.py) has not
    verified this exchange/adapter actually supports. This is the
    fail-closed default for anything not explicitly proven - see
    Capabilities' own docstring for why every flag defaults to False."""


class UnknownResult(RuntimeError):
    """Raised (never silently swallowed) when an adapter cannot determine
    whether a write succeeded - e.g. a timeout on order placement. The
    caller must persist intent before the call and reconcile by querying
    after seeing this, never resend the same create blindly."""
