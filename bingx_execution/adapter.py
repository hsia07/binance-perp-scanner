"""Bridges bingx_execution.client.BingXVstClient to the exchange-neutral
exchange_core.ExchangeAdapter contract.

Every method here either (a) has direct evidence for the response shape
it parses (order/account endpoints - see client.py's docstring), or (b)
defensively probes for a small set of plausible field-name shapes and
raises rather than guesses when none match. Nothing here invents a
Binance-shaped field name for BingX.
"""
import math
from typing import Optional, Tuple

from exchange_core.interface import (
    AccountSnapshot, Capabilities, ExchangeAdapter, OrderRequest, OrderResult, SymbolRules,
    TimestampedPrice, TimestampedQuote,
)
from exchange_core.errors import ExchangeError as NeutralExchangeError, OrdersLocked as NeutralOrdersLocked

from . import client as bingx_client


# Evidence-graded capability declaration - see exchange_core.interface.
# Capabilities' own docstring: every flag defaults False; a flag is True
# here ONLY where bingx_execution/client.py's own module docstring cites
# concrete evidence for it.
BINGX_VST_CAPABILITIES = Capabilities(
    hedge_mode=True,                              # positionSide LONG/SHORT observed in real fills
    one_way_mode=False,                            # not exercised by the evidence gathered - left False, not assumed
    isolated_margin=True,                          # adjustMargin/positionMargin endpoint observed with real addResultCode=0
    cross_margin=False,                            # not exercised - left False
    reduce_only_flag=False,                        # real evidence shows hedge-mode BingX REJECTS reduceOnly outright - do not offer it
    close_position_flag=False,                     # not confirmed as a distinct exchange-side flag (unlike Binance's closePosition=true) - closing is done via an opposite-side order instead; create_order() rejects request.close_position=True outright rather than silently sending an ordinary order (PR #5 blocker 4)
    stop_market_order=True,
    take_profit_market_order=True,
    # PR #5 blocker 7 corrected a real mischaracterization here: the prior
    # version set a single atomic_sl_tp_attach=True flag from evidence that
    # only shows the create-order endpoint ACCEPTS a stopLoss/takeProfit
    # parameter without erroring - that is not proof the exchange applies
    # the protection atomically (no gap between fill and protection). Split
    # into the two capabilities exchange_core.interface.Capabilities now
    # defines; only the weaker one is evidenced.
    sl_tp_attach_request_accepted=True,            # request-shape evidence only - see client.py's cited log cross-check
    atomic_sl_tp_attach=False,                     # NOT independently verified - do not rely on this for real protection
    conditional_orders_are_separate_book=False,    # no evidence BingX VST splits algo vs regular order query/cancel the way Binance does
    # owned_client_order_id: PR #5 blocker 7 also corrected this one. The
    # real evidence is that the OLD bingx-vst-client.js code never USED a
    # caller-supplied client-order-id field - that shows the field was not
    # exercised, not that BingX would reject one. Absence of use is not
    # evidence of absence of support. Left False per this package's
    # fail-closed default (nothing here relies on it), but the reason is
    # "unverified", not "confirmed unsupported".
    owned_client_order_id=False,
    order_query_by_client_id=False,
    user_data_stream=False,                        # not attempted this milestone
    partial_fill_reporting=False,                  # not confirmed from evidence gathered
)


def _extract_order_id(body: dict) -> Optional[str]:
    """Defensive probe over plausible response shapes. Returns None
    (never a guessed string) if nothing matches - callers must treat that
    as UNKNOWN, not as "no order was created"."""
    if not isinstance(body, dict):
        return None
    candidates = []
    data = body.get("data")
    if isinstance(data, dict):
        order = data.get("order")
        if isinstance(order, dict) and "orderId" in order:
            candidates.append(order["orderId"])
        if "orderId" in data:
            candidates.append(data["orderId"])
    if "orderId" in body:
        candidates.append(body["orderId"])
    for c in candidates:
        if c is not None and str(c).strip():
            return str(c)
    return None


def _extract_fill(body: dict) -> Tuple[str, float, Optional[float]]:
    """Returns (neutral_status, filled_qty, avg_price). Falls back to
    UNKNOWN/0.0/None rather than inventing a fill that wasn't confirmed in
    the response.

    Independent review found this previously silently coerced an
    unparseable or non-finite filled quantity into 0.0 (via a bare
    `except: filled_qty = 0.0`) - "couldn't parse" is NOT the same fact as
    "confirmed zero", and treating a garbage quantity as a confirmed zero
    fill could badly under-report real exposure. It also never checked
    that `status` and `filled_qty` were mutually consistent (e.g. a
    response literally claiming status=FILLED with filled_qty=0, or
    status=NEW with a nonzero filled_qty) - such a response is
    self-contradictory and must not be silently accepted as either fact."""
    data = body.get("data") if isinstance(body, dict) else None
    order = data.get("order") if isinstance(data, dict) else (data if isinstance(data, dict) else None)
    if not isinstance(order, dict):
        return "UNKNOWN", 0.0, None
    native_status = order.get("status")
    status_map = {
        "FILLED": "FILLED", "PARTIALLY_FILLED": "PARTIALLY_FILLED", "NEW": "NEW",
        "CANCELED": "CANCELED", "PENDING": "NEW", "FAILED": "REJECTED",
    }
    status = status_map.get(native_status, "UNKNOWN")

    raw_filled = order.get("executedQty", order.get("filledQty"))
    if raw_filled is None:
        filled_qty = 0.0
    else:
        try:
            filled_qty = float(raw_filled)
        except (TypeError, ValueError):
            filled_qty = None
        else:
            if not math.isfinite(filled_qty) or filled_qty < 0:
                filled_qty = None
    if filled_qty is None:
        # Unparseable/non-finite/negative - fail closed to UNKNOWN
        # regardless of what `status` claimed; never treat "couldn't
        # parse" as "confirmed zero".
        return "UNKNOWN", 0.0, None
    if status in ("FILLED", "PARTIALLY_FILLED") and filled_qty <= 0:
        # Self-contradictory: a fill status with no actual quantity.
        return "UNKNOWN", 0.0, None
    if status == "NEW" and filled_qty > 0:
        # Self-contradictory: NEW normally means zero fill.
        return "UNKNOWN", 0.0, None

    avg_price = order.get("avgPrice")
    try:
        avg_price = float(avg_price) if avg_price not in (None, "", "0") else None
    except (TypeError, ValueError):
        avg_price = None
    else:
        if avg_price is not None and (not math.isfinite(avg_price) or avg_price <= 0):
            avg_price = None
    return status, filled_qty, avg_price


class BingXVstAdapter(ExchangeAdapter):
    """One instance == one BingX VST account (one API key pair)."""

    def __init__(self, low_level_client: "bingx_client.BingXVstClient"):
        self._client = low_level_client

    @property
    def environment(self) -> str:
        return self._client.environment

    @property
    def capabilities(self) -> Capabilities:
        return BINGX_VST_CAPABILITIES

    @property
    def account_fingerprint(self) -> str:
        """Used by bingx_execution.coordinator.Coordinator to verify it is
        never pointed at a ledger belonging to a different account."""
        return self._client.account_fingerprint

    def _now_ms(self) -> int:
        """Local wall-clock time of this observation - NOT necessarily an
        exchange-supplied per-quote timestamp (see TimestampedPrice's own
        docstring; BingX's premiumIndex/bookTicker response shape for a
        per-quote timestamp field is unverified per client.py)."""
        return int(round(self._client.clock()))

    def _translate_errors(self, fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except bingx_client.ExchangeError as exc:
            raise NeutralExchangeError(exc.code, unknown=exc.unknown) from exc
        except bingx_client.OrdersLocked as exc:
            raise NeutralOrdersLocked(str(exc)) from exc

    def server_time_ms(self) -> int:
        return self._translate_errors(self._client.server_time_ms)

    def account_snapshot(self) -> AccountSnapshot:
        before = self.server_time_ms()
        balance = self._translate_errors(self._client.balance)
        positions = self._translate_errors(self._client.positions)
        orders = self._translate_errors(self._client.open_orders)
        after = self.server_time_ms()
        if after - before > 5000:
            raise ValueError("account snapshot collection exceeded 5 seconds")
        bal_data = balance.get("data") if isinstance(balance, dict) else None
        bal_row = bal_data.get("balance") if isinstance(bal_data, dict) else bal_data
        if not isinstance(bal_row, dict):
            raise ValueError("unexpected balance response shape - refusing to guess equity")
        # Independent review found `x.get("equity") or x.get("balance") or 0`
        # silently replaces a genuine, meaningful equity of 0.0 with
        # whichever OTHER field happens to be truthy (0.0 is falsy in
        # Python, so `or` treats "really is zero" the same as "field is
        # absent") - a real equity of exactly zero must be reported as
        # zero, never silently swapped for a possibly-stale `balance`
        # value. Use explicit presence checks instead.
        equity_raw = bal_row.get("equity")
        if equity_raw is None:
            equity_raw = bal_row.get("balance")
        if equity_raw is None:
            raise ValueError("balance response has neither 'equity' nor 'balance' field - refusing to guess")
        equity = float(equity_raw)
        if not math.isfinite(equity):
            raise ValueError(f"non-finite equity in balance response: {equity_raw!r}")
        available_raw = bal_row.get("availableMargin")
        if available_raw is None:
            available_raw = bal_row.get("available")
        if available_raw is None:
            raise ValueError("balance response has neither 'availableMargin' nor 'available' field - refusing to guess")
        available = float(available_raw)
        if not math.isfinite(available):
            raise ValueError(f"non-finite available balance in balance response: {available_raw!r}")
        # PR #5 blocker 2: malformed/absent positions or open-orders data
        # must be REJECTED, never quietly turned into an empty account -
        # a caller that can't tell "verified empty" from "response was
        # garbage" could act as if there is nothing to protect when there
        # actually is.
        pos_rows = positions.get("data") if isinstance(positions, dict) else positions
        if not isinstance(pos_rows, list):
            raise ValueError("unexpected positions response shape - refusing to treat as an empty position list")
        for row in pos_rows:
            # Independent review found `[{}]` (a row with no recognizable
            # fields at all) passed through silently - the only field this
            # package's evidence actually confirms for a position row is
            # "symbol" (see client.py's docstring); a row missing even
            # that is not a position this code can reason about at all.
            if not isinstance(row, dict) or "symbol" not in row:
                raise ValueError(f"unexpected position row shape - refusing to silently accept: {row!r}")
            # Second-round review: a malformed/garbled symbol string must
            # also be rejected outright, not silently compared against a
            # target symbol as if it were trustworthy data.
            try:
                bingx_client.valid_symbol(row["symbol"])
            except (ValueError, TypeError) as exc:
                raise ValueError(f"position row has an invalid symbol {row.get('symbol')!r}: {exc}") from exc
        order_rows = orders.get("data") if isinstance(orders, dict) else orders
        if isinstance(order_rows, dict):
            order_rows = order_rows.get("orders")
        if not isinstance(order_rows, list):
            raise ValueError("unexpected open_orders response shape - refusing to treat as an empty order list")
        return AccountSnapshot(
            observed_ms=after,
            equity=equity,
            available=available,
            # PR #5 blocker 2: no response field here has been confirmed to
            # carry a real trade-permission flag - hardcoding True asserted
            # a fact never actually established. None = genuinely unknown;
            # a caller planning to risk real capital must treat None the
            # same as "cannot trade", never as "assume yes".
            can_trade=None,
            hedge_mode=None,  # not confirmed from an account-config-equivalent response this milestone
            positions=tuple(pos_rows),
            open_orders=tuple(order_rows),
        )

    def symbol_rules(self, symbol: str) -> SymbolRules:
        body = self._translate_errors(self._client.contracts)
        rows = body.get("data") if isinstance(body, dict) else body
        if not isinstance(rows, list):
            raise ValueError("unexpected contracts response shape - refusing to guess symbol rules")
        matches = [r for r in rows if isinstance(r, dict) and r.get("symbol") == symbol]
        if len(matches) != 1:
            raise ValueError(f"symbol {symbol!r} not found or ambiguous in contracts response")
        row = matches[0]
        try:
            return SymbolRules(
                symbol=symbol,
                tick_size=float(row["tickSize"]),
                step_size=float(row["stepSize" if "stepSize" in row else "quantityPrecision"]) if "stepSize" in row else float(10 ** -int(row["quantityPrecision"])),
                min_qty=float(row.get("minQty", row.get("tradeMinQuantity", 0)) or 0),
                min_notional=float(row.get("minNotional", row.get("tradeMinUSDT", 0)) or 0),
                quote_asset=str(row.get("quoteCoin") or row.get("asset") or ""),
                contract_type=str(row.get("contractType") or ""),
                tradable=bool(row.get("status") in (1, "1", "TRADING", "TRADING_OPEN") or row.get("apiStateOpen") is True),
            )
        except KeyError as exc:
            raise ValueError(f"contracts response missing expected field: {exc}") from exc

    def mark_price(self, symbol: str) -> TimestampedPrice:
        body = self._translate_errors(self._client.premium_index, symbol)
        data = body.get("data") if isinstance(body, dict) else body
        if not isinstance(data, dict) or "markPrice" not in data:
            raise ValueError("unexpected premiumIndex response shape - refusing to guess mark price")
        # PR #5 blocker 6: the neutral market-data interface previously
        # returned a bare float with no timestamp at all, so a caller had
        # no way to apply risk.check_quote_freshness() even in principle.
        return TimestampedPrice(observed_ms=self._now_ms(), price=float(data["markPrice"]))

    def best_bid_ask(self, symbol: str) -> TimestampedQuote:
        body = self._translate_errors(self._client.book_ticker, symbol)
        data = body.get("data") if isinstance(body, dict) else body
        if not isinstance(data, dict) or "bidPrice" not in data or "askPrice" not in data:
            raise ValueError("unexpected bookTicker response shape - refusing to guess bid/ask")
        return TimestampedQuote(observed_ms=self._now_ms(), bid=float(data["bidPrice"]), ask=float(data["askPrice"]))

    def create_order(self, request: OrderRequest) -> OrderResult:
        if request.order_type not in ("MARKET", "LIMIT", "STOP_MARKET", "TAKE_PROFIT_MARKET"):
            raise ValueError(f"unsupported order_type for BingX VST: {request.order_type!r}")
        if request.reduce_only:
            raise NeutralOrdersLocked(
                "reduce_only requested but BINGX_VST_CAPABILITIES.reduce_only_flag is False "
                "(real evidence: hedge-mode BingX rejects reduceOnly outright) - "
                "use an opposite-side order with the position's own positionSide instead"
            )
        if request.close_position:
            # PR #5 blocker 4: the prior version silently ignored
            # close_position=True and forwarded an ordinary opposite-side
            # order - which is NOT the same thing (an ordinary order sized
            # wrong, or racing a concurrent fill, can leave a residual
            # position instead of closing it). BingX has no confirmed
            # distinct close-the-whole-position semantics (see
            # capabilities.close_position_flag), so this is refused
            # outright rather than silently downgraded.
            raise NeutralOrdersLocked(
                "close_position requested but BINGX_VST_CAPABILITIES.close_position_flag is False - "
                "BingX has no confirmed distinct close-position semantics; an ordinary opposite-side "
                "order is NOT equivalent and would not guarantee the position is actually closed"
            )
        payload = {
            "side": request.side,
            "positionSide": request.position_side,
            "type": request.order_type,
            "quantity": bingx_client.number(request.quantity),
        }
        if request.order_type == "LIMIT":
            if request.price is None:
                raise ValueError("price is required for LIMIT orders")
            payload["price"] = bingx_client.number(request.price)
            if request.time_in_force:
                payload["timeInForce"] = request.time_in_force
        if request.order_type in ("STOP_MARKET", "TAKE_PROFIT_MARKET"):
            if request.stop_price is None:
                raise ValueError(f"stop_price is required for {request.order_type} orders")
            payload["stopPrice"] = bingx_client.number(request.stop_price)
        body = self._translate_errors(self._client.create_order, request.symbol, payload)
        order_id = _extract_order_id(body)
        status, filled_qty, avg_price = _extract_fill(body)
        if order_id is None:
            # A response arrived but this adapter could not find a
            # recognizable order id in it - fail closed to UNKNOWN rather
            # than pretend the create didn't happen or invent an id.
            status = "UNKNOWN"
        return OrderResult(
            order_id=order_id, client_id=request.client_id, status=status,
            filled_qty=filled_qty, avg_price=avg_price, native=body,
        )

    def query_order(self, symbol: str, client_id: str) -> Optional[OrderResult]:
        raise NeutralOrdersLocked(
            "query_order(symbol, client_id) is not usable for BingX VST: "
            "capabilities.order_query_by_client_id is False. Use query_order_by_id(symbol, order_id) instead - "
            "the caller must have persisted the order_id from the create_order() OrderResult."
        )

    def query_order_by_id(self, symbol: str, order_id: str) -> Optional[OrderResult]:
        body = self._translate_errors(self._client.query_order, symbol, order_id)
        if body is None:
            return None
        status, filled_qty, avg_price = _extract_fill(body)
        return OrderResult(order_id=order_id, client_id="", status=status, filled_qty=filled_qty, avg_price=avg_price, native=body)

    def cancel_order(self, symbol: str, client_id: str) -> OrderResult:
        raise NeutralOrdersLocked(
            "cancel_order(symbol, client_id) is not usable for BingX VST: "
            "capabilities.order_query_by_client_id is False. Use cancel_order_by_id(symbol, order_id) instead."
        )

    def cancel_order_by_id(self, symbol: str, order_id: str) -> OrderResult:
        """PR #5 blocker 3: the prior version treated ANY non-raising
        cancel response as proof of cancellation, upgrading UNKNOWN to
        CANCELED purely because the call didn't throw - reproduced by an
        offline `{"code": 0, "data": {}}` response, which carries no
        order-status field at all. A non-raising response is not the same
        as authoritative confirmation. This version only reports a
        terminal status the cancel response itself actually contains; for
        anything else, it queries the order directly afterward and reports
        a terminal status ONLY if that query confirms one. Any other
        outcome (query also inconclusive, order not found, order still
        open) is reported as UNKNOWN - uncertainty is preserved, never
        resolved by assumption."""
        body = self._translate_errors(self._client.cancel_order, symbol, order_id)
        status, filled_qty, avg_price = _extract_fill(body)
        if status in ("CANCELED", "FILLED"):
            return OrderResult(order_id=order_id, client_id="", status=status, filled_qty=filled_qty, avg_price=avg_price, native=body)
        queried = self._translate_errors(self._client.query_order, symbol, order_id)
        if queried is not None:
            q_status, q_filled_qty, q_avg_price = _extract_fill(queried)
            if q_status in ("CANCELED", "FILLED"):
                return OrderResult(order_id=order_id, client_id="", status=q_status, filled_qty=q_filled_qty, avg_price=q_avg_price, native=queried)
        # queried is None (BingX's "order not found") is itself ambiguous
        # here - it could mean already-purged-after-cancel, or something
        # else entirely - so it does NOT get treated as confirmed CANCELED.
        return OrderResult(order_id=order_id, client_id="", status="UNKNOWN", filled_qty=filled_qty, avg_price=avg_price, native=body)

    def open_orders(self, symbol: str) -> Tuple[OrderResult, ...]:
        body = self._translate_errors(self._client.open_orders, symbol)
        rows = body.get("data") if isinstance(body, dict) else body
        if isinstance(rows, dict):
            rows = rows.get("orders")
        # PR #5 blocker 2: an unrecognized response shape (rows isn't a
        # list at all) must be REJECTED, not silently treated as "no open
        # orders" - a reconciliation pass relying on this to know whether
        # a position/order exists must never be fooled by a malformed
        # response into thinking the account is clear.
        if not isinstance(rows, list):
            raise ValueError("unexpected open_orders response shape - refusing to treat as an empty order list")
        results = []
        for row in rows:
            if not isinstance(row, dict) or "orderId" not in row:
                # Also blocker 2: a row that doesn't match the expected
                # shape must not be silently dropped - a dropped row is a
                # real open order this adapter failed to report on.
                raise ValueError(f"unexpected open order row shape - refusing to silently drop it: {row!r}")
            status, filled_qty, avg_price = _extract_fill({"data": {"order": row}})
            results.append(OrderResult(order_id=str(row["orderId"]), client_id="", status=status, filled_qty=filled_qty, avg_price=avg_price, native=row))
        return tuple(results)
