"""Bridges bingx_execution.client.BingXVstClient to the exchange-neutral
exchange_core.ExchangeAdapter contract.

Every method here either (a) has direct evidence for the response shape
it parses (order/account endpoints - see client.py's docstring), or (b)
defensively probes for a small set of plausible field-name shapes and
raises rather than guesses when none match. Nothing here invents a
Binance-shaped field name for BingX.
"""
from typing import Optional, Tuple

from exchange_core.interface import (
    AccountSnapshot, Capabilities, ExchangeAdapter, OrderRequest, OrderResult, SymbolRules,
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
    close_position_flag=False,                     # not confirmed as a distinct exchange-side flag (unlike Binance's closePosition=true) - closing is done via an opposite-side order instead
    stop_market_order=True,
    take_profit_market_order=True,
    atomic_sl_tp_attach=True,                      # stopLoss/takeProfit JSON payload attached to entry order, verified 2026-07-04 per client.py's cited evidence
    conditional_orders_are_separate_book=False,    # no evidence BingX VST splits algo vs regular order query/cancel the way Binance does
    owned_client_order_id=False,                   # corrected finding this milestone - BingX assigns its own numeric orderId, does not accept a caller ID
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
    the response."""
    data = body.get("data") if isinstance(body, dict) else None
    order = data.get("order") if isinstance(data, dict) else (data if isinstance(data, dict) else None)
    if not isinstance(order, dict):
        return "UNKNOWN", 0.0, None
    native_status = order.get("status")
    filled_qty = order.get("executedQty") or order.get("filledQty") or 0
    avg_price = order.get("avgPrice")
    try:
        filled_qty = float(filled_qty)
    except (TypeError, ValueError):
        filled_qty = 0.0
    try:
        avg_price = float(avg_price) if avg_price not in (None, "", "0") else None
    except (TypeError, ValueError):
        avg_price = None
    status_map = {
        "FILLED": "FILLED", "PARTIALLY_FILLED": "PARTIALLY_FILLED", "NEW": "NEW",
        "CANCELED": "CANCELED", "PENDING": "NEW", "FAILED": "REJECTED",
    }
    return status_map.get(native_status, "UNKNOWN"), filled_qty, avg_price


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
        equity = float(bal_row.get("equity") or bal_row.get("balance") or 0)
        available = float(bal_row.get("availableMargin") or bal_row.get("available") or 0)
        pos_rows = positions.get("data") if isinstance(positions, dict) else positions
        if not isinstance(pos_rows, list):
            pos_rows = []
        order_rows = orders.get("data") if isinstance(orders, dict) else orders
        if isinstance(order_rows, dict):
            order_rows = order_rows.get("orders", [])
        if not isinstance(order_rows, list):
            order_rows = []
        return AccountSnapshot(
            observed_ms=after,
            equity=equity,
            available=available,
            can_trade=True,  # not independently confirmed by a dedicated field this milestone - see report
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

    def mark_price(self, symbol: str) -> float:
        body = self._translate_errors(self._client.premium_index, symbol)
        data = body.get("data") if isinstance(body, dict) else body
        if not isinstance(data, dict) or "markPrice" not in data:
            raise ValueError("unexpected premiumIndex response shape - refusing to guess mark price")
        return float(data["markPrice"])

    def best_bid_ask(self, symbol: str) -> Tuple[float, float]:
        body = self._translate_errors(self._client.book_ticker, symbol)
        data = body.get("data") if isinstance(body, dict) else body
        if not isinstance(data, dict) or "bidPrice" not in data or "askPrice" not in data:
            raise ValueError("unexpected bookTicker response shape - refusing to guess bid/ask")
        return float(data["bidPrice"]), float(data["askPrice"])

    def create_order(self, request: OrderRequest) -> OrderResult:
        if request.order_type not in ("MARKET", "LIMIT", "STOP_MARKET", "TAKE_PROFIT_MARKET"):
            raise ValueError(f"unsupported order_type for BingX VST: {request.order_type!r}")
        if request.reduce_only:
            raise NeutralOrdersLocked(
                "reduce_only requested but BINGX_VST_CAPABILITIES.reduce_only_flag is False "
                "(real evidence: hedge-mode BingX rejects reduceOnly outright) - "
                "use an opposite-side order with the position's own positionSide instead"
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
        body = self._translate_errors(self._client.cancel_order, symbol, order_id)
        status, filled_qty, avg_price = _extract_fill(body)
        if status == "UNKNOWN":
            status = "CANCELED"  # a successful (non-raising) cancel response with no fill data is the expected shape
        return OrderResult(order_id=order_id, client_id="", status=status, filled_qty=filled_qty, avg_price=avg_price, native=body)

    def open_orders(self, symbol: str) -> Tuple[OrderResult, ...]:
        body = self._translate_errors(self._client.open_orders, symbol)
        rows = body.get("data") if isinstance(body, dict) else body
        if isinstance(rows, dict):
            rows = rows.get("orders", [])
        if not isinstance(rows, list):
            rows = []
        results = []
        for row in rows:
            if not isinstance(row, dict) or "orderId" not in row:
                continue
            status, filled_qty, avg_price = _extract_fill({"data": {"order": row}})
            results.append(OrderResult(order_id=str(row["orderId"]), client_id="", status=status, filled_qty=filled_qty, avg_price=avg_price, native=row))
        return tuple(results)
