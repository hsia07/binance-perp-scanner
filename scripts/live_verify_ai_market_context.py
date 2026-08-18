#!/usr/bin/env python3
"""Live verification (Part X) for AI_MARKET_CONTEXT_CONTRACT_M1.

Candidate-level only - never a full-universe scan. Builds real
ai_market_context snapshots for BTCUSDT plus one real LONG and one real
SHORT candidate pulled from the already-accumulated
stage1_v2_candidate_events.jsonl (no threshold changes to manufacture a
direction). Writes:
  - artifacts/ai_market_context_live_samples.jsonl  (the 3 snapshots)
  - artifacts/ai_market_context_rate_limit_report.json
Prints a per-candidate summary (fetch count, elapsed time, payload bytes,
snapshot hash, data-quality status, AI eligibility) for the completion
report.
"""

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from scanner import config as scanner_config
from scanner.binance_client import BinanceClient
from ai_market_context import builder, identity, payload, rate_limit

EVENTS_PATH = Path(scanner_config.ARTIFACTS_DIR) / "stage1_v2_candidate_events.jsonl"


def _load_candidates():
    btc = None
    long_nonbtc = None
    short_nonbtc = None
    with open(EVENTS_PATH, encoding="utf-8") as f:
        for line in f:
            e = json.loads(line)
            if e.get("candidate_status") != "CANDIDATE" or not e.get("v2_direction"):
                continue
            if btc is None and e["symbol"] == "BTCUSDT" and e["v2_direction"] == "LONG":
                btc = e
            elif long_nonbtc is None and e["v2_direction"] == "LONG" and e["symbol"] != "BTCUSDT":
                long_nonbtc = e
            elif short_nonbtc is None and e["v2_direction"] == "SHORT" and e["symbol"] != "BTCUSDT":
                short_nonbtc = e
            if btc and long_nonbtc and short_nonbtc:
                break
    return {"btcusdt_long": btc, "long": long_nonbtc, "short": short_nonbtc}


def main():
    candidates = _load_candidates()
    missing = [k for k, v in candidates.items() if v is None]
    if missing:
        print(f"WARNING: could not find live candidates for: {missing} - would need fixture fallback")

    client = BinanceClient()
    out_dir = Path(scanner_config.ARTIFACTS_DIR)
    out_path = out_dir / "ai_market_context_live_samples.jsonl"
    rate_report = {}
    summaries = []

    with open(out_path, "w", encoding="utf-8") as out_f:
        for label, event in candidates.items():
            if event is None:
                continue
            cand = identity.from_v2_event(event)
            trace = identity.extract_v2_trace(event)
            budget = rate_limit.RequestBudget()
            t0 = time.time()
            snap = builder.build_ai_market_context(cand, trace, client, budget=budget)
            elapsed = time.time() - t0

            report = payload.build_payload_report(snap)
            out_f.write(json.dumps(snap, sort_keys=True, default=str) + "\n")

            summary = {
                "label": label,
                "symbol": snap["instrument"]["symbol"],
                "direction": snap["candidate"]["direction"],
                "snapshot_id": snap["snapshot_id"],
                "snapshot_hash": snap["snapshot_hash"],
                "fetch_count": budget.fetches_used,
                "elapsed_seconds": round(elapsed, 3),
                "payload_bytes": report["total_bytes"],
                "within_bound": report["within_bound"],
                "ai_eligible": snap["data_quality"]["ai_eligible"],
                "family_status": snap["data_quality"]["family_status"],
            }
            summaries.append(summary)
            rate_report[label] = {
                "fetch_count": budget.fetches_used,
                "elapsed_seconds": round(elapsed, 3),
                "throttle_seconds": budget.throttle_seconds,
                "max_fetches": budget.max_fetches,
            }
            print(json.dumps(summary, indent=2))

    with open(out_dir / "ai_market_context_rate_limit_report.json", "w", encoding="utf-8") as f:
        json.dump(rate_report, f, indent=2)

    print(f"\nWrote {len(summaries)} live samples to {out_path}")
    print(f"Wrote rate-limit report to {out_dir / 'ai_market_context_rate_limit_report.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
