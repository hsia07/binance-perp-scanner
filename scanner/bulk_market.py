import logging
from typing import Dict, List, Set
from .binance_client import BinanceClient

logger = logging.getLogger(__name__)

class BulkMarketReconciliation:
    """Reconcile bulk market feeds against canonical universe"""

    def __init__(self, client: BinanceClient, valid_symbols: List[str]):
        self.client = client
        self.valid_symbols = set(valid_symbols)
        self.reconciliation = {}

    def reconcile_ticker(self) -> Dict:
        """Reconcile 24h ticker against universe"""
        audit = {
            "ticker_raw": 0,
            "ticker_matched": 0,
            "ticker_unmatched": 0,
            "ticker_missing_valid": 0,
            "ticker_unmatched_symbols": [],
            "ticker_missing_valid_symbols": list(self.valid_symbols),
        }

        try:
            ticker_data = self.client.get_ticker_24h()
            if not ticker_data:
                logger.warning("Failed to get ticker_24h")
                return audit

            ticker_symbols = set()
            for ticker in ticker_data:
                symbol = ticker.get("symbol")
                if not symbol:
                    continue
                ticker_symbols.add(symbol)
                if symbol in self.valid_symbols:
                    audit["ticker_matched"] += 1
                    audit["ticker_missing_valid_symbols"].remove(symbol)
                else:
                    audit["ticker_unmatched"] += 1
                    audit["ticker_unmatched_symbols"].append(symbol)

            audit["ticker_raw"] = len(ticker_symbols)
            audit["ticker_missing_valid"] = len(audit["ticker_missing_valid_symbols"])

        except Exception as e:
            logger.error(f"Ticker reconciliation failed: {e}")

        return audit

    def reconcile_mark_price(self) -> Dict:
        """Reconcile mark price/funding against universe"""
        audit = {
            "mark_raw": 0,
            "mark_matched": 0,
            "mark_unmatched": 0,
            "mark_missing_valid": 0,
            "mark_unmatched_symbols": [],
            "mark_missing_valid_symbols": list(self.valid_symbols),
        }

        try:
            mark_data = self.client.get_mark_price()
            if not mark_data:
                logger.warning("Failed to get mark price")
                return audit

            # premiumIndex returns list of all symbols
            if isinstance(mark_data, list):
                mark_symbols = set()
                for mark in mark_data:
                    symbol = mark.get("symbol")
                    if not symbol:
                        continue
                    mark_symbols.add(symbol)
                    if symbol in self.valid_symbols:
                        audit["mark_matched"] += 1
                        if symbol in audit["mark_missing_valid_symbols"]:
                            audit["mark_missing_valid_symbols"].remove(symbol)
                    else:
                        audit["mark_unmatched"] += 1
                        audit["mark_unmatched_symbols"].append(symbol)

                audit["mark_raw"] = len(mark_symbols)
                audit["mark_missing_valid"] = len(audit["mark_missing_valid_symbols"])

        except Exception as e:
            logger.error(f"Mark price reconciliation failed: {e}")

        return audit

    def reconcile_book_ticker(self) -> Dict:
        """Reconcile book ticker against universe"""
        audit = {
            "book_raw": 0,
            "book_matched": 0,
            "book_unmatched": 0,
            "book_missing_valid": 0,
            "book_unmatched_symbols": [],
            "book_missing_valid_symbols": list(self.valid_symbols),
        }

        try:
            book_data = self.client.get_book_ticker()
            if not book_data:
                logger.warning("Failed to get book ticker")
                return audit

            if isinstance(book_data, list):
                book_symbols = set()
                for book in book_data:
                    symbol = book.get("symbol")
                    if not symbol:
                        continue
                    book_symbols.add(symbol)
                    if symbol in self.valid_symbols:
                        audit["book_matched"] += 1
                        if symbol in audit["book_missing_valid_symbols"]:
                            audit["book_missing_valid_symbols"].remove(symbol)
                    else:
                        audit["book_unmatched"] += 1
                        audit["book_unmatched_symbols"].append(symbol)

                audit["book_raw"] = len(book_symbols)
                audit["book_missing_valid"] = len(audit["book_missing_valid_symbols"])

        except Exception as e:
            logger.error(f"Book ticker reconciliation failed: {e}")

        return audit

    def full_reconciliation(self) -> Dict:
        """Run all reconciliations"""
        self.reconciliation = {
            **self.reconcile_ticker(),
            **self.reconcile_mark_price(),
            **self.reconcile_book_ticker(),
        }
        return self.reconciliation
