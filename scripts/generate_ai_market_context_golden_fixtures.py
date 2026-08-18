#!/usr/bin/env python3
"""Generate/refresh the 3 golden ai_market_context fixtures (Part T):
LONG, SHORT, DATA_QUALITY_REJECT. Deterministic - re-running with no code
changes reproduces byte-identical JSON and the same snapshot_hash. If a
schema/behavior change is intentional, re-run this to refresh the goldens
and bump schema_version per the "any schema change must be a version bump"
rule.
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from scanner import config as scanner_config
from tests.ai_market_context_golden_fixtures import GOLDEN_BUILDERS


def main():
    out_dir = Path(scanner_config.ARTIFACTS_DIR) / "ai_market_context_golden_fixtures"
    out_dir.mkdir(parents=True, exist_ok=True)

    for name, build_fn in GOLDEN_BUILDERS.items():
        snap, _client = build_fn()
        out_path = out_dir / f"{name}.json"
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(snap, f, indent=2, sort_keys=True, default=str)
        print(f"{name}: snapshot_id={snap['snapshot_id']} hash={snap['snapshot_hash']} ai_eligible={snap['data_quality']['ai_eligible']}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
