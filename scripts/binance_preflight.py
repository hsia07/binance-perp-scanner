#!/usr/bin/env python3
"""Preflight checks for Binance connectivity"""

import sys
import logging
from pathlib import Path

# Add parent directory to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from scanner.binance_client import BinanceClient
from scanner import config

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

def main():
    logger.info("Starting Binance preflight checks...")

    client = BinanceClient()

    # Test 1: Ping
    logger.info("Test 1: PING")
    if client.ping():
        logger.info("✓ PING: PASS")
        ping_status = True
    else:
        logger.error("✗ PING: FAIL")
        ping_status = False

    # Test 2: Server Time
    logger.info("Test 2: SERVER TIME")
    server_time = client.get_server_time()
    if server_time:
        logger.info(f"✓ SERVER TIME: {server_time} (PASS)")
        time_status = True
    else:
        logger.error("✗ SERVER TIME: FAIL")
        time_status = False

    # Test 3: ExchangeInfo
    logger.info("Test 3: EXCHANGEINFO")
    exchange_info = client.get_exchange_info()
    if exchange_info:
        symbol_count = len(exchange_info.get("symbols", []))
        logger.info(f"✓ EXCHANGEINFO: {symbol_count} symbols (PASS)")
        exchange_status = True
        http_status = 200
    else:
        logger.error("✗ EXCHANGEINFO: FAIL")
        exchange_status = False
        http_status = None

    # Summary
    logger.info("\n" + "="*50)
    logger.info("BINANCE PREFLIGHT SUMMARY")
    logger.info("="*50)

    all_pass = ping_status and time_status and exchange_status

    print(f"PING: {'PASS' if ping_status else 'FAIL'}")
    print(f"SERVER TIME: {'PASS' if time_status else 'FAIL'}")
    print(f"EXCHANGEINFO HTTP: {http_status if http_status else 'FAIL'}")
    print(f"EXCHANGEINFO SYMBOL COUNT: {symbol_count if exchange_info else 'N/A'}")
    print(f"\nFINAL: {'PASS' if all_pass else 'FAIL'}")

    return 0 if all_pass else 1

if __name__ == "__main__":
    sys.exit(main())
