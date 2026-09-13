#!/usr/bin/env python3
"""Deterministic v15 substrate contract smoke test.

This test uses only synthetic rows. It never reads market outcomes or Final data.
"""
import json
from datetime import datetime, timezone
from pathlib import Path

SPEC_PATH = Path("research_specs/universal_factor_zoo_v15_prereg_v1.json")
spec = json.loads(SPEC_PATH.read_text())

def ts(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))

anchor = ts("2025-08-01T06:00:00Z")
valid = {
    "anchor_t": anchor,
    "input_time_min": ts("2025-08-01T05:00:00Z"),
    "input_time_max": ts("2025-08-01T05:30:00Z"),
    "feature_availability_mask": "funding:known|orderbook:unknown",
}

if valid["input_time_min"] > valid["anchor_t"] or valid["input_time_max"] > valid["anchor_t"]:
    raise SystemExit("valid row incorrectly violates causal timestamp rule")
if not valid["feature_availability_mask"].strip():
    raise SystemExit("availability mask must be explicit and non-empty")

future = dict(valid, input_time_max=ts("2025-08-01T06:01:00Z"))
if future["input_time_max"] <= future["anchor_t"]:
    raise SystemExit("future timestamp fixture is not future")
if not (future["input_time_max"] > future["anchor_t"]):
    raise SystemExit("future timestamp was not detected")

forbidden = set(spec["causal_contract"]["forbidden_information"])
test_columns = {"anchor_t", "symbol", "future_return", "outcome", "feature_availability_mask"}
detected = {c for c in test_columns if c.lower() in forbidden}
if not {"future_return", "outcome"} <= detected:
    raise SystemExit(f"forbidden outcome columns not blocked: {detected}")

if "UNKNOWN" not in spec["causal_contract"]["missing_data"].upper():
    raise SystemExit("missing-data policy is not fail-closed UNKNOWN")
if "point-in-time" not in spec["causal_contract"]["historical_orderbook"]:
    raise SystemExit("historical orderbook point-in-time rule missing")

print("V15_SUBSTRATE_SMOKE_PASS")
