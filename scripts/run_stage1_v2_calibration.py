#!/usr/bin/env python3
"""Fill matured forward outcomes and regenerate every Stage1 V2 outcome-
calibration report artifact (Part L). Safe to run repeatedly (idempotent -
already-filled outcomes are never recomputed).
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from scanner import config
from scanner.binance_client import BinanceClient
from scanner_v2.calibration import report


def main():
    events_path = str(Path(config.ARTIFACTS_DIR) / "stage1_v2_candidate_events.jsonl")
    outcomes_path = str(Path(config.ARTIFACTS_DIR) / "stage1_v2_forward_outcomes.jsonl")
    out_dir = config.ARTIFACTS_DIR

    client = BinanceClient()
    result = report.generate_all_reports(events_path, outcomes_path, out_dir, client=client)

    print(json.dumps(result, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
