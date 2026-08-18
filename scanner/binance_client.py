import requests
import logging
from typing import Dict, List, Optional
from . import config

logger = logging.getLogger(__name__)

class BinanceClient:
    """Binance API client for market data only (no trading)"""

    def __init__(self, timeout=config.BINANCE_API_TIMEOUT):
        self.base_url = config.BINANCE_BASE_URL
        self.timeout = timeout
        self.session = requests.Session()

    def ping(self) -> bool:
        """Test connectivity to Binance"""
        try:
            response = self.session.get(
                f"{self.base_url}/fapi/v1/ping",
                timeout=self.timeout
            )
            return response.status_code == 200
        except Exception as e:
            logger.error(f"Ping failed: {e}")
            return False

    def get_server_time(self) -> Optional[int]:
        """Get Binance server time (milliseconds)"""
        try:
            response = self.session.get(
                f"{self.base_url}/fapi/v1/time",
                timeout=self.timeout
            )
            if response.status_code == 200:
                return response.json().get("serverTime")
            return None
        except Exception as e:
            logger.error(f"Failed to get server time: {e}")
            return None

    def get_exchange_info(self) -> Optional[Dict]:
        """Get Binance exchangeInfo (all symbols)"""
        try:
            response = self.session.get(
                f"{self.base_url}/fapi/v1/exchangeInfo",
                timeout=self.timeout
            )
            if response.status_code == 200:
                return response.json()
            else:
                logger.error(f"exchangeInfo returned {response.status_code}")
                return None
        except Exception as e:
            logger.error(f"Failed to get exchangeInfo: {e}")
            return None

    def get_ticker_24h(self, symbol: Optional[str] = None) -> Optional[List[Dict]]:
        """Get 24h ticker data"""
        try:
            params = {}
            if symbol:
                params["symbol"] = symbol

            response = self.session.get(
                f"{self.base_url}/fapi/v1/ticker/24hr",
                params=params,
                timeout=self.timeout
            )
            if response.status_code == 200:
                return response.json() if symbol else response.json()
            return None
        except Exception as e:
            logger.error(f"Failed to get ticker_24h: {e}")
            return None

    def get_mark_price(self, symbol: Optional[str] = None) -> Optional[Dict]:
        """Get mark price and funding info"""
        try:
            params = {}
            if symbol:
                params["symbol"] = symbol

            response = self.session.get(
                f"{self.base_url}/fapi/v1/premiumIndex",
                params=params,
                timeout=self.timeout
            )
            if response.status_code == 200:
                return response.json()
            return None
        except Exception as e:
            logger.error(f"Failed to get mark price: {e}")
            return None

    def get_book_ticker(self, symbol: Optional[str] = None) -> Optional[Dict]:
        """Get best bid/ask prices"""
        try:
            params = {}
            if symbol:
                params["symbol"] = symbol

            response = self.session.get(
                f"{self.base_url}/fapi/v1/ticker/bookTicker",
                params=params,
                timeout=self.timeout
            )
            if response.status_code == 200:
                return response.json()
            return None
        except Exception as e:
            logger.error(f"Failed to get book ticker: {e}")
            return None

    def get_klines(
        self, symbol: str, interval: str, limit: int = 100,
        start_time: Optional[int] = None, end_time: Optional[int] = None,
    ) -> Optional[List]:
        """Get kline data. start_time/end_time are optional millisecond
        timestamps (Binance's startTime/endTime) for fetching a specific
        historical window rather than just the latest `limit` candles -
        used by scanner_v2.calibration's forward-outcome engine. Omitted
        by default, so existing callers are unaffected."""
        try:
            params = {
                "symbol": symbol,
                "interval": interval,
                "limit": limit
            }
            if start_time is not None:
                params["startTime"] = start_time
            if end_time is not None:
                params["endTime"] = end_time
            response = self.session.get(
                f"{self.base_url}/fapi/v1/klines",
                params=params,
                timeout=self.timeout
            )
            if response.status_code == 200:
                return response.json()
            return None
        except Exception as e:
            logger.error(f"Failed to get klines for {symbol}: {e}")
            return None

    def get_funding_rate(self, symbol: str, limit: int = 100) -> Optional[List]:
        """Get funding rate history"""
        try:
            params = {
                "symbol": symbol,
                "limit": limit
            }
            response = self.session.get(
                f"{self.base_url}/fapi/v1/fundingRate",
                params=params,
                timeout=self.timeout
            )
            if response.status_code == 200:
                return response.json()
            return None
        except Exception as e:
            logger.error(f"Failed to get funding rate for {symbol}: {e}")
            return None

    def get_open_interest(self, symbol: str) -> Optional[Dict]:
        """Get current open interest"""
        try:
            params = {"symbol": symbol}
            response = self.session.get(
                f"{self.base_url}/fapi/v1/openInterest",
                params=params,
                timeout=self.timeout
            )
            if response.status_code == 200:
                return response.json()
            return None
        except Exception as e:
            logger.error(f"Failed to get OI for {symbol}: {e}")
            return None

    def get_open_interest_hist(self, symbol: str, period: str = "15m", limit: int = 30) -> Optional[List]:
        """Get historical open interest (separate /futures/data/ endpoint
        from get_open_interest's current-only /fapi/v1/openInterest).
        period: one of 5m/15m/30m/1h/2h/4h/6h/12h/1d. Verified live
        2026-08-18 for BTCUSDT - used by ai_market_context for
        candidate-level OI-change context, never full-universe."""
        try:
            params = {"symbol": symbol, "period": period, "limit": limit}
            response = self.session.get(
                f"{self.base_url}/futures/data/openInterestHist",
                params=params,
                timeout=self.timeout
            )
            if response.status_code == 200:
                return response.json()
            return None
        except Exception as e:
            logger.error(f"Failed to get OI history for {symbol}: {e}")
            return None

    def get_order_book(self, symbol: str, limit: int = 20) -> Optional[Dict]:
        """Get order book snapshot"""
        try:
            params = {
                "symbol": symbol,
                "limit": limit
            }
            response = self.session.get(
                f"{self.base_url}/fapi/v1/depth",
                params=params,
                timeout=self.timeout
            )
            if response.status_code == 200:
                return response.json()
            return None
        except Exception as e:
            logger.error(f"Failed to get order book for {symbol}: {e}")
            return None
