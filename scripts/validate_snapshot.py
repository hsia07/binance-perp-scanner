#!/usr/bin/env python3
"""Validate snapshot JSON schema and contents"""

import sys
import json
import logging
from pathlib import Path

# Add parent directory to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from scanner import config

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

def main():
    logger.info("Validating snapshot...")

    snapshot_path = Path(config.SNAPSHOT_PATH)
    if not snapshot_path.exists():
        logger.error(f"Snapshot not found: {snapshot_path}")
        return 1

    try:
        with open(snapshot_path, "r") as f:
            snapshot = json.load(f)

        logger.info("✓ JSON is valid")

        # Check required fields
        required_fields = [
            "scan_id",
            "started_at",
            "completed_at",
            "scan_status",
            "universe",
            "reconciliation",
            "stage1",
            "deep_scan",
            "decisions",
            "audit",
            "roster",
        ]

        missing = [f for f in required_fields if f not in snapshot]
        if missing:
            logger.error(f"✗ Missing fields: {missing}")
            return 1

        logger.info("✓ All required fields present")

        # Check roster
        roster = snapshot.get("roster", [])
        logger.info(f"✓ Roster contains {len(roster)} symbols")

        # Check audit
        audit = snapshot.get("audit", {})
        scan_status = snapshot.get("scan_status")
        logger.info(f"✓ Scan status: {scan_status}")

        # Print summary
        logger.info("\n" + "="*50)
        logger.info("SNAPSHOT VALIDATION SUMMARY")
        logger.info("="*50)
        print(f"Scan ID: {snapshot.get('scan_id')}")
        print(f"Status: {scan_status}")
        print(f"Started: {snapshot.get('started_at')}")
        print(f"Completed: {snapshot.get('completed_at')}")
        print(f"Valid Perpetuals: {audit.get('valid_perpetual_count')}")
        print(f"Stage1 Triggers: {audit.get('stage1_trigger_count')}")
        print(f"Long Decisions: {audit.get('long_count')}")
        print(f"Short Decisions: {audit.get('short_count')}")
        print(f"Roster Entries: {len(roster)}")
        print(f"\nFINAL: PASS")

        return 0

    except json.JSONDecodeError as e:
        logger.error(f"✗ Invalid JSON: {e}")
        return 1
    except Exception as e:
        logger.exception(f"✗ Validation failed: {e}")
        return 1

if __name__ == "__main__":
    sys.exit(main())
