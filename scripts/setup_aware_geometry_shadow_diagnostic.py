#!/usr/bin/env python3
"""SETUP_AWARE_GEOMETRY_GATE_M1 Phase 9/10/11 - shadow-only diagnostic.

For real, production, gate-evaluated candidates: runs BOTH the legacy
geometry_adapter (unchanged, still production) and the new
setup_aware_geometry module (Part J2, shadow-only) against the SAME
freshly-built live context, and persists both results side by side to a
NEW artifact file. Never writes to strict_candidate_gate_seen_ids.jsonl,
never calls dedupe_store, never affects production routing, never places
an order, never calls the AI layer.

Replay classification (see PHASE 10 of the milestone spec):
  EXACT_REPLAY    - would require the ORIGINAL context snapshot used at
                    evaluation time. Never persisted anywhere in this
                    codebase (confirmed across several earlier
                    milestones this session) - so this is always 0.
                    Documented here rather than silently omitted.
  PARTIAL_REPLAY  - the candidate's own identity/setup_family/direction
                    fields ARE the real, persisted ones, but geometry is
                    computed against CURRENT live market data (not what
                    existed at the original evaluated_at) since no
                    original snapshot survives.
  NOT_REPLAYABLE  - candidate_event_id from strict_candidate_gate_seen_ids
                    has no matching record in stage1_v2_candidate_events.jsonl
                    at all (a lineage gap) - not even identity is known.
"""
import json
import sys
import time
from pathlib import Path
from collections import Counter

sys.path.insert(0, str(Path(__file__).parent.parent))

from scanner import config
from scanner.binance_client import BinanceClient
from ai_market_context import builder as amc_builder
from ai_market_context import identity as amc_identity
from strict_candidate_gate import identity_adapter, geometry_adapter
from strict_candidate_gate import pre_context_gate as pre_gate_mod
from strict_candidate_gate import setup_aware_geometry as sag

KNOWN_TEST_IDS = {
    "ec28651ecd22898fe7d3e49e", "a318a56fb1020da4907228f3",
    "7c78059c406465c1e71c8985", "345adb194983763b226a2b58",
    "adf4a0e6819726372fc65973",
}
REQUEST_PACING_SECONDS = 0.3


def main():
    artifacts = Path(config.ARTIFACTS_DIR)
    seen_path = artifacts / "strict_candidate_gate_seen_ids.jsonl"
    events_path = artifacts / "stage1_v2_candidate_events.jsonl"
    out_path = artifacts / "setup_aware_geometry_shadow_diagnostic.jsonl"

    real_ids = []
    with open(seen_path, encoding="utf-8") as f:
        for line in f:
            d = json.loads(line)
            cid = d.get("candidate_event_id")
            if cid and cid not in KNOWN_TEST_IDS:
                real_ids.append((cid, d.get("evaluated_at")))
    real_id_set = {cid for cid, _ in real_ids}

    by_id = {}
    with open(events_path, encoding="utf-8") as f:
        for line in f:
            d = json.loads(line)
            eid = d.get("event_id")
            if eid in real_id_set:
                by_id[eid] = d

    replay_class = Counter()
    not_found = [cid for cid, _ in real_ids if cid not in by_id]
    replay_class["NOT_REPLAYABLE"] = len(not_found)
    replay_class["EXACT_REPLAY"] = 0  # never possible - see module docstring

    throwaway_dedupe = "/tmp/setup_aware_shadow_dedupe_scratch.jsonl"
    if Path(throwaway_dedupe).exists():
        Path(throwaway_dedupe).unlink()

    client = BinanceClient()
    old_status_by_family = {}
    new_status_by_family = {}
    old_reason_by_family = {}
    new_reason_by_family = {}
    rows_written = 0
    errors = 0

    matched = [(cid, ts) for cid, ts in real_ids if cid in by_id]
    print(f"real_gate_evaluated: {len(real_ids)}  matched_identity: {len(matched)}  not_replayable: {len(not_found)}")

    with open(out_path, "w", encoding="utf-8") as out_f:
        for i, (cid, evaluated_at) in enumerate(matched):
            raw = by_id[cid]
            family = raw.get("setup_family")
            try:
                pre_result = pre_gate_mod.run_pre_context_gate(
                    raw, identity_adapter.SOURCE_V2_SHADOW,
                    evaluated_at or raw.get("candidate_timestamp"),
                    dedupe_path=throwaway_dedupe,
                )
                if pre_result.status != pre_gate_mod.STATUS_PASS:
                    continue  # only meaningful to compare geometry once pre-context already passed
                origin_trace = amc_identity.extract_v2_trace(raw)
                snapshot = amc_builder.build_ai_market_context(
                    pre_result.identity, origin_trace, client,
                    snapshot_timestamp=evaluated_at or raw.get("candidate_timestamp"),
                )

                indicators_1h = geometry_adapter.build_indicators_1h_from_context(snapshot)
                old_geometry, old_diag = geometry_adapter.resolve_geometry(pre_result.identity, None, snapshot)
                # Same MIN_RR/MAX_PRICE_DISTANCE_ATR thresholds post_context_gate.py
                # itself uses (imported unchanged into setup_aware_geometry.py) -
                # applied here to the OLD geometry's own anchor for a true old-model verdict.
                if old_geometry is None:
                    old_verdict, old_reason = "GEOMETRY_NOT_AVAILABLE", "GEOMETRY_NOT_AVAILABLE"
                elif old_geometry["rr"] < sag.MIN_RR or old_geometry["price_distance_atr"] > sag.MAX_PRICE_DISTANCE_ATR:
                    old_verdict, old_reason = "REJECT", "REJECT_GEOMETRY"
                else:
                    old_verdict, old_reason = "PASS", "PASS_GEOMETRY"

                new_result = sag.evaluate_setup_aware_geometry(family, indicators_1h)
                new_verdict = new_result["status"]
                new_reason = new_result["reason_codes"][0] if new_result["reason_codes"] else "PASS_GEOMETRY"

                old_status_by_family.setdefault(family, Counter())[old_verdict] += 1
                new_status_by_family.setdefault(family, Counter())[new_verdict] += 1
                old_reason_by_family.setdefault(family, Counter())[old_reason] += 1
                new_reason_by_family.setdefault(family, Counter())[new_reason] += 1

                row = {
                    "candidate_event_id": cid, "symbol": raw.get("symbol"), "setup_family": family,
                    "direction": raw.get("v2_direction"), "original_evaluated_at": evaluated_at,
                    "replay_classification": "PARTIAL_REPLAY",
                    "old_geometry_result": old_verdict, "old_geometry_reason": old_reason,
                    "old_geometry": old_geometry,
                    "new_geometry_result": new_verdict, "new_geometry_reason": new_reason,
                    "new_geometry": new_result["geometry"],
                }
                out_f.write(json.dumps(row, sort_keys=True, default=str) + "\n")
                rows_written += 1
                replay_class["PARTIAL_REPLAY"] += 1
            except Exception as e:
                errors += 1
                out_f.write(json.dumps({"candidate_event_id": cid, "error": repr(e), "replay_classification": "PARTIAL_REPLAY_ERROR"}, default=str) + "\n")

            if i % 20 == 0:
                print(f"  progress: {i+1}/{len(matched)}  written={rows_written}  errors={errors}")
            time.sleep(REQUEST_PACING_SECONDS)

    if Path(throwaway_dedupe).exists():
        Path(throwaway_dedupe).unlink()

    print("\n=== replay classification ===")
    print(dict(replay_class))

    print("\n=== OLD geometry result by family ===")
    for fam, counts in old_status_by_family.items():
        print(f"  {fam}: {dict(counts)}")
    print("\n=== NEW geometry result by family ===")
    for fam, counts in new_status_by_family.items():
        print(f"  {fam}: {dict(counts)}")

    print(f"\nWrote {rows_written} comparison rows to {out_path} (errors: {errors})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
