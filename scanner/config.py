import os
from dotenv import load_dotenv
from datetime import datetime

load_dotenv()

# Binance API
BINANCE_BASE_URL = "https://fapi.binance.com"
BINANCE_API_TIMEOUT = 30

# Scan Settings
SCAN_TIMEOUT_SECONDS = int(os.getenv("SCAN_TIMEOUT_SECONDS", "600"))
MAX_CONCURRENT_SYMBOLS = int(os.getenv("MAX_CONCURRENT_SYMBOLS", "50"))
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO")

# Deep Scan
KLINE_LOOKBACK_HOURS = int(os.getenv("KLINE_LOOKBACK_HOURS", "24"))
OI_LOOKBACK_HOURS = int(os.getenv("OI_LOOKBACK_HOURS", "24"))
FUNDING_LOOKBACK_HOURS = int(os.getenv("FUNDING_LOOKBACK_HOURS", "24"))

# Decision Gate
MIN_RR = float(os.getenv("MIN_RR", "1.5"))
MAX_PRICE_DISTANCE_ATR = float(os.getenv("MAX_PRICE_DISTANCE_ATR", "1.0"))
EXTREME_LIQUIDATION_THRESHOLD = float(os.getenv("EXTREME_LIQUIDATION_THRESHOLD", "0.15"))

# Paths
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ARTIFACTS_DIR = os.path.join(PROJECT_ROOT, "artifacts")
LOGS_DIR = os.path.join(PROJECT_ROOT, "logs")
CONFIG_DIR = os.path.join(PROJECT_ROOT, "config")

# Ensure directories exist
os.makedirs(ARTIFACTS_DIR, exist_ok=True)
os.makedirs(LOGS_DIR, exist_ok=True)

# Snapshot
SNAPSHOT_PATH = os.path.join(ARTIFACTS_DIR, "binance_usdm_snapshot.json")
