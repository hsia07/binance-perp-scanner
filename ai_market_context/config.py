"""ai_market_context configuration - separate from scanner/config.py and
scanner_v2/config.py, no shared mutable state with either.
"""

import os

# Kline lookback per timeframe (closed candles). 1h/4h/1d are the AI
# decision core (Part D); 5m/15m are execution/confirmation context only.
# Enough bars for a real ATR(14)/RVOL(20) plus recent-high/low context.
KLINE_LIMITS = {
    "5m": 50,
    "15m": 50,
    "1h": 60,
    "4h": 60,
    "1d": 60,
}

ATR_PERIOD = 14
RVOL_PERIOD = 20
RECENT_HIGH_LOW_LOOKBACK = 20  # bars, same convention as scanner/deep_scan.py's highest_20/lowest_20

# Liquidity depth bands (Part J)
DEPTH_BANDS_BPS = [5, 10, 25]

# OI history (Part H) - conditional on candidate-level cost only, verified
# live 2026-08-18 that /futures/data/openInterestHist works.
OI_HIST_PERIOD = "15m"
OI_HIST_LIMIT = int(os.getenv("AMC_OI_HIST_LIMIT", "20"))  # covers >=4h of 15m buckets

# Payload-size sanity bound (Part P) - the normalized AI snapshot, not the
# optional raw-evidence artifact.
MAX_SNAPSHOT_BYTES = int(os.getenv("AMC_MAX_SNAPSHOT_BYTES", "65536"))  # 64KB
