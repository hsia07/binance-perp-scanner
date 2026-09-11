"""Narrow BingX VST (demo) API client. No mainnet URL option.

Evidence basis (graded honestly, not all "official documentation" -
TEST_PRODUCTION_STORE_LEAK_FIX-era discipline carried into this package):

VERIFIED (working code + internally-consistent, de-identified real trade
log cross-check - `bingx-vst-test/bingx-vst-client.js`, read-only, local
to the user's machine, 2026-09-11):
  - base URL https://open-api-vst.bingx.com is BingX's actual VST domain
    (the caller code refuses to run against anything else; a real,
    de-identified trade log at bingx-vst-test/trade-log.jsonl shows real
    order_result_code=0 successes, FILLED status with fill_avg_price/
    fill_qty, and populated stop_order_id/tp_order_id snowflake-style IDs
    against this exact client - see this milestone's report for the exact
    evidence tiers. That log's timestamps (2026-06-20 to 2026-06-23)
    predate this file's own "verified 2026-07-04" comments, so it proves
    the CORE endpoints/signing worked at that time, not every later
    addition individually.)
  - signature: HMAC-SHA256 over the query string built from keys sorted
    ALPHABETICALLY (not insertion order) - source code comment states
    this was empirically required, matching BingX's documented general
    signing example.
  - header X-BX-APIKEY carries the API key (never in the query string).
  - recvWindow is NOT sent - BingX enforces a fixed, undocumented-as-
    configurable window against its own clock; the source comment states
    the documented signing example omits it.
  - clock sync via GET /openApi/swap/v2/server/time, response shape
    {"data": {"serverTime": ...}}.
  - order endpoints: POST/GET/DELETE /openApi/swap/v2/trade/order,
    GET /openApi/swap/v2/trade/openOrders,
    DELETE /openApi/swap/v2/trade/allOpenOrders,
    POST /openApi/swap/v2/trade/positionMargin.
  - account endpoints: GET /openApi/swap/v2/user/balance,
    GET /openApi/swap/v2/user/positions.
  - order params: symbol, side (BUY/SELL), positionSide (LONG/SHORT -
    hedge mode), type (MARKET/LIMIT/STOP_MARKET/TAKE_PROFIT_MARKET),
    quantity, price (LIMIT), stopPrice (STOP_MARKET/TAKE_PROFIT_MARKET),
    timeInForce (GTC/IOC/FOK/PostOnly - PostOnly verified 2026-06-21 to
    reject-not-fill a spread-crossing order, code 101215).
    stopLoss/takeProfit accept a JSON-string payload attached to an
    entry order for atomic exchange-side protection (verified 2026-07-04
    against a razor-thin-stop-distance race).
  - In Hedge Mode, closing/reducing is done via an opposite-side order
    with the SAME positionSide as the position being reduced; BingX
    rejects the request if reduceOnly is ALSO set in hedge mode ("In the
    Hedge mode, the 'ReduceOnly' field can not be filled.").
  - error code 109400 observed for a rejected/gone order in real
    (de-identified) log data - treated as a definite-failure/gone code,
    not UNKNOWN.

CROSS-CHECKED (community source only - ccxt's bingx.py - used as a lead,
never as sole justification for a behavior this file relies on):
  - live base URL https://open-api.bingx.com (this file never uses it -
    included only so a reviewer can see the two are visually distinct
    enough that a typo is unlikely to cross environments).

CORRECTED DURING THIS MILESTONE (caught by re-reading the real source
instead of trusting a first pass) - this client does NOT use a
Binance-style caller-supplied client-order-ID for query/cancel. The real
bingx-vst-client.js code queries and cancels by `orderId` - the
EXCHANGE-ASSIGNED numeric ID returned in the create-order response - not
by any string the caller invents up front. `placeOrder()` in that file
never sets a client-order-id-shaped field at all. Copying Binance's
newClientOrderId/origClientOrderId pattern onto BingX without evidence
would have been exactly the mistake this milestone was warned against;
exchange_core.Capabilities.owned_client_order_id is left False for BingX
until proven otherwise by a real response.

This has a real architectural consequence for the "intent-before-send,
query-on-timeout" rule: if create_order() times out (UNKNOWN) and no
orderId was ever received, THIS client alone cannot re-identify that
specific attempt afterward - there is no caller-owned key to query by.
The adapter/controller layer (bingx_execution/adapter.py) must treat
"UNKNOWN outcome with no captured orderId" as a hard HALT requiring
account-level reconciliation (compare intended symbol/side/quantity
against open_orders()/positions()), never a blind resend - this is
stricter than the Binance draft's own already-conservative handling,
not equivalent to it.

NOT VERIFIED (explicitly unsupported by this client until proven -
callers must not assume Binance-style behavior for any of these):
  - Exact rate-limit numbers (requests/sec, weights per endpoint).
  - Whether the create-order endpoint accepts ANY caller-supplied
    idempotency-key-shaped parameter at all (unverified either way -
    absence of evidence is not evidence of absence, but this client does
    not send one since the working-code evidence never did).
  - Any WebSocket / user data stream mechanism for BingX (not attempted
    this milestone).
  - Exact minQty/stepSize/tickSize DISCOVERY endpoint response shape
    (contract rules) - not yet read from a real response.
"""
from dataclasses import dataclass, field
from decimal import Decimal
import hashlib
import hmac
import json
import re
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, HTTPRedirectHandler, build_opener


VST_ORIGIN = "https://open-api-vst.bingx.com"


class ExchangeError(RuntimeError):
    def __init__(self, code, unknown=False):
        self.code, self.unknown = code, unknown
        super().__init__("bingx request failed: code=" + str(code) + "; unknown=" + str(unknown))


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
            raise ValueError("explicit VST credentials required")

    @property
    def fingerprint(self):
        return hashlib.sha256(("bingx-vst:" + self.key).encode()).hexdigest()


def number(value):
    n = Decimal(str(value))
    if not n.is_finite() or n < 0:
        raise ValueError("non-finite or negative quantity/price")
    return format(n, "f")


def valid_symbol(symbol):
    if not re.fullmatch(r"[A-Z0-9\-]{3,30}", symbol):
        raise ValueError("invalid symbol")


def valid_order_id(order_id):
    """BingX order IDs observed in the real cross-checked evidence are
    large positive integers (snowflake-style, e.g. stop/take-profit IDs
    like 2068753430981730304 seen in a real de-identified trade log).
    Query/cancel address an order by THIS exchange-assigned ID, not a
    caller-supplied client ID - see module docstring."""
    if not re.fullmatch(r"[0-9]{1,25}", str(order_id)):
        raise ValueError("invalid BingX order id")


def assert_vst_origin(origin: str) -> None:
    """Refuses anything that is not EXACTLY the VST demo origin.

    External review (PR #5 blocker 1) found the prior version only checked
    for the substring "vst" anywhere in the string, which a value like
    "https://example.invalid/?vst" satisfies while pointing nowhere near
    BingX. This version parses the origin and requires an exact
    scheme+host match against the constant VST_ORIGIN (case-insensitive,
    per URI scheme/host rules only - never for the substring "vst"), with
    no extra path, query, fragment, or embedded userinfo (a "@" in the
    host component, which browsers/urllib would otherwise treat as
    credentials preceding the real host)."""
    parsed = urlsplit(origin)
    canonical = urlsplit(VST_ORIGIN)
    normalized_scheme_host = f"{parsed.scheme.lower()}://{parsed.netloc.lower()}"
    canonical_scheme_host = f"{canonical.scheme.lower()}://{canonical.netloc.lower()}"
    is_exact_match = (
        normalized_scheme_host == canonical_scheme_host
        and "@" not in parsed.netloc
        and parsed.path in ("", "/")
        and not parsed.query
        and not parsed.fragment
    )
    if not is_exact_match:
        raise ValueError(
            f'REFUSING_NON_VST_ORIGIN: "{origin}" is not exactly the VST demo origin '
            f'"{VST_ORIGIN}" (scheme+host must match exactly, no extra path/query/fragment/userinfo). '
            f"This client is hardcoded to refuse anything else."
        )


class BingXVstClient:
    environment = "BINGX_VST"

    # Endpoints this client will use, and which are confirmed to exist by
    # the evidence cited in this module's docstring. Anything not on this
    # list is refused, exactly mirroring execution_lab/client.py's own
    # allowlist discipline.
    _ALLOWED = {
        "GET": {
            "/openApi/swap/v2/server/time",
            "/openApi/swap/v2/quote/contracts",
            "/openApi/swap/v2/quote/premiumIndex",
            "/openApi/swap/v2/quote/bookTicker",
            "/openApi/swap/v2/user/balance",
            "/openApi/swap/v2/user/positions",
            "/openApi/swap/v2/trade/order",
            "/openApi/swap/v2/trade/openOrders",
        },
        "POST": {
            "/openApi/swap/v2/trade/order",
            "/openApi/swap/v2/trade/positionMargin",
        },
        "DELETE": {
            "/openApi/swap/v2/trade/order",
            "/openApi/swap/v2/trade/allOpenOrders",
        },
    }
    # /openApi/swap/v2/quote/contracts, /premiumIndex, /bookTicker are NOT
    # individually cross-checked against a real response this milestone -
    # they are BingX's documented-by-convention public market-data path
    # shape (openApi/swap/v2/quote/*), included so symbol_rules()/
    # mark_price()/best_bid_ask() have somewhere to call, but flagged here
    # so a reviewer knows these three specifically are UNVERIFIED response
    # shapes, unlike the order/account endpoints above.
    _UNVERIFIED_RESPONSE_SHAPE = {
        "/openApi/swap/v2/quote/contracts",
        "/openApi/swap/v2/quote/premiumIndex",
        "/openApi/swap/v2/quote/bookTicker",
    }
    _PUBLIC = {
        "/openApi/swap/v2/server/time",
        "/openApi/swap/v2/quote/contracts",
        "/openApi/swap/v2/quote/premiumIndex",
        "/openApi/swap/v2/quote/bookTicker",
    }

    def __init__(self, credentials, *, enable_orders=False, transport=None, clock=None, origin=VST_ORIGIN):
        if type(enable_orders) is not bool:
            raise ValueError("explicit boolean order permission required")
        assert_vst_origin(origin)
        self.origin = origin
        self.credentials = credentials
        self.orders_enabled = enable_orders
        self.transport = transport or self._http
        self.clock = clock or (lambda: int(time.time() * 1000))
        self.account_fingerprint = credentials.fingerprint
        self._clock_offset_ms = None

    @staticmethod
    def _http(method, path, params, headers):
        url = None  # set below; kept as a local so exceptions can't leak a signed URL
        try:
            query = urlencode(params)
            req_url = path  # path already includes origin by the time this is called
            data = None
            if method == "POST":
                data = query.encode()
            elif query:
                req_url = req_url + "?" + query
            url = req_url
            req = Request(url, data=data, headers=headers, method=method)
            with build_opener(NoRedirect()).open(req, timeout=8) as response:
                return response.status, json.load(response)
        except HTTPError as exc:
            try:
                body = json.loads(exc.read())
                code = body.get("code", exc.code)
            except Exception:
                code = exc.code
            raise ExchangeError(code, unknown=exc.code >= 500) from None
        except (URLError, TimeoutError, OSError):
            raise ExchangeError("TRANSPORT", unknown=True) from None

    def request(self, method, path, params=None, *, signed=True):
        # Revalidated here, not just at __init__ time (PR #5 blocker 1):
        # self.origin is a plain instance attribute, so anything that
        # mutated it after construction (a bug, or a future subclass)
        # must not be able to silently redirect signed requests elsewhere.
        assert_vst_origin(self.origin)
        if method not in self._ALLOWED or path not in self._ALLOWED[method]:
            raise OrdersLocked("endpoint is outside the bingx execution allowlist")
        if not signed and path not in self._PUBLIC:
            raise OrdersLocked("private endpoints require signing")
        if method != "GET" and not self.orders_enabled:
            raise OrdersLocked("BINGX_ORDERS_LOCKED: explicit enable_orders=True required")
        params = dict(params or {})
        headers = {"Content-Type": "application/x-www-form-urlencoded"}
        if signed:
            if any(k in params for k in ("signature", "timestamp")):
                raise ValueError("signing fields are adapter-owned")
            # No recvWindow: BingX enforces a fixed window server-side per
            # the cited working-code evidence; sending a caller-controlled
            # one would imply a guarantee this client cannot back up.
            if self._clock_offset_ms is None:
                self._sync_clock()
            params["timestamp"] = int(round(self.clock() + self._clock_offset_ms))
            # BingX requires the signed query string built from keys
            # sorted ALPHABETICALLY, not insertion order (see module
            # docstring) - urlencode(sorted(...)) enforces this.
            encoded = urlencode(sorted(params.items()))
            signature = hmac.new(self.credentials.secret.encode(), encoded.encode(), hashlib.sha256).hexdigest()
            params = dict(sorted(params.items()))
            params["signature"] = signature
            headers["X-BX-APIKEY"] = self.credentials.key
        url = self.origin + path
        try:
            status, response = self.transport(method, url, params, headers)
        except ExchangeError:
            raise
        except Exception:
            raise ExchangeError("TRANSPORT", unknown=True) from None
        if status >= 400 or (isinstance(response, dict) and isinstance(response.get("code"), int) and response["code"] != 0):
            code = response.get("code", status) if isinstance(response, dict) else status
            raise ExchangeError(code, unknown=status >= 500)
        return response

    def _sync_clock(self):
        before = self.clock()
        body = self.request("GET", "/openApi/swap/v2/server/time", signed=False)
        server_time = (body.get("data") or {}).get("serverTime")
        if not isinstance(server_time, int) and not (isinstance(server_time, float) and server_time.is_integer()):
            raise ValueError("CLOCK_SYNC_FAILED: no integer serverTime in response")
        after = self.clock()
        round_trip_mid = before + (after - before) / 2
        self._clock_offset_ms = server_time - round_trip_mid

    def server_time_ms(self):
        self._clock_offset_ms = None
        self._sync_clock()
        return int(round(self.clock() + self._clock_offset_ms))

    def balance(self):
        return self.request("GET", "/openApi/swap/v2/user/balance")

    def positions(self, symbol=None):
        return self.request("GET", "/openApi/swap/v2/user/positions", {"symbol": symbol} if symbol else {})

    def contracts(self):
        """UNVERIFIED response shape - see module docstring. Caller
        (adapter.symbol_rules) must validate the shape defensively and
        raise rather than guess if the expected fields are absent."""
        return self.request("GET", "/openApi/swap/v2/quote/contracts", signed=False)

    def premium_index(self, symbol):
        return self.request("GET", "/openApi/swap/v2/quote/premiumIndex", {"symbol": symbol}, signed=False)

    def book_ticker(self, symbol):
        return self.request("GET", "/openApi/swap/v2/quote/bookTicker", {"symbol": symbol}, signed=False)

    def query_order(self, symbol, order_id):
        """order_id is BingX's own exchange-assigned ID (from a prior
        create_order response), NOT a caller-invented client ID - see
        module docstring for why."""
        valid_symbol(symbol)
        valid_order_id(order_id)
        try:
            return self.request("GET", "/openApi/swap/v2/trade/order", {"symbol": symbol, "orderId": order_id})
        except ExchangeError as exc:
            if exc.code == 109400:
                return None
            raise

    def create_order(self, symbol, payload):
        """No caller-supplied identity field is sent - BingX (per the
        cited working-code evidence) assigns its own orderId, returned in
        the response body. The caller is responsible for persisting its
        OWN local intent record (symbol/side/quantity/timestamp) BEFORE
        calling this, since that local record - not an exchange-echoed
        ID - is the only thing available to reconcile against if this
        call's outcome is UNKNOWN (timeout/5xx/disconnect)."""
        valid_symbol(symbol)
        params = dict(payload)
        if "symbol" in params:
            raise ValueError("symbol is adapter-owned")
        params["symbol"] = symbol
        return self.request("POST", "/openApi/swap/v2/trade/order", params)

    def cancel_order(self, symbol, order_id):
        valid_symbol(symbol)
        valid_order_id(order_id)
        return self.request("DELETE", "/openApi/swap/v2/trade/order", {"symbol": symbol, "orderId": order_id})

    def open_orders(self, symbol=None):
        return self.request("GET", "/openApi/swap/v2/trade/openOrders", {"symbol": symbol} if symbol else {})

    def cancel_all_open_orders(self, symbol):
        return self.request("DELETE", "/openApi/swap/v2/trade/allOpenOrders", {"symbol": symbol})

    def adjust_margin(self, symbol, position_side, amount, add=True):
        return self.request("POST", "/openApi/swap/v2/trade/positionMargin", {
            "symbol": symbol, "positionSide": position_side, "amount": amount, "type": 1 if add else 2,
        })
