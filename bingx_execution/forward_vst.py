"""Forward-paper-only BingX VST wrapper.

Extends the reviewed core without weakening its fail-closed defaults. The base
client remains hard-locked to https://open-api-vst.bingx.com. This wrapper adds
current documented VST mode/margin/leverage/test-order endpoints and only reports
can_trade=True after a successful no-fill /order/test probe in this process.
"""
from __future__ import annotations

from dataclasses import replace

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

    def symbol_rules(self, symbol: str):
        # The execution core calls symbol_rules both during translation and again in
        # preflight. On this forward-only adapter that call also acts as a live
        # margin-mode invariant check, so a prepared symbol cannot silently drift to
        # cross margin between setup and submission.
        if symbol not in self._prepared_short_symbols:
            raise ValueError("symbol has not passed forward VST preparation")
        if self.margin_mode(symbol) != "ISOLATED":
            raise ValueError("prepared symbol is no longer ISOLATED")
        return super().symbol_rules(symbol)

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
