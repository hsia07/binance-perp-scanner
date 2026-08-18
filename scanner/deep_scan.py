import logging
from typing import Dict, List, Optional
from .binance_client import BinanceClient
from .indicators import TechnicalIndicators

logger = logging.getLogger(__name__)

class DeepScanner:
    """Deep technical analysis on Stage1 triggers"""

    def __init__(self, client: BinanceClient):
        self.client = client
        self.indicators = TechnicalIndicators()
        self.results: Dict[str, Dict] = {}
        self.audit = {
            "deep_scan_required": 0,
            "deep_scan_complete": 0,
            "deep_scan_fail": 0,
        }

    def scan_triggers(self, trigger_symbols: List[str]) -> bool:
        """Deep scan all triggered symbols"""
        self.audit["deep_scan_required"] = len(trigger_symbols)

        for symbol in trigger_symbols:
            try:
                data = self._deep_scan_symbol(symbol)
                if data:
                    self.results[symbol] = data
                    self.audit["deep_scan_complete"] += 1
                else:
                    self.results[symbol] = {
                        "symbol": symbol,
                        "deep_scan_status": "DEEP_SCAN_FAIL",
                    }
                    self.audit["deep_scan_fail"] += 1
            except Exception as e:
                logger.error(f"Deep scan failed for {symbol}: {e}")
                self.results[symbol] = {
                    "symbol": symbol,
                    "deep_scan_status": "DEEP_SCAN_FAIL",
                }
                self.audit["deep_scan_fail"] += 1

        return self.audit["deep_scan_fail"] == 0

    def _deep_scan_symbol(self, symbol: str) -> Optional[Dict]:
        """Perform deep analysis on single symbol"""
        try:
            # Get klines (multiple timeframes)
            klines_5m = self.client.get_klines(symbol, "5m", limit=288)  # 24h of 5m
            klines_15m = self.client.get_klines(symbol, "15m", limit=96)  # 24h of 15m
            # EMA-26 needs at least 26 data points; the old limit=24 (24h of
            # 1h candles) made 1h ema_26 structurally always None, which in
            # turn made _check_ema_cross() always return "UNKNOWN" for 1h.
            # 100 gives ~74 warm-up bars beyond the 26 minimum - past the
            # point (~26+39=65 bars, from (1-2/27)^n<5%) where the EMA's
            # SMA-seeded warm-up has decayed to <5% influence - while
            # staying inside Binance's weight=1 bracket for this endpoint
            # (measured: limit<=100 costs weight 1, same as the old
            # limit=24; limit=200 already costs weight 2).
            klines_1h = self.client.get_klines(symbol, "1h", limit=100)


            if not (klines_5m and klines_15m and klines_1h):
                logger.warning(f"Missing klines for {symbol}")
                return None

            # Calculate indicators
            indicators_5m = self._calculate_indicators(klines_5m, "5m")
            indicators_15m = self._calculate_indicators(klines_15m, "15m")
            indicators_1h = self._calculate_indicators(klines_1h, "1h")

            # Get funding history
            funding_history = self.client.get_funding_rate(symbol, limit=100)
            avg_funding = 0
            if funding_history:
                avg_funding = sum(float(f.get("fundingRate", 0)) for f in funding_history) / len(funding_history)

            # Get current OI
            oi_data = self.client.get_open_interest(symbol)
            oi = 0
            if oi_data:
                oi = float(oi_data.get("openInterest", 0))

            # Get order book
            book = self.client.get_order_book(symbol, limit=20)
            bid_depth = 0
            ask_depth = 0
            if book:
                bid_depth = sum(float(b[1]) for b in book.get("bids", []))
                ask_depth = sum(float(a[1]) for a in book.get("asks", []))

            return {
                "symbol": symbol,
                "deep_scan_status": "DEEP_SCAN_COMPLETE",
                "indicators_5m": indicators_5m,
                "indicators_15m": indicators_15m,
                "indicators_1h": indicators_1h,
                "avg_funding": avg_funding,
                "open_interest": oi,
                "bid_depth": bid_depth,
                "ask_depth": ask_depth,
                "klines_5m_count": len(klines_5m),
                "klines_15m_count": len(klines_15m),
                "klines_1h_count": len(klines_1h),
            }

        except Exception as e:
            logger.error(f"Deep scan calculation failed for {symbol}: {e}")
            return None

    def _calculate_indicators(self, klines: List, timeframe: str) -> Dict:
        """Calculate technical indicators from klines"""
        try:
            closes = [float(k[4]) for k in klines]  # Close price is index 4
            highs = [float(k[2]) for k in klines]   # High price
            lows = [float(k[3]) for k in klines]    # Low price
            volumes = [float(k[7]) for k in klines] # Quote asset volume

            if len(closes) < 2:
                return {}

            # Simple indicators
            ema_12 = self.indicators.ema(closes, 12)
            ema_26 = self.indicators.ema(closes, 26)
            rsi = self.indicators.rsi(closes, 14)
            atr = self.indicators.atr(highs, lows, closes, 14)
            rvol = self.indicators.rvol(volumes, 20)

            # Structure analysis
            highest = max(highs[-20:]) if len(highs) >= 20 else max(highs)
            lowest = min(lows[-20:]) if len(lows) >= 20 else min(lows)
            current = closes[-1] if closes else 0

            return {
                "timeframe": timeframe,
                "ema_12": ema_12,
                "ema_26": ema_26,
                "rsi": rsi,
                "atr": atr,
                "rvol": rvol,
                "highest_20": highest,
                "lowest_20": lowest,
                "current_price": current,
                "price_from_high": ((current - highest) / highest * 100) if highest > 0 else 0,
            }

        except Exception as e:
            logger.error(f"Indicator calculation failed: {e}")
            return {}
