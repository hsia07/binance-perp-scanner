#!/usr/bin/env python3
"""Run complete Binance perpetual scanner"""

import sys
import logging
from pathlib import Path

# Add parent directory to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from scanner.runner import ScannerRunner
from scanner import config

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

def main():
    logger.info("Starting Binance Perpetual Scanner")
    logger.info(f"Snapshot will be saved to: {config.SNAPSHOT_PATH}")

    runner = ScannerRunner()

    try:
        success = runner.run()
        if success:
            logger.info("✓ Scan completed successfully")
            return 0
        else:
            logger.error("✗ Scan failed")
            return 1
    except KeyboardInterrupt:
        logger.info("Scan interrupted by user")
        return 130
    except Exception as e:
        logger.exception(f"Unexpected error: {e}")
        return 1

if __name__ == "__main__":
    sys.exit(main())
