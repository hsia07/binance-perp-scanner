import logging
from typing import Dict, List
from .binance_client import BinanceClient

logger = logging.getLogger(__name__)

class Stage1Scanner:
    """Lightweight scan of all valid perpetuals"""

    def __init__(self, client: BinanceClient):
        self.client = client
        self.results: Dict[str, Dict] = {}
        self.audit = {
            "stage1_total": 0,
            "stage1_success": 0,
            "stage1_fail": 0,
            "stage1_trigger_count": 0,
            "stage1_trigger_symbols": [],
        }

    def scan_all(self, valid_symbols: List[str]) -> bool:
        """Scan all valid symbols for Stage1"""
        self.audit["stage1_total"] = len(valid_symbols)

        for symbol in valid_symbols:
            try:
                data = self._scan_symbol(symbol)
                if data:
                    self.results[symbol] = data
                    self.audit["stage1_success"] += 1

                    # Check if triggered
                    if data.get("stage1_status") == "STAGE1_TRIGGER":
                        self.audit["stage1_trigger_count"] += 1
                        self.audit["stage1_trigger_symbols"].append(symbol)
                else:
                    self.results[symbol] = {
                        "symbol": symbol,
                        "stage1_status": "STAGE1_FAIL_N8",
                    }
                    self.audit["stage1_fail"] += 1

            except Exception as e:
                logger.error(f"Stage1 scan failed for {symbol}: {e}")
                self.results[symbol] = {
                    "symbol": symbol,
                    "stage1_status": "STAGE1_FAIL_N8",
                }
                self.audit["stage1_fail"] += 1

        return self.audit["stage1_fail"] == 0

    def _scan_symbol(self, symbol: str) -> Dict:
        """Scan single symbol"""
        try:
            # Get ticker24h
            ticker_list = self.client.get_ticker_24h(symbol)
            if not ticker_list:
                return None

            ticker = ticker_list if isinstance(ticker_list, dict) else (ticker_list[0] if ticker_list else None)
            if not ticker:
                return None

            # Get mark price
            mark_list = self.client.get_mark_price(symbol)
            if not mark_list:
                return None

            mark = mark_list if isinstance(mark_list, dict) else (mark_list[0] if mark_list else None)
            if not mark:
                return None

            # Get book ticker
            book_list = self.client.get_book_ticker(symbol)
            if not book_list:
                return None

            book = book_list if isinstance(book_list, dict) else (book_list[0] if book_list else None)
            if not book:
                return None

            # Extract key metrics
            last_price = float(ticker.get("lastPrice", 0))
            mark_price = float(mark.get("markPrice", 0))
            index_price = float(mark.get("indexPrice", 0))
            # 24h quote-asset (USDT) volume. Binance's ticker/24hr response
            # field is "quoteVolume" ("volume" is base-asset volume, a
            # different unit). No fallback to 0: if the field is genuinely
            # absent, volume_24h stays None so callers cannot mistake
            # "unknown" for "zero volume".
            quote_volume_raw = ticker.get("quoteVolume")
            volume_24h = float(quote_volume_raw) if quote_volume_raw is not None else None
            price_change_24h = float(ticker.get("priceChangePercent", 0))
            bid = float(book.get("bidPrice", 0))
            ask = float(book.get("askPrice", 0))
            spread = ask - bid if ask > 0 and bid > 0 else 0
            spread_bps = (spread / mark_price * 10000) if mark_price > 0 else 0
            funding_rate = float(mark.get("lastFundingRate", 0))

            # Simple trigger logic (can be enhanced)
            is_trigger = (
                abs(price_change_24h) > 5 or  # Large price move
                (volume_24h is not None and volume_24h > 1000000000) or  # High volume
                abs(funding_rate) > 0.05 or  # Extreme funding
                spread_bps > 50  # Wide spread indicates opportunity
            )

            return {
                "symbol": symbol,
                "stage1_status": "STAGE1_TRIGGER" if is_trigger else "STAGE1_PASS_NO_TRIGGER",
                "last_price": last_price,
                "mark_price": mark_price,
                "index_price": index_price,
                "price_change_24h": price_change_24h,
                "volume_24h": volume_24h,
                "bid": bid,
                "ask": ask,
                "spread": spread,
                "spread_bps": spread_bps,
                "funding_rate": funding_rate,
            }

        except Exception as e:
            logger.error(f"Error scanning {symbol}: {e}")
            return None

    def get_triggers(self) -> List[str]:
        """Get list of triggered symbols"""
        return self.audit["stage1_trigger_symbols"].copy()
