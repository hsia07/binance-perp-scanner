#!/usr/bin/env python3
"""MULTI_HORIZON_OUTCOME_SCHEDULER_RECOVERY_M1 Phase 7 - shadow/dry-run.

Simulates N scheduler runs against the real production candidate/outcome
snapshot WITHOUT ever calling Binance and WITHOUT ever writing to
artifacts/stage1_v2_forward_outcomes.jsonl. Reproduces exactly the same
selection logic as outcome_filler.fill_outcomes_for_events (horizon-outer,
per-horizon quota, global ceiling, maturity check) so the reported
per-horizon selection counts are what production would actually do -
just never fetches or appends. Between simulated runs, "already_filled"
is advanced in-memory only (never touches disk) so run N+1 sees run N's
simulated selections as already handled, exactly like real elapsed time
between hourly runs would.
"""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from scanner import config
from scanner_v2.calibration import event_log, outcome_engine, outcome_filler


def simulate_one_run(candidate_events, already_filled_sim, now):
    """Same selection logic as fill_outcomes_for_events, but returns the
    set of newly-selected (event_id, horizon) keys instead of fetching or
    writing anything."""
    fetches_used = 0
    fetches_used_by_horizon = {h: 0 for h in outcome_engine.HORIZONS_SECONDS}
    selected = []

    for horizon in outcome_engine.HORIZONS_SECONDS:
        for event in candidate_events:
            key = (event["event_id"], horizon)
            if key in already_filled_sim:
                continue
            status = outcome_engine.horizon_status(event["candidate_timestamp"], horizon, now=now)
            if status == outcome_engine.STATUS_PENDING:
                continue
            if (fetches_used >= outcome_filler.MAX_FETCHES_PER_RUN
                    or fetches_used_by_horizon[horizon] >= outcome_filler.MAX_FETCHES_PER_HORIZON_PER_RUN):
                continue
            fetches_used += 1
            fetches_used_by_horizon[horizon] += 1
            selected.append(key)

    return selected, fetches_used, fetches_used_by_horizon


def main():
    events_path = str(Path(config.ARTIFACTS_DIR) / "stage1_v2_candidate_events.jsonl")
    outcomes_path = str(Path(config.ARTIFACTS_DIR) / "stage1_v2_forward_outcomes.jsonl")

    events = event_log.read_events(events_path)
    candidate_events = [
        e for e in events
        if e.get("candidate_status") == "CANDIDATE" and e.get("v2_direction") and e.get("entry_price")
    ]
    print(f"total_eligible_candidate_rows: {len(candidate_events)}")

    already_filled_sim = set(outcome_filler.load_filled_keys(outcomes_path))
    now = datetime.now(timezone.utc)  # fixed "now" for the whole simulation - maturity doesn't change mid-dry-run

    results = []
    every_horizon_got_progress_every_run = True
    for run_i in range(1, 11):
        selected, fetches_used, by_horizon = simulate_one_run(candidate_events, already_filled_sim, now)
        for key in selected:
            already_filled_sim.add(key)
        row = {
            "run": run_i,
            "fetches_used_total": fetches_used,
            **{f"{h}_selected": by_horizon[h] for h in outcome_engine.HORIZONS_SECONDS},
        }
        results.append(row)
        print(json.dumps(row))

        for h in outcome_engine.HORIZONS_SECONDS:
            mature_backlog_exists_for_h = any(
                (e["event_id"], h) not in already_filled_sim
                and outcome_engine.horizon_status(e["candidate_timestamp"], h, now=now) != outcome_engine.STATUS_PENDING
                for e in candidate_events
            )
            if mature_backlog_exists_for_h and by_horizon[h] == 0:
                every_horizon_got_progress_every_run = False
                print(f"  WARNING: run {run_i} horizon {h} had mature backlog but got ZERO selections")

    print()
    print(f"PASS (every horizon received bounded progress whenever it had mature backlog, every run): {every_horizon_got_progress_every_run}")
    return 0 if every_horizon_got_progress_every_run else 1


if __name__ == "__main__":
    sys.exit(main())
