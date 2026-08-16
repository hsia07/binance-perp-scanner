import logging
from typing import Dict, List, Tuple, Set
from collections import Counter

logger = logging.getLogger(__name__)

class UniverseBuilder:
    """Build and validate canonical Binance perpetual universe"""

    def __init__(self):
        self.raw_symbols: List[Dict] = []
        self.deduped_symbols: Dict[str, Dict] = {}
        self.valid_perpetuals: Dict[str, Dict] = {}
        self.excluded: Dict[str, Dict] = {}
        self.audit: Dict = {}

    def parse_exchange_info(self, exchange_info: Dict) -> bool:
        """Parse exchangeInfo and build universe"""
        try:
            if not exchange_info or "symbols" not in exchange_info:
                logger.error("Invalid exchangeInfo: missing symbols")
                return False

            self.raw_symbols = exchange_info.get("symbols", [])

            # Step 1: Deduplicate by symbol
            self._deduplicate()

            # Step 2: Classify into valid/excluded
            self._classify()

            # Step 3: Validate hard invariant
            if not self._check_invariant():
                logger.error("Universe invariant failed!")
                return False

            return True
        except Exception as e:
            logger.error(f"Failed to parse exchangeInfo: {e}")
            return False

    def _deduplicate(self):
        """Remove duplicate symbols, keep last occurrence"""
        self.deduped_symbols = {}
        for symbol_data in self.raw_symbols:
            symbol = symbol_data.get("symbol")
            if symbol:
                self.deduped_symbols[symbol] = symbol_data

    def _classify(self):
        """Classify into valid perpetuals and excluded"""
        self.valid_perpetuals = {}
        self.excluded = {}

        for symbol, symbol_data in self.deduped_symbols.items():
            status = symbol_data.get("status")
            contract_type = symbol_data.get("contractType")

            # Must be TRADING
            if status != "TRADING":
                self.excluded[symbol] = {
                    **symbol_data,
                    "excluded_reason": f"status={status}"
                }
                continue

            # Must be PERPETUAL or TRADIFI_PERPETUAL
            if contract_type not in ["PERPETUAL", "TRADIFI_PERPETUAL"]:
                self.excluded[symbol] = {
                    **symbol_data,
                    "excluded_reason": f"contractType={contract_type}"
                }
                continue

            # This is valid
            self.valid_perpetuals[symbol] = symbol_data

    def _check_invariant(self) -> bool:
        """
        Hard invariant:
        deduped_count == valid_count + excluded_count
        AND valid ∩ excluded == ∅
        AND valid ∪ excluded == deduped
        """
        deduped_count = len(self.deduped_symbols)
        valid_count = len(self.valid_perpetuals)
        excluded_count = len(self.excluded)

        # Check sum
        if deduped_count != valid_count + excluded_count:
            logger.error(
                f"Invariant failed: {deduped_count} != {valid_count} + {excluded_count}"
            )
            return False

        # Check disjoint
        intersection = set(self.valid_perpetuals.keys()) & set(self.excluded.keys())
        if intersection:
            logger.error(f"Invariant failed: valid ∩ excluded = {intersection}")
            return False

        # Check union
        union = set(self.valid_perpetuals.keys()) | set(self.excluded.keys())
        if union != set(self.deduped_symbols.keys()):
            logger.error(f"Invariant failed: union mismatch")
            return False

        return True

    def build_audit(self):
        """Build audit report"""
        excluded_reason_counter = Counter()
        for excluded_data in self.excluded.values():
            reason = excluded_data.get("excluded_reason", "unknown")
            excluded_reason_counter[reason] += 1

        self.audit = {
            "exchange_info_success": True,
            "raw_symbol_count": len(self.raw_symbols),
            "raw_deduped_count": len(self.deduped_symbols),
            "valid_perpetual_count": len(self.valid_perpetuals),
            "excluded_count": len(self.excluded),
            "excluded_reason_counts": dict(excluded_reason_counter),
            "raw_equals_valid_plus_excluded": (
                len(self.raw_symbols) ==
                len(self.valid_perpetuals) + len(self.excluded)
            ),
            "invariant_pass": self._check_invariant(),
        }

    def get_valid_symbols(self) -> List[str]:
        """Get list of valid perpetual symbols"""
        return list(self.valid_perpetuals.keys())

    def get_valid_perpetuals_data(self) -> Dict[str, Dict]:
        """Get full valid perpetuals data"""
        return self.valid_perpetuals.copy()
