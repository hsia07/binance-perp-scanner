"""Part C orchestration - scans the candidate event log for horizons that
have now matured (wall-clock elapsed >= horizon) and are not yet filled,
fetches real 1-minute klines for exactly that historical window, and
appends the result to stage1_v2_forward_outcomes.jsonl (append-only, same
as the event log - a filled outcome is never rewritten).

Scope: only events with candidate_status=="CANDIDATE" (has both an
entry_price and a v2_direction) are eligible for forward-outcome tracking
- WATCH/VETO/NO_CANDIDATE events have no direction, so a directional
return is not a meaningful thing to compute for them. This scope decision
is made here, once, not per-horizon or after looking at results.
"""

import json
import logging
import os
import time
from datetime import datetime, timezone
from typing import Dict, List, Optional, Set, Tuple

from . import event_log, outcome_engine

logger = logging.getLogger(__name__)

# Throttle between individual klines requests, and a hard cap on how many
# a single fill pass will issue. Added after this milestone's own testing
# hit a real Binance rate-limit ban (HTTP 418) from an unthrottled burst
# of per-symbol requests - see _fetch_window_klines. MAX_FETCHES_PER_RUN
# bounds worst-case weight usage even as the event log grows across many
# hourly runs; anything not reached this run is simply picked up next run
# (the filler is idempotent). This total is NOT being raised here - it is
# split fairly across horizons instead (see MAX_FETCHES_PER_HORIZON_PER_RUN).
REQUEST_THROTTLE_SECONDS = float(os.getenv("V2_OUTCOME_FETCH_THROTTLE_SECONDS", "0.25"))
MAX_FETCHES_PER_RUN = int(os.getenv("V2_OUTCOME_MAX_FETCHES_PER_RUN", "300"))

# Fair-scheduling fix (MULTI_HORIZON_OUTCOME_SCHEDULER_RECOVERY_M1): a
# single run-scoped fetch counter shared across all horizons meant that
# whenever the 15m mature-and-unfilled backlog alone exceeded
# MAX_FETCHES_PER_RUN (it structurally does - 15m arrival rate exceeds
# service rate), the outer horizon loop would still nominally reach 1h/
# 4h/12h/24h, but every single (event, horizon) check for them hit the
# already-exhausted budget check and was skipped - permanent, deterministic
# starvation of every horizon longer than 15m, proven mathematically, not
# just observed as zero counts. Each horizon now gets its own independent
# sub-budget; an idle horizon's unused quota is never reallocated to
# another horizon in the same run (kept simple, and avoids reintroducing
# a starvation path). The five quotas are sized so they can never exceed
# the pre-existing global MAX_FETCHES_PER_RUN ceiling, which is kept as a
# hard backstop - this does not raise the total worst-case request volume
# per run, only redistributes it fairly.
MAX_FETCHES_PER_HORIZON_PER_RUN = int(os.getenv(
    "V2_OUTCOME_MAX_FETCHES_PER_HORIZON_PER_RUN",
    str(MAX_FETCHES_PER_RUN // 5),
))


def load_filled_keys(outcomes_path: str) -> Set[Tuple[str, str]]:
    filled = set()
    if not os.path.exists(outcomes_path):
        return filled
    with open(outcomes_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            rec = json.loads(line)
            filled.add((rec["event_id"], rec["horizon"]))
    return filled


def compute_backlog_by_horizon(
    candidate_events: List[Dict],
    outcomes_path: str,
    now: Optional[datetime] = None,
) -> Dict[str, Dict[str, int]]:
    """Read-only accounting, no fetches, no writes, no budget applied - the
    real per-horizon backlog (not inferred from output-file row counts).
    For each horizon: MATURE_UNPROCESSED (eligible, not yet fetched -
    what a fetch would be spent on), NOT_YET_MATURE (horizon hasn't
    elapsed yet - can never consume budget), and ALREADY_FILLED (already
    in outcomes_path, whether COMPLETED or MISSING - never touched
    again)."""
    now = now or datetime.now(timezone.utc)
    already_filled = load_filled_keys(outcomes_path)
    backlog = {h: {"mature_unprocessed": 0, "not_yet_mature": 0, "already_filled": 0} for h in outcome_engine.HORIZONS_SECONDS}
    for horizon in outcome_engine.HORIZONS_SECONDS:
        for event in candidate_events:
            key = (event["event_id"], horizon)
            if key in already_filled:
                backlog[horizon]["already_filled"] += 1
                continue
            status = outcome_engine.horizon_status(event["candidate_timestamp"], horizon, now=now)
            if status == outcome_engine.STATUS_PENDING:
                backlog[horizon]["not_yet_mature"] += 1
            else:
                backlog[horizon]["mature_unprocessed"] += 1
    return backlog


def append_outcomes(outcomes: List[Dict], path: str) -> None:
    if not outcomes:
        return
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        for o in outcomes:
            f.write(json.dumps(o, sort_keys=True) + "\n")


def fill_pending_outcomes(
    events_path: str,
    outcomes_path: str,
    client,
    now: Optional[datetime] = None,
) -> Dict:
    """Returns a summary: {"checked": n, "filled": n, "still_pending": n,
    "missing": n}. Idempotent - safe to call every hourly run; already-
    filled (event_id, horizon) pairs are always skipped."""
    events = event_log.read_events(events_path)
    candidate_events = [
        e for e in events
        if e.get("candidate_status") == "CANDIDATE" and e.get("v2_direction") and e.get("entry_price")
    ]
    return fill_outcomes_for_events(candidate_events, outcomes_path, client, now=now)


def fill_outcomes_for_events(
    candidate_events: List[Dict],
    outcomes_path: str,
    client,
    now: Optional[datetime] = None,
) -> Dict:
    """Same filling logic as fill_pending_outcomes, but over an arbitrary
    caller-supplied event list (e.g. baselines.py's synthetic
    direction-matched events) writing to a caller-chosen output path -
    keeps the real immutable candidate-event outcome log (Part B) separate
    from synthetic baseline outcomes."""
    now = now or datetime.now(timezone.utc)
    already_filled = load_filled_keys(outcomes_path)

    new_outcomes = []
    checked = filled_count = pending_count = missing_count = fetches_used = 0
    fetches_used_by_horizon = {h: 0 for h in outcome_engine.HORIZONS_SECONDS}

    # Horizon-outer, event-inner, each horizon bounded by its OWN
    # independent sub-budget (MAX_FETCHES_PER_HORIZON_PER_RUN), with the
    # pre-existing MAX_FETCHES_PER_RUN kept as a hard global ceiling. This
    # guarantees every horizon gets a bounded, non-zero opportunity to
    # make progress every run regardless of how large another horizon's
    # backlog is - see the module-level comment above
    # MAX_FETCHES_PER_HORIZON_PER_RUN for the starvation this replaces.
    # Ordering (shortest horizon first, oldest candidate first within a
    # horizon) is fixed and deterministic; it never depends on any
    # computed return, outcome value, candidate score, or gate/AI
    # decision - none of those are known before a fetch happens anyway.
    for horizon in outcome_engine.HORIZONS_SECONDS:
        for event in candidate_events:
            key = (event["event_id"], horizon)
            if key in already_filled:
                continue
            checked += 1

            status = outcome_engine.horizon_status(event["candidate_timestamp"], horizon, now=now)
            if status == outcome_engine.STATUS_PENDING:
                # Not yet mature - never consumes fetch budget, at any
                # horizon, regardless of how much budget remains.
                pending_count += 1
                continue

            if fetches_used >= MAX_FETCHES_PER_RUN or fetches_used_by_horizon[horizon] >= MAX_FETCHES_PER_HORIZON_PER_RUN:
                # Mature and eligible, but this run's (global or
                # per-horizon) budget is exhausted - left for next run,
                # counted as still_pending like the pre-fix behavior, not
                # missing. Keeps scanning (not breaking) so `checked`/
                # `still_pending` reflect the true remaining backlog size
                # for this horizon, not just where the budget ran out.
                pending_count += 1
                continue

            if fetches_used > 0:
                time.sleep(REQUEST_THROTTLE_SECONDS)
            fetches_used += 1
            fetches_used_by_horizon[horizon] += 1

            klines = _fetch_window_klines(client, event, horizon)
            result = outcome_engine.compute_forward_outcome(
                candidate_timestamp=event["candidate_timestamp"],
                entry_price=event["entry_price"],
                direction=event["v2_direction"],
                horizon=horizon,
                klines_1m=klines,
                funding_rate_at_entry=event.get("funding_rate"),
            )

            outcome_record = {
                "event_id": event["event_id"],
                "symbol": event["symbol"],
                "candidate_timestamp": event["candidate_timestamp"],
                "direction": event["v2_direction"],
                "setup_family": event.get("setup_family"),
                "entry_price": event["entry_price"],
                "filled_at": now.isoformat(),
                **result,
            }
            new_outcomes.append(outcome_record)

            if result["status"] == outcome_engine.STATUS_COMPLETED:
                filled_count += 1
            else:
                missing_count += 1

    append_outcomes(new_outcomes, outcomes_path)
    return {
        "checked": checked, "filled": filled_count,
        "still_pending": pending_count, "missing": missing_count,
        "fetches_used": fetches_used,
        "fetches_used_by_horizon": dict(fetches_used_by_horizon),
    }


def _klines_limit_for_horizon(horizon: str) -> int:
    """Only fetch as many 1m candles as the horizon can possibly need
    (+ a small buffer), not a flat 1500 every time. A 15m window needs
    ~15 candles, not 1500 - fetching 1500 for every short-horizon check
    is what triggered a real Binance rate-limit ban (HTTP 418) during
    this milestone's own testing (2026-08-18, IP banned ~8 minutes).
    Binance's klines weight steps up at limit>100 and again at >500, so
    staying just above what's needed also keeps weight low."""
    minutes = outcome_engine.HORIZONS_SECONDS[horizon] // 60
    return min(1500, minutes + 5)


def _fetch_window_klines(client, event: Dict, horizon: str) -> Optional[List]:
    from datetime import timedelta

    entry_dt = outcome_engine._parse_ts(event["candidate_timestamp"])
    target_dt = entry_dt + timedelta(seconds=outcome_engine.HORIZONS_SECONDS[horizon])
    start_ms = outcome_engine._to_ms(entry_dt)
    end_ms = outcome_engine._to_ms(target_dt)

    try:
        return client.get_klines(
            event["symbol"], "1m", limit=_klines_limit_for_horizon(horizon),
            start_time=start_ms, end_time=end_ms,
        )
    except Exception as e:
        logger.error(f"Failed to fetch outcome window klines for {event['symbol']} ({horizon}): {e}")
        return None
