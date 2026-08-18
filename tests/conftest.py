"""Shared deterministic fixtures for the scanner test suite.

FakeBinanceClient implements the same public surface as
scanner.binance_client.BinanceClient but returns canned, in-memory data.
No test in this suite should perform live network calls.
"""

from typing import Dict, List, Optional


def make_symbol(symbol: str, status: str = "TRADING", contract_type: str = "PERPETUAL") -> Dict:
    return {"symbol": symbol, "status": status, "contractType": contract_type}


def make_klines(count: int, start_price: float = 100.0, step: float = 0.5) -> List[List]:
    """Deterministic OHLCV klines. Index layout matches Binance klines:
    [openTime, open, high, low, close, volume, closeTime, quoteVolume, ...]
    """
    klines = []
    price = start_price
    for i in range(count):
        open_p = price
        close_p = price + step
        high_p = max(open_p, close_p) + 0.2
        low_p = min(open_p, close_p) - 0.2
        volume = 1000 + i
        quote_volume = volume * close_p
        klines.append([
            i, str(open_p), str(high_p), str(low_p), str(close_p),
            str(volume), i + 1, str(quote_volume), 100, "0", "0", "0",
        ])
        price = close_p
    return klines


class FakeBinanceClient:
    """Deterministic stand-in for BinanceClient. Configure canned responses
    at construction time; every method call is served from memory.
    """

    def __init__(
        self,
        exchange_info: Optional[Dict] = None,
        ticker_by_symbol: Optional[Dict[str, Dict]] = None,
        mark_by_symbol: Optional[Dict[str, Dict]] = None,
        book_by_symbol: Optional[Dict[str, Dict]] = None,
        klines_by_symbol: Optional[Dict[str, List]] = None,
        funding_by_symbol: Optional[Dict[str, List]] = None,
        oi_by_symbol: Optional[Dict[str, Dict]] = None,
        orderbook_by_symbol: Optional[Dict[str, Dict]] = None,
        oi_hist_by_symbol: Optional[Dict[str, List]] = None,
        fail_deep_scan_symbols: Optional[set] = None,
    ):
        self.exchange_info = exchange_info or {"symbols": []}
        self.ticker_by_symbol = ticker_by_symbol or {}
        self.mark_by_symbol = mark_by_symbol or {}
        self.book_by_symbol = book_by_symbol or {}
        self.klines_by_symbol = klines_by_symbol or {}
        self.funding_by_symbol = funding_by_symbol or {}
        self.oi_by_symbol = oi_by_symbol or {}
        self.orderbook_by_symbol = orderbook_by_symbol or {}
        self.oi_hist_by_symbol = oi_hist_by_symbol or {}
        self.fail_deep_scan_symbols = fail_deep_scan_symbols or set()

    def ping(self) -> bool:
        return True

    def get_server_time(self) -> Optional[int]:
        return 1000000

    def get_exchange_info(self) -> Optional[Dict]:
        return self.exchange_info

    def get_ticker_24h(self, symbol: Optional[str] = None):
        if symbol:
            return self.ticker_by_symbol.get(symbol)
        return list(self.ticker_by_symbol.values())

    def get_mark_price(self, symbol: Optional[str] = None):
        if symbol:
            return self.mark_by_symbol.get(symbol)
        return list(self.mark_by_symbol.values())

    def get_book_ticker(self, symbol: Optional[str] = None):
        if symbol:
            return self.book_by_symbol.get(symbol)
        return list(self.book_by_symbol.values())

    def get_klines(self, symbol: str, interval: str, limit: int = 100, start_time=None, end_time=None):
        if symbol in self.fail_deep_scan_symbols:
            return None
        return self.klines_by_symbol.get(symbol)

    def get_funding_rate(self, symbol: str, limit: int = 100):
        return self.funding_by_symbol.get(symbol, [])

    def get_open_interest(self, symbol: str):
        return self.oi_by_symbol.get(symbol, {"openInterest": "0"})

    def get_order_book(self, symbol: str, limit: int = 20):
        return self.orderbook_by_symbol.get(symbol, {"bids": [], "asks": []})

    def get_open_interest_hist(self, symbol: str, period: str = "15m", limit: int = 30):
        return self.oi_hist_by_symbol.get(symbol, [])
