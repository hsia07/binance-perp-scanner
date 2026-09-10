"""Narrow Binance demo API adapter. No mainnet URL option or automatic retries.

Signed endpoints were checked against Binance documentation on 2026-09-10.
Network/5xx errors on writes are UNKNOWN, never an invitation to resend.
"""
from dataclasses import dataclass, field
from decimal import Decimal
import hashlib
import hmac
import json
import re
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, HTTPRedirectHandler, build_opener


DEMO_ORIGIN = "https://demo-fapi.binance.com"


class ExchangeError(RuntimeError):
    def __init__(self, code, unknown=False):
        self.code, self.unknown = code, unknown
        super().__init__("exchange request failed: code=" + str(code) + "; unknown=" + str(unknown))


class OrdersLocked(RuntimeError):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise ExchangeError("REDIRECT_DENIED", unknown=True)


@dataclass(frozen=True)
class Credentials:
    key: str = field(repr=False)
    secret: str = field(repr=False)

    def __post_init__(self):
        if not self.key or not self.secret:
            raise ValueError("explicit testnet credentials required")

    @property
    def fingerprint(self):
        return hashlib.sha256(("binance-demo:" + self.key).encode()).hexdigest()


def number(value):
    n = Decimal(str(value))
    if not n.is_finite() or n < 0:
        raise ValueError("non-finite or negative quantity/price")
    return format(n, "f")


def identity(symbol, client_id):
    if not re.fullmatch(r"[A-Z0-9]{3,30}", symbol):
        raise ValueError("invalid symbol")
    if not re.fullmatch(r"ct_[a-z0-9_]{1,32}", client_id):
        raise ValueError("client ID must be owned ct_ identifier")


class DemoClient:
    environment = "BINANCE_DEMO"

    def __init__(self, credentials, *, enable_testnet_orders=False, transport=None, clock=None):
        if type(enable_testnet_orders) is not bool:
            raise ValueError("explicit boolean order permission required")
        self.credentials = credentials
        self.orders_enabled = enable_testnet_orders
        self.transport = transport or self._http
        self.clock = clock or (lambda: int(time.time() * 1000))
        self.account_fingerprint = credentials.fingerprint

    @staticmethod
    def _http(method, path, params, headers):
        # Origin is constant at the boundary; redirects cannot forward credentials.
        url = DEMO_ORIGIN + path
        query = urlencode(params)
        data = query.encode() if method == "POST" else None
        if method != "POST" and query:
            url += "?" + query
        req = Request(url, data=data, headers=headers, method=method)
        try:
            with build_opener(NoRedirect()).open(req, timeout=8) as response:
                return response.status, json.load(response)
        except HTTPError as exc:
            try:
                data = json.loads(exc.read())
                code = data.get("code", exc.code)
            except Exception:
                code = exc.code
            raise ExchangeError(code, unknown=exc.code >= 500 or code in (-1006, -1007)) from None
        except (URLError, TimeoutError, OSError):
            raise ExchangeError("TRANSPORT", unknown=True) from None

    def request(self, method, path, params=None, *, signed=True):
        allowed = {
            "GET": {"/fapi/v1/time", "/fapi/v1/exchangeInfo", "/fapi/v1/premiumIndex", "/fapi/v1/order",
                    "/fapi/v1/klines", "/fapi/v1/ticker/bookTicker",
                    "/fapi/v1/algoOrder", "/fapi/v1/openOrders", "/fapi/v1/openAlgoOrders",
                    "/fapi/v3/account", "/fapi/v1/accountConfig"},
            "POST": {"/fapi/v1/order", "/fapi/v1/algoOrder"},
            "DELETE": {"/fapi/v1/order", "/fapi/v1/algoOrder"},
        }
        if method not in allowed or path not in allowed[method]:
            raise OrdersLocked("endpoint is outside the testnet execution allowlist")
        if not signed and (method != "GET" or path not in {
                "/fapi/v1/time", "/fapi/v1/exchangeInfo", "/fapi/v1/premiumIndex",
                "/fapi/v1/klines", "/fapi/v1/ticker/bookTicker"}):
            raise OrdersLocked("private endpoints require signing")
        if method != "GET" and not self.orders_enabled:
            raise OrdersLocked("TESTNET_ORDERS_LOCKED: explicit enable_testnet_orders=True required")
        params = dict(params or {})
        headers = {"Content-Type": "application/x-www-form-urlencoded"}
        if signed:
            # Caller cannot supply stale timestamps or substitute a signature.
            if any(k in params for k in ("signature", "timestamp", "recvWindow")):
                raise ValueError("signing fields are adapter-owned")
            params.update(timestamp=self.clock(), recvWindow=5000)
            encoded = urlencode(params)
            params["signature"] = hmac.new(self.credentials.secret.encode(), encoded.encode(), hashlib.sha256).hexdigest()
            headers["X-MBX-APIKEY"] = self.credentials.key
        try:
            status, response = self.transport(method, path, params, headers)
        except ExchangeError:
            raise
        except Exception:
            # Sanitize transport exceptions; they may contain a signed URL or header.
            raise ExchangeError("TRANSPORT", unknown=True) from None
        if status >= 400 or (isinstance(response, dict) and isinstance(response.get("code"), int) and response["code"] < 0):
            code = response.get("code", status) if isinstance(response, dict) else status
            raise ExchangeError(code, unknown=status >= 500 or code in (-1006, -1007))
        return response

    def server_time(self):
        now = int(self.request("GET", "/fapi/v1/time", signed=False)["serverTime"])
        if abs(now - self.clock()) > 2000:
            raise ValueError("local/server clock skew exceeds 2 seconds")
        return now

    def snapshot(self):
        before = self.server_time()
        account = self.request("GET", "/fapi/v3/account")
        config = self.request("GET", "/fapi/v1/accountConfig")
        orders = self.request("GET", "/fapi/v1/openOrders")
        algos = self.request("GET", "/fapi/v1/openAlgoOrders")
        after = self.server_time()
        if after - before > 5000:
            raise ValueError("account snapshot collection exceeded 5 seconds")
        # These observations are not an atomic exchange snapshot.
        if isinstance(algos, dict):
            algos = algos["orders"]
        return {"observed_ms": after, "equity": float(account["totalMarginBalance"]),
                "available": float(account["availableBalance"]), "can_trade": config["canTrade"],
                "hedge": config["dualSidePosition"], "multi_asset": config["multiAssetsMargin"],
                "positions": account["positions"], "orders": orders, "algos": algos}

    def filters(self, symbol):
        info = self.request("GET", "/fapi/v1/exchangeInfo", signed=False)
        rows = [s for s in info["symbols"] if s["symbol"] == symbol and s["status"] == "TRADING"
                and s["contractType"] == "PERPETUAL" and s["quoteAsset"] == "USDT"]
        if len(rows) != 1:
            raise ValueError("not an active testnet USDT perpetual")
        return {f["filterType"]: f for f in rows[0]["filters"]}

    def mark(self, symbol):
        data = self.request("GET", "/fapi/v1/premiumIndex", {"symbol": symbol}, signed=False)
        if self.clock() - int(data["time"]) not in range(0, 10001):
            raise ValueError("stale mark")
        return float(data["markPrice"])

    def query(self, symbol, client_id, algo=False):
        identity(symbol, client_id)
        try:
            return self.request("GET", "/fapi/v1/algoOrder" if algo else "/fapi/v1/order",
                                {"clientAlgoId": client_id} if algo else {"symbol": symbol, "origClientOrderId": client_id})
        except ExchangeError as exc:
            if exc.code == -2013:
                return None
            raise

    def create(self, symbol, client_id, payload, algo=False):
        identity(symbol, client_id)
        params = dict(payload)
        if any(k in params for k in ("symbol", "newClientOrderId", "clientAlgoId")):
            raise ValueError("symbol/client ID are adapter-owned")
        params.update(symbol=symbol)
        params["clientAlgoId" if algo else "newClientOrderId"] = client_id
        return self.request("POST", "/fapi/v1/algoOrder" if algo else "/fapi/v1/order", params)

    def cancel(self, symbol, client_id, algo=False):
        identity(symbol, client_id)
        return self.request("DELETE", "/fapi/v1/algoOrder" if algo else "/fapi/v1/order",
                            {"clientAlgoId": client_id} if algo else {"symbol": symbol, "origClientOrderId": client_id})
