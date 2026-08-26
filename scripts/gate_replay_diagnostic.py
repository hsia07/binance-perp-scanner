#!/usr/bin/env python3
"""RESEARCH_PIPELINE_CHECKPOINT_AUG26 - read-only gate replay diagnostic.

Deterministically re-runs PRE_CONTEXT_GATE (uses only already-persisted
candidate fields - no live data needed, so this genuinely reproduces the
same PRE_CONTEXT_GATE decision the original evaluation made) for every
real, production, gate-evaluated candidate. POST_CONTEXT_GATE needs a
live ai_market_context snapshot, which was never persisted historically
- a fresh POST_CONTEXT_GATE run here uses CURRENT market data, so it is
diagnostic re-evaluation, not a true historical replay, and is reported
as such, never conflated with the real original decision.

Never writes to the real dedupe_store (uses a throwaway path) and never
tunes any threshold. Read-only against production artifacts.
"""
import json
import sys
from pathlib import Path
from collections import Counter

sys.path.insert(0, str(Path(__file__).parent.parent))

from scanner import config
from scanner.binance_client import BinanceClient
from ai_market_context import builder as amc_builder
from ai_market_context import identity as amc_identity
from strict_candidate_gate import identity_adapter
from strict_candidate_gate import pre_context_gate as pre_gate_mod
from strict_candidate_gate import post_context_gate as post_gate_mod

KNOWN_TEST_IDS = {
    "ec28651ecd22898fe7d3e49e", "a318a56fb1020da4907228f3",
    "7c78059c406465c1e71c8985", "345adb194983763b226a2b58",
    "adf4a0e6819726372fc65973",
}


def main():
    artifacts = Path(config.ARTIFACTS_DIR)
    seen_path = artifacts / "strict_candidate_gate_seen_ids.jsonl"
    events_path = artifacts / "stage1_v2_candidate_events.jsonl"

    real_ids = []
    with open(seen_path, encoding="utf-8") as f:
        for line in f:
            d = json.loads(line)
            cid = d.get("candidate_event_id")
            if cid and cid not in KNOWN_TEST_IDS:
                real_ids.append((cid, d.get("evaluated_at")))
    real_id_set = {cid for cid, _ in real_ids}
    print(f"real_gate_evaluated_candidate_ids: {len(real_id_set)}")

    by_id = {}
    with open(events_path, encoding="utf-8") as f:
        for line in f:
            d = json.loads(line)
            eid = d.get("event_id")
            if eid in real_id_set:
                by_id[eid] = d

    print(f"matched_to_candidate_events_records: {len(by_id)}")
    print(f"NOT_FOUND_in_candidate_events (lineage gap, reported not guessed): {len(real_id_set) - len(by_id)}")

    throwaway_dedupe_path = "/tmp/gate_replay_diagnostic_dedupe_scratch.jsonl"
    if Path(throwaway_dedupe_path).exists():
        Path(throwaway_dedupe_path).unlink()

    pre_status_counts = Counter()
    pre_reason_counts = Counter()
    passed_pre_context = []  # (cid, evaluated_at, raw, identity, source_mode)

    for cid, evaluated_at in real_ids:
        raw = by_id.get(cid)
        if raw is None:
            pre_status_counts["NOT_FOUND_IN_CANDIDATE_EVENTS"] += 1
            continue
        eval_ts = evaluated_at or raw.get("candidate_timestamp")
        result = pre_gate_mod.run_pre_context_gate(
            raw, identity_adapter.SOURCE_V2_SHADOW, eval_ts,
            dedupe_path=throwaway_dedupe_path,
        )
        pre_status_counts[result.status] += 1
        for code in result.reason_codes:
            pre_reason_counts[code] += 1
        if result.status == pre_gate_mod.STATUS_PASS:
            passed_pre_context.append((cid, eval_ts, raw, result.identity, result.source_mode))

    print("\n=== PRE_CONTEXT_GATE deterministic replay (uses only persisted fields, true replay) ===")
    print("status_counts:", dict(pre_status_counts))
    total_with_reasons = sum(pre_reason_counts.values())
    print("\nreason_code breakdown (count, % of all reason-code occurrences):")
    for code, n in pre_reason_counts.most_common():
        pct = (n / total_with_reasons * 100) if total_with_reasons else 0
        print(f"  {code}: {n} ({pct:.1f}%)")

    print(f"\ncandidates that PASSED pre-context (eligible for POST_CONTEXT_GATE): {len(passed_pre_context)}")

    if Path(throwaway_dedupe_path).exists():
        Path(throwaway_dedupe_path).unlink()

    # Dominant-reason manual-sample check
    if total_with_reasons and pre_reason_counts:
        top_code, top_n = pre_reason_counts.most_common(1)[0]
        top_pct = top_n / total_with_reasons * 100
        print(f"\ndominant_reason_code: {top_code} ({top_pct:.1f}% of reason occurrences)")

    # ------------------------------------------------------------------
    # POST_CONTEXT_GATE diagnostic re-evaluation for the most RECENT 20
    # pre-context-passing candidates. IMPORTANT CAVEAT: no historical
    # context snapshot was ever persisted for these candidates, so this
    # necessarily builds a FRESH context using CURRENT live market data -
    # it does not reproduce the exact original decision (market
    # conditions have moved on), it diagnoses whether POST_CONTEXT_GATE's
    # own logic is structurally rejecting most candidates for reasons
    # unrelated to any specific moment's market data (a real engineering
    # question) vs. behaving as a normal, selective, working gate.
    # ------------------------------------------------------------------
    passed_pre_context.sort(key=lambda t: t[1] or "")
    recent_sample = passed_pre_context[-20:]
    print(f"\n=== POST_CONTEXT_GATE diagnostic re-evaluation (live data, NOT a true historical replay) ===")
    print(f"sample size: {len(recent_sample)} (most recent pre-context-passing real candidates)")

    client = BinanceClient()
    post_status_counts = Counter()
    post_reason_counts = Counter()
    sample_detail = []

    for cid, eval_ts, raw, cand_identity, source_mode in recent_sample:
        try:
            origin_trace = amc_identity.extract_v2_trace(raw)
            snapshot = amc_builder.build_ai_market_context(cand_identity, origin_trace, client, snapshot_timestamp=eval_ts)
            post_result = post_gate_mod.run_post_context_gate(cand_identity, snapshot, None)
            post_status_counts[post_result.status] += 1
            for code in post_result.reason_codes:
                post_reason_counts[code] += 1
            sample_detail.append({
                "candidate_event_id": cid, "symbol": raw.get("symbol"),
                "original_evaluated_at": eval_ts, "post_context_status_NOW": post_result.status,
                "reason_codes_NOW": post_result.reason_codes,
                "spread_bps_NOW": (snapshot.get("liquidity") or {}).get("spread_bps"),
                "ai_eligible_NOW": (snapshot.get("data_quality") or {}).get("ai_eligible"),
            })
        except Exception as e:
            post_status_counts["DIAGNOSTIC_ERROR"] += 1
            sample_detail.append({"candidate_event_id": cid, "symbol": raw.get("symbol"), "error": repr(e)})

    print("post_context_status_counts (current live data):", dict(post_status_counts))
    total_post_reasons = sum(post_reason_counts.values())
    print("\npost_context reason_code breakdown:")
    for code, n in post_reason_counts.most_common():
        pct = (n / total_post_reasons * 100) if total_post_reasons else 0
        print(f"  {code}: {n} ({pct:.1f}%)")

    print("\n=== manual-inspection detail (all", len(sample_detail), "sampled candidates) ===")
    for row in sample_detail:
        print(json.dumps(row, default=str))


if __name__ == "__main__":
    main()
