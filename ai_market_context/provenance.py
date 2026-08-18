"""Provenance model (Part M - core requirement of this milestone). Every
major data block gets one of these, so a future audit can trace any AI
judgment back to the exact exchange fact and formula it came from.
"""

from typing import Any, Dict, Optional

SOURCE_EXCHANGE = "BINANCE"


def make_provenance(
    endpoint: str,
    symbol: str,
    fetch_timestamp: str,
    exchange_timestamp: Optional[int] = None,
    data_age_ms: Optional[int] = None,
    is_derived: bool = False,
    formula: Optional[str] = None,
    version: Optional[str] = None,
) -> Dict[str, Any]:
    return {
        "source_exchange": SOURCE_EXCHANGE,
        "endpoint": endpoint,
        "symbol": symbol,
        "fetch_timestamp": fetch_timestamp,
        "exchange_timestamp": exchange_timestamp,
        "data_age_ms": data_age_ms,
        "raw_or_derived": "derived" if is_derived else "raw",
        "formula": formula,
        "version": version,
    }
