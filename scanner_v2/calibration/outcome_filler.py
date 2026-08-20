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
# (the filler is idempotent).
REQUEST_THROTTLE_SECONDS = float(os.getenv("V2_OUTCOME_FETCH_THROTTLE_SECONDS", "0.25"))
MAX_FETCHES_PER_RUN = int(os.getenv("V2_OUTCOME_MAX_FETCHES_PER_RUN", "300"))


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

    # Horizon-outer, event-inner: fills the shortest horizon across every
    # eligible candidate (oldest to newest) before starting the next
    # horizon, rather than exhausting all 5 horizons for the oldest
    # candidates first. With a bounded MAX_FETCHES_PER_RUN and a backlog
    # far bigger than that per-run budget, the previous event-outer
    # nesting meant the oldest candidates' 1h/4h/12h/24h horizons
    # permanently outcompeted every newer candidate's 15m horizon for the
    # same budget - the forward-outcome log never advanced past whichever
    # single batch was current when this was first run manually. This
    # only changes iteration order; every (event, horizon) pair still
    # computes exactly the same result whenever it is eventually reached.
    for horizon in outcome_engine.HORIZONS_SECONDS:
        for event in candidate_events:
            key = (event["event_id"], horizon)
            if key in already_filled:
                continue
            checked += 1

            status = outcome_engine.horizon_status(event["candidate_timestamp"], horizon, now=now)
            if status == outcome_engine.STATUS_PENDING:
                pending_count += 1
                continue

            if fetches_used >= MAX_FETCHES_PER_RUN:
                # Leave it unfilled for next run rather than keep firing
                # requests without bound - counted as still_pending (it's
                # eligible, just not reached yet), not missing.
                pending_count += 1
                continue

            if fetches_used > 0:
                time.sleep(REQUEST_THROTTLE_SECONDS)
            fetches_used += 1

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
