#!/usr/bin/env python3
"""Build FrozenDecisionSnapshotV1 records from the scanner artifact (M1A).

Reads artifacts/binance_usdm_snapshot.json (never touches Binance or any
LLM), selects eligible LONG/SHORT candidates deterministically, and writes
one frozen snapshot per candidate plus DECISION_SNAPSHOT_CREATED/REJECTED
audit events. This is a read-only consumer of the scanner's output - it
does not modify scan_status, scores, triggers, or veto decisions.
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from decision_snapshot import builder
from scanner import config


def main():
    artifact_path = config.SNAPSHOT_PATH
    out_dir = Path(config.ARTIFACTS_DIR) / "decision_snapshots"
    out_dir.mkdir(parents=True, exist_ok=True)
    events_log_path = str(Path(config.LOGS_DIR) / "decision_snapshot_events.jsonl")

    result = builder.build_snapshots_for_run(artifact_path, events_log_path=events_log_path)

    print(f"scan_run_id: {result['scan_run_id']}")
    print(f"source_artifact_sha256: {result['source_artifact_sha256']}")
    print(f"snapshots created: {len(result['snapshots'])}")
    print(f"rejections: {len(result['rejections'])}")

    for snap in result["snapshots"]:
        out_path = out_dir / f"{snap['snapshot_id']}.json"
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(dict(snap), f, indent=2, sort_keys=True)

    if result["rejections"]:
        print("\nRejections:")
        for r in result["rejections"]:
            print(f"  {r['symbol']}: {r['reason_code']} ({r['detail']})")

    return 0 if result["scan_run_id"] is not None else 1


if __name__ == "__main__":
    sys.exit(main())
