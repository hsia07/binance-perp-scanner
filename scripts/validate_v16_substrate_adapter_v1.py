#!/usr/bin/env python3
"""Validate the v15 frozen substrate against the v16 Gods input contract.

This adapter intentionally does not infer unavailable fields. Missing v16 inputs
must remain UNKNOWN and must never be converted into an ALLOW decision.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from scripts.gods_overlay_contract_v1 import evaluate

REQUIRED_COLUMNS = {
    "anchor_t",
    "symbol",
    "median_daily_quotevol_7d",
    "quotevol_6h_vs_7d_mean6h",
    "ret_6h",
    "ret_7d",
    "ret_6h_percentile",
    "ret_7d_percentile",
    "distance_to_7d_low",
    "atr14_1h_pct",
    "trailing_7d_bar_count",
    "eligible_universe_n",
    "selected_universe_n",
    "realized_funding_sum_72h",
    "taker_long_short_ratio_last",
    "open_interest_change_72h",
}
START = datetime(2025, 9, 13, tzinfo=timezone.utc)
END = datetime(2026, 3, 13, tzinfo=timezone.utc)


def _iso_from_ms(value: str) -> str:
    timestamp = int(value)
    return datetime.fromtimestamp(timestamp / 1000, tz=timezone.utc).isoformat().replace("+00:00", "Z")


def _finite(value: str) -> bool:
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


def validate_csv(path: str | Path) -> dict[str, Any]:
    csv_path = Path(path)
    rows = []
    with csv_path.open(newline="") as handle:
        reader = csv.DictReader(handle)
        columns = set(reader.fieldnames or [])
        missing_columns = sorted(REQUIRED_COLUMNS - columns)
        if missing_columns:
            raise ValueError(f"substrate missing columns: {','.join(missing_columns)}")
        for row_number, row in enumerate(reader, start=2):
            anchor = datetime.fromtimestamp(int(row["anchor_t"]) / 1000, tz=timezone.utc)
            if not START <= anchor < END:
                raise ValueError(f"row {row_number} anchor outside frozen window")
            if not row["symbol"]:
                raise ValueError(f"row {row_number} has empty symbol")
            for field in REQUIRED_COLUMNS - {"anchor_t", "symbol"}:
                if not _finite(row[field]):
                    raise ValueError(f"row {row_number} has invalid numeric {field}")
            rows.append(row)

    seen = {(row["anchor_t"], row["symbol"]) for row in rows}
    if len(seen) != len(rows):
        raise ValueError("duplicate anchor/symbol rows")

    unknown_counts: dict[str, int] = {}
    allow_count = 0
    for row in rows:
        anchor = _iso_from_ms(row["anchor_t"])
        context = {
            "anchor_ts": anchor,
            "generated_at": anchor,
            "input_time_bounds": [
                (datetime.fromisoformat(anchor.replace("Z", "+00:00")) - timedelta(hours=1))
                .isoformat()
                .replace("+00:00", "Z"),
                anchor,
            ],
        }
        # Direction is inherited from the frozen v15 stress execution policy.
        # No unavailable v16 fields are imputed from v15 outcomes.
        result = evaluate({"candidate_direction": "SHORT"}, context)
        if result["decision"] == "ALLOW":
            allow_count += 1
        for agent in result["unknown_agents"]:
            unknown_counts[agent] = unknown_counts.get(agent, 0) + 1

    if allow_count:
        raise AssertionError("adapter converted incomplete substrate into ALLOW")

    return {
        "status": "PASS_FAIL_CLOSED",
        "rows": len(rows),
        "allow_count": allow_count,
        "unknown_counts": unknown_counts,
        "window_start": START.isoformat().replace("+00:00", "Z"),
        "window_end_exclusive": END.isoformat().replace("+00:00", "Z"),
        "interpretation": "The frozen v15 substrate is causally valid for the listed fields but is incomplete for v16 Gods evaluation; no trade may pass until a new point-in-time adapter supplies the missing fields.",
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("csv_path")
    parser.add_argument("--output", default=None)
    args = parser.parse_args()
    report = validate_csv(args.csv_path)
    text = json.dumps(report, indent=2, sort_keys=True)
    print(text)
    if args.output:
        Path(args.output).write_text(text + "\n")


if __name__ == "__main__":
    main()
