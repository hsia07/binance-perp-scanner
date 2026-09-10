"""Public Binance REST feed. Hard allowlist: no credentials, signing or writes.
The feed supplies observation timestamps; responses are not simultaneous.
"""
import json
import time
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .models import Market


class PublicFeed:
    BASE = "https://fapi.binance.com"
    ALLOWED = {"/fapi/v1/time", "/fapi/v1/exchangeInfo", "/fapi/v1/klines",
               "/fapi/v1/premiumIndex", "/fapi/v1/ticker/bookTicker", "/fapi/v1/fundingRate"}

    def __init__(self):
        self.specs = {}

    def get(self, path, **params):
        if path not in self.ALLOWED:
            raise ValueError("endpoint not allowed in paper feed")
        url = self.BASE + path + ("?" + urlencode(params) if params else "")
        req = Request(url, headers={"User-Agent": "paper-trading-research/0.1"}, method="GET")
        with urlopen(req, timeout=10) as response:
            return json.load(response)

    def refresh_specs(self):
        rows = self.get("/fapi/v1/exchangeInfo")["symbols"]
        self.specs = {r["symbol"]: r for r in rows if r["status"] == "TRADING"
                      and r["contractType"] == "PERPETUAL" and r["quoteAsset"] == "USDT"}

    def snapshot(self, symbol):
        if not self.specs:
            self.refresh_specs()
        spec = self.specs.get(symbol)
        if not spec:
            raise ValueError("symbol not an active USDT perpetual")
        filters = {x["filterType"]: x for x in spec["filters"]}
        candles = self.get("/fapi/v1/klines", symbol=symbol, interval="1h", limit=100)
        mark = self.get("/fapi/v1/premiumIndex", symbol=symbol)
        book = self.get("/fapi/v1/ticker/bookTicker", symbol=symbol)
        now = int(self.get("/fapi/v1/time")["serverTime"])
        # Both quote and mark must be recent. Missing exchange timestamps fail closed.
        quote_ms = min(int(book["time"]), int(mark["time"]))
        return Market.from_dict({
            "symbol": symbol, "asof_ms": now, "quote_ms": quote_ms,
            "bid": float(book["bidPrice"]), "ask": float(book["askPrice"]),
            "bid_qty": float(book["bidQty"]), "ask_qty": float(book["askQty"]),
            "mark": float(mark["markPrice"]),
            "tick_size": float(filters["PRICE_FILTER"]["tickSize"]),
            "step_size": float(filters["LOT_SIZE"]["stepSize"]),
            "min_qty": float(filters["LOT_SIZE"]["minQty"]),
            "min_notional": float(filters["MIN_NOTIONAL"]["notional"]),
            "candles": [{"open_ms": int(k[0]), "close_ms": int(k[6]), "open": float(k[1]),
                         "high": float(k[2]), "low": float(k[3]), "close": float(k[4])} for k in candles],
        })

    def funding_since(self, symbol, start_ms):
        rows = self.get("/fapi/v1/fundingRate", symbol=symbol, startTime=start_ms, limit=1000)
        if len(rows) == 1000:
            raise ValueError("funding history truncated; explicit paginated recovery required")
        now = int(self.get("/fapi/v1/time")["serverTime"])
        return [{"symbol": symbol, "timestamp_ms": int(r["fundingTime"]), "rate": float(r["fundingRate"]),
                 "mark": float(r["markPrice"]), "received_ms": now} for r in rows]
