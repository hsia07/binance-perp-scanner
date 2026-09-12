"""Forward-paper-only BingX VST wrapper.

Extends the reviewed core without weakening its fail-closed defaults. The base
client remains hard-locked to https://open-api-vst.bingx.com. This wrapper adds
current documented VST mode/margin/leverage/test-order endpoints and only reports
can_trade=True after a successful no-fill /order/test probe in this process.
"""
from __future__ import annotations

from dataclasses import replace

from exchange_core.interface import SymbolRules
from .client import BingXVstClient, valid_symbol
from .adapter import BingXVstAdapter


class ForwardVstClient(BingXVstClient):
    _ALLOWED = {
        "GET": set(BingXVstClient._ALLOWED["GET"]) | {
            "/openApi/swap/v1/positionSide/dual",
            "/openApi/swap/v2/trade/marginType",
            "/openApi/swap/v2/trade/leverage",
        },
        "POST": set(BingXVstClient._ALLOWED["POST"]) | {
            "/openApi/swap/v2/trade/order/test",
            "/openApi/swap/v1/positionSide/dual",
            "/openApi/swap/v2/trade/marginType",
            "/openApi/swap/v2/trade/leverage",
        },
        "DELETE": set(BingXVstClient._ALLOWED["DELETE"]),
    }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._trade_permission_verified = False

    @property
    def trade_permission_verified(self) -> bool:
        return self._trade_permission_verified

    @staticmethod
    def _bool_value(value) -> bool:
        if type(value) is bool:
            return value
        if isinstance(value, str) and value.strip().lower() in {"true", "false"}:
            return value.strip().lower() == "true"
        raise ValueError("unexpected boolean response value")

    def position_mode(self) -> bool:
        body = self.request("GET", "/openApi/swap/v1/positionSide/dual")
        data = body.get("data") if isinstance(body, dict) else None
        if not isinstance(data, dict) or "dualSidePosition" not in data:
            raise ValueError("unexpected position-mode response shape")
        return self._bool_value(data["dualSidePosition"])

    def set_position_mode(self, hedge: bool) -> None:
        if type(hedge) is not bool:
            raise ValueError("hedge must be bool")
        self.request("POST", "/openApi/swap/v1/positionSide/dual", {
            "dualSidePosition": "true" if hedge else "false",
        })

    def margin_type(self, symbol: str) -> str:
        valid_symbol(symbol)
        body = self.request("GET", "/openApi/swap/v2/trade/marginType", {"symbol": symbol})
        data = body.get("data") if isinstance(body, dict) else None
        if not isinstance(data, dict):
            raise ValueError("unexpected margin-type response shape")
        mode = str(data.get("marginType", "")).upper()
        if mode not in {"ISOLATED", "CROSSED", "SEPARATE_ISOLATED"}:
            raise ValueError("unexpected margin type")
        return mode

    def set_margin_type(self, symbol: str, margin_type: str = "ISOLATED") -> None:
        valid_symbol(symbol)
        mode = str(margin_type).upper()
        if mode not in {"ISOLATED", "CROSSED"}:
            raise ValueError("unsupported target margin type")
        self.request("POST", "/openApi/swap/v2/trade/marginType", {
            "symbol": symbol, "marginType": mode,
        })

    def leverage(self, symbol: str) -> dict:
        valid_symbol(symbol)
        body = self.request("GET", "/openApi/swap/v2/trade/leverage", {"symbol": symbol})
        data = body.get("data") if isinstance(body, dict) else None
        if not isinstance(data, dict):
            raise ValueError("unexpected leverage response shape")
        return data

    def set_leverage(self, symbol: str, side: str, leverage: int) -> dict:
        valid_symbol(symbol)
        if side not in {"LONG", "SHORT", "BOTH"}:
            raise ValueError("invalid leverage side")
        if type(leverage) is not int or not (1 <= leverage <= 150):
            raise ValueError("invalid leverage")
        body = self.request("POST", "/openApi/swap/v2/trade/leverage", {
            "symbol": symbol, "side": side, "leverage": leverage,
        })
        data = body.get("data") if isinstance(body, dict) else None
        return data if isinstance(data, dict) else {}

    def test_order_permission(self, *, symbol="BTC-USDT", quantity="0.001") -> None:
        valid_symbol(symbol)
        if not self.position_mode():
            raise ValueError("test order requires hedge mode for forward paper")
        self.request("POST", "/openApi/swap/v2/trade/order/test", {
            "symbol": symbol,
            "side": "SELL",
            "positionSide": "SHORT",
            "type": "MARKET",
            "quantity": str(quantity),
        })
        self._trade_permission_verified = True


class ForwardVstAdapter(BingXVstAdapter):
    """BingXVstAdapter with empirically verified VST permission/mode state."""

    def __init__(self, low_level_client):
        super().__init__(low_level_client)
        self._prepared_short_symbols: set[str] = set()

    def account_snapshot(self):
        snap = super().account_snapshot()
        hedge = self._translate_errors(self._client.position_mode)
        return replace(
            snap,
            can_trade=True if self._client.trade_permission_verified else None,
            hedge_mode=hedge,
        )

    def margin_mode(self, symbol: str) -> str:
        return self._translate_errors(self._client.margin_type, symbol)

    def leverage_snapshot(self, symbol: str) -> dict:
        return self._translate_errors(self._client.leverage, symbol)

    @staticmethod
    def _api_open(value) -> bool:
        if type(value) is bool:
            return value
        if isinstance(value, str) and value.strip().lower() in {"true", "false"}:
            return value.strip().lower() == "true"
        raise ValueError("unexpected apiStateOpen value")

    def symbol_rules(self, symbol: str) -> SymbolRules:
        # The execution core calls symbol_rules both during translation and again in
        # preflight. Here it also re-checks the actual per-symbol margin mode, so a
        # prepared symbol cannot silently drift back to cross margin.
        if symbol not in self._prepared_short_symbols:
            raise ValueError("symbol has not passed forward VST preparation")
        if self.margin_mode(symbol) != "ISOLATED":
            raise ValueError("prepared symbol is no longer ISOLATED")
        body = self._translate_errors(self._client.contracts)
        rows = body.get("data") if isinstance(body, dict) else None
        if not isinstance(rows, list):
            raise ValueError("unexpected contracts response shape")
        matches = [r for r in rows if isinstance(r, dict) and r.get("symbol") == symbol]
        if len(matches) != 1:
            raise ValueError(f"symbol {symbol!r} missing or ambiguous in contracts response")
        row = matches[0]
        try:
            price_precision = int(row["pricePrecision"])
            quantity_precision = int(row["quantityPrecision"])
            tick_size = 10.0 ** (-price_precision)
            step_size = 10.0 ** (-quantity_precision)
            min_qty = float(row["tradeMinQuantity"])
            min_notional = float(row["tradeMinUSDT"])
            tradable = int(row["status"]) == 1 and self._api_open(row["apiStateOpen"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"invalid current BingX contract schema for {symbol}: {exc}") from exc
        if tick_size <= 0 or step_size <= 0 or min_qty < 0 or min_notional < 0:
            raise ValueError("invalid non-positive contract rule")
        return SymbolRules(
            symbol=symbol,
            tick_size=tick_size,
            step_size=step_size,
            min_qty=min_qty,
            min_notional=min_notional,
            quote_asset=str(row.get("currency") or ""),
            contract_type="PERPETUAL",
            tradable=tradable,
        )

    def prepare_short_symbol(self, symbol: str, *, leverage: int = 3) -> dict:
        """Fail-closed VST setup for one SHORT candidate.

        Requires hedge mode. Refuses to change margin mode if the symbol already has
        any open order or non-zero position. Sets ISOLATED and the SHORT leverage to
        a fixed value for reproducible forward-paper execution.
        """
        if not self._client.trade_permission_verified:
            raise ValueError("VST trade permission has not been verified in this process")
        if not self._translate_errors(self._client.position_mode):
            raise ValueError("BingX VST account is not in hedge mode")
        orders = super().open_orders(symbol)
        snap = self.account_snapshot()
        active = []
        for row in snap.positions:
            if not isinstance(row, dict) or row.get("symbol") != symbol:
                continue
            try:
                amt = abs(float(row.get("positionAmt", 0) or 0))
            except (TypeError, ValueError):
                raise ValueError("cannot confirm existing position amount") from None
            if amt > 0:
                active.append(row)
        mode = self.margin_mode(symbol)
        if mode != "ISOLATED":
            if orders or active:
                raise ValueError("refusing to change margin mode with existing symbol exposure/orders")
            self._translate_errors(self._client.set_margin_type, symbol, "ISOLATED")
            mode = self.margin_mode(symbol)
        if mode != "ISOLATED":
            raise ValueError("failed to confirm ISOLATED margin mode")
        self._translate_errors(self._client.set_leverage, symbol, "SHORT", leverage)
        lev = self.leverage_snapshot(symbol)
        if int(lev.get("shortLeverage", -1)) != leverage:
            raise ValueError("failed to confirm requested SHORT leverage")
        self._prepared_short_symbols.add(symbol)
        return {"margin_type": mode, "short_leverage": leverage}
