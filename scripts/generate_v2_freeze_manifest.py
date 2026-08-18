#!/usr/bin/env python3
"""Generate/refresh artifacts/stage1_v2_freeze_manifest.json (Part A).

Run this ONCE at the start of an outcome-calibration milestone, before any
analysis. tests/test_stage1_v2_calibration.py asserts the source hashes in
this file match the live scanner_v2 source files for the rest of the
milestone - if they ever diverge, the score formula was touched, which
this milestone is not allowed to do.
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from scanner import config
from scanner_v2.calibration import freeze


def main():
    manifest = freeze.build_freeze_manifest()
    manifest["manifest_hash"] = freeze.manifest_hash(manifest)

    out_path = Path(config.ARTIFACTS_DIR) / "stage1_v2_freeze_manifest.json"
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2, sort_keys=True)

    print(f"commit_hash: {manifest['commit_hash']}")
    print(f"manifest_hash: {manifest['manifest_hash']}")
    print(f"source files hashed: {list(manifest['source_hashes'].keys())}")
    print(f"written to: {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
