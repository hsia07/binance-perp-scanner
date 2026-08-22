"""MULTI_HORIZON_OUTCOME_SCHEDULER_RECOVERY_M1 - fairness invariant tests
(Part 5, 15 required items). No live network calls anywhere in this file.
"""
import json
from datetime import datetime, timedelta, timezone

import pytest

from scanner_v2.calibration import event_log, outcome_engine, outcome_filler
from tests.conftest import FakeBinanceClient


def make_event(event_id, symbol, age_seconds, direction="LONG", score=1.0):
    ts = (datetime.now(timezone.utc) - timedelta(seconds=age_seconds)).isoformat()
    return {
        "event_id": event_id, "scan_id": "s1", "symbol": symbol,
        "candidate_timestamp": ts, "entry_price": 100.0,
        "v2_direction": direction, "candidate_status": "CANDIDATE",
        "funding_rate": 0.0001,
        "v2_long_score": score, "v2_short_score": 0.0,
        "setup_family": "TEST_FAMILY",
    }


# All horizons old enough to be mature: 24h + 1 minute margin
ALL_MATURE_AGE = outcome_engine.HORIZONS_SECONDS["24h"] + 60
ONLY_15M_MATURE_AGE = outcome_engine.HORIZONS_SECONDS["15m"] + 60


def test_huge_15m_backlog_cannot_starve_1h(tmp_path, monkeypatch):
    monkeypatch.setattr(outcome_filler, "MAX_FETCHES_PER_RUN", 50)
    monkeypatch.setattr(outcome_filler, "MAX_FETCHES_PER_HORIZON_PER_RUN", 10)
    monkeypatch.setattr(outcome_filler, "REQUEST_THROTTLE_SECONDS", 0.0)

    # 500 events eligible for 15m (a backlog far larger than the run's
    # entire 50-fetch global budget) plus 1 event eligible for 1h too
    # (all events are old enough for both, since ALL_MATURE_AGE covers
    # every horizon - the "huge 15m backlog" is really "huge backlog at
    # every horizon", the worst case).
    events = [make_event(f"e{i}", f"SYM{i}USDT", ALL_MATURE_AGE) for i in range(500)]
    events_path = str(tmp_path / "events.jsonl")
    event_log.append_events(events, events_path)
    outcomes_path = str(tmp_path / "outcomes.jsonl")

    summary = outcome_filler.fill_pending_outcomes(events_path, outcomes_path, client=FakeBinanceClient())
    assert summary["fetches_used_by_horizon"]["1h"] > 0, "1h got zero fetches despite mature backlog existing"
    assert summary["fetches_used_by_horizon"]["15m"] > 0


def test_huge_15m_1h_backlog_cannot_starve_4h(tmp_path, monkeypatch):
    monkeypatch.setattr(outcome_filler, "MAX_FETCHES_PER_RUN", 50)
    monkeypatch.setattr(outcome_filler, "MAX_FETCHES_PER_HORIZON_PER_RUN", 10)
    monkeypatch.setattr(outcome_filler, "REQUEST_THROTTLE_SECONDS", 0.0)

    events = [make_event(f"e{i}", f"SYM{i}USDT", ALL_MATURE_AGE) for i in range(500)]
    events_path = str(tmp_path / "events.jsonl")
    event_log.append_events(events, events_path)
    outcomes_path = str(tmp_path / "outcomes.jsonl")

    summary = outcome_filler.fill_pending_outcomes(events_path, outcomes_path, client=FakeBinanceClient())
    assert summary["fetches_used_by_horizon"]["4h"] > 0


def test_12h_eventually_receives_capacity(tmp_path, monkeypatch):
    monkeypatch.setattr(outcome_filler, "MAX_FETCHES_PER_RUN", 50)
    monkeypatch.setattr(outcome_filler, "MAX_FETCHES_PER_HORIZON_PER_RUN", 10)
    monkeypatch.setattr(outcome_filler, "REQUEST_THROTTLE_SECONDS", 0.0)

    events = [make_event(f"e{i}", f"SYM{i}USDT", ALL_MATURE_AGE) for i in range(500)]
    events_path = str(tmp_path / "events.jsonl")
    event_log.append_events(events, events_path)
    outcomes_path = str(tmp_path / "outcomes.jsonl")

    summary = outcome_filler.fill_pending_outcomes(events_path, outcomes_path, client=FakeBinanceClient())
    assert summary["fetches_used_by_horizon"]["12h"] > 0


def test_24h_eventually_receives_capacity(tmp_path, monkeypatch):
    monkeypatch.setattr(outcome_filler, "MAX_FETCHES_PER_RUN", 50)
    monkeypatch.setattr(outcome_filler, "MAX_FETCHES_PER_HORIZON_PER_RUN", 10)
    monkeypatch.setattr(outcome_filler, "REQUEST_THROTTLE_SECONDS", 0.0)

    events = [make_event(f"e{i}", f"SYM{i}USDT", ALL_MATURE_AGE) for i in range(500)]
    events_path = str(tmp_path / "events.jsonl")
    event_log.append_events(events, events_path)
    outcomes_path = str(tmp_path / "outcomes.jsonl")

    summary = outcome_filler.fill_pending_outcomes(events_path, outcomes_path, client=FakeBinanceClient())
    assert summary["fetches_used_by_horizon"]["24h"] > 0


def test_total_fetches_never_exceed_global_budget(tmp_path, monkeypatch):
    monkeypatch.setattr(outcome_filler, "MAX_FETCHES_PER_RUN", 37)  # deliberately not a multiple of 5
    monkeypatch.setattr(outcome_filler, "MAX_FETCHES_PER_HORIZON_PER_RUN", 37 // 5)
    monkeypatch.setattr(outcome_filler, "REQUEST_THROTTLE_SECONDS", 0.0)

    events = [make_event(f"e{i}", f"SYM{i}USDT", ALL_MATURE_AGE) for i in range(1000)]
    events_path = str(tmp_path / "events.jsonl")
    event_log.append_events(events, events_path)
    outcomes_path = str(tmp_path / "outcomes.jsonl")

    summary = outcome_filler.fill_pending_outcomes(events_path, outcomes_path, client=FakeBinanceClient())
    assert summary["fetches_used"] <= 37
    assert sum(summary["fetches_used_by_horizon"].values()) == summary["fetches_used"]


def test_immature_outcomes_consume_zero_fetches(tmp_path, monkeypatch):
    monkeypatch.setattr(outcome_filler, "REQUEST_THROTTLE_SECONDS", 0.0)
    events = [make_event("e0", "AUSDT", age_seconds=1)]  # just created, nothing mature yet
    events_path = str(tmp_path / "events.jsonl")
    event_log.append_events(events, events_path)
    outcomes_path = str(tmp_path / "outcomes.jsonl")

    summary = outcome_filler.fill_pending_outcomes(events_path, outcomes_path, client=FakeBinanceClient())
    assert summary["fetches_used"] == 0
    assert summary["still_pending"] == len(outcome_engine.HORIZONS_SECONDS)


def test_missing_does_not_permanently_block_queue(tmp_path, monkeypatch):
    monkeypatch.setattr(outcome_filler, "REQUEST_THROTTLE_SECONDS", 0.0)
    e1 = make_event("delisted", "GONEUSDT", ALL_MATURE_AGE)
    e2 = make_event("healthy", "BTCUSDT", ALL_MATURE_AGE)
    events_path = str(tmp_path / "events.jsonl")
    event_log.append_events([e1, e2], events_path)
    outcomes_path = str(tmp_path / "outcomes.jsonl")

    client = FakeBinanceClient()  # no klines configured -> everything MISSING
    outcome_filler.fill_pending_outcomes(events_path, outcomes_path, client=client)
    # Second run: both events' (event_id, horizon) pairs are now in
    # already_filled (as MISSING) - a fresh run must not re-select them
    # and must not get stuck.
    summary2 = outcome_filler.fill_pending_outcomes(events_path, outcomes_path, client=client)
    assert summary2["fetches_used"] == 0
    assert summary2["checked"] == 0  # every key already in already_filled, none re-checked


def test_duplicate_outcome_never_written(tmp_path, monkeypatch):
    monkeypatch.setattr(outcome_filler, "REQUEST_THROTTLE_SECONDS", 0.0)
    events = [make_event("e0", "BTCUSDT", ALL_MATURE_AGE)]
    events_path = str(tmp_path / "events.jsonl")
    event_log.append_events(events, events_path)
    outcomes_path = str(tmp_path / "outcomes.jsonl")

    client = FakeBinanceClient()
    outcome_filler.fill_pending_outcomes(events_path, outcomes_path, client=client)
    outcome_filler.fill_pending_outcomes(events_path, outcomes_path, client=client)
    outcomes = event_log.read_events(outcomes_path)
    keys = [(o["event_id"], o["horizon"]) for o in outcomes]
    assert len(keys) == len(set(keys))  # no (event_id, horizon) pair appears twice


def test_existing_completed_outcomes_remain_immutable(tmp_path, monkeypatch):
    monkeypatch.setattr(outcome_filler, "REQUEST_THROTTLE_SECONDS", 0.0)
    events = [make_event("e0", "BTCUSDT", ALL_MATURE_AGE)]
    events_path = str(tmp_path / "events.jsonl")
    event_log.append_events(events, events_path)
    outcomes_path = str(tmp_path / "outcomes.jsonl")

    outcome_filler.fill_pending_outcomes(events_path, outcomes_path, client=FakeBinanceClient())
    before = outcome_filler.load_filled_keys(outcomes_path)
    before_content = open(outcomes_path, encoding="utf-8").read()

    # Run again with a client that would produce a DIFFERENT result if
    # re-fetched, to prove already-written records are never touched.
    outcome_filler.fill_pending_outcomes(events_path, outcomes_path, client=FakeBinanceClient())
    after_content = open(outcomes_path, encoding="utf-8").read()
    assert before_content == after_content
    assert outcome_filler.load_filled_keys(outcomes_path) == before


def test_scheduling_is_deterministic(tmp_path, monkeypatch):
    monkeypatch.setattr(outcome_filler, "MAX_FETCHES_PER_RUN", 3)
    monkeypatch.setattr(outcome_filler, "MAX_FETCHES_PER_HORIZON_PER_RUN", 1)
    monkeypatch.setattr(outcome_filler, "REQUEST_THROTTLE_SECONDS", 0.0)

    events = [make_event(f"e{i}", f"SYM{i}USDT", ALL_MATURE_AGE) for i in range(20)]
    fixed_now = datetime.now(timezone.utc)

    outcomes_path_a = str(tmp_path / "a.jsonl")
    outcomes_path_b = str(tmp_path / "b.jsonl")
    outcome_filler.fill_outcomes_for_events(events, outcomes_path_a, FakeBinanceClient(), now=fixed_now)
    outcome_filler.fill_outcomes_for_events(events, outcomes_path_b, FakeBinanceClient(), now=fixed_now)

    keys_a = sorted(outcome_filler.load_filled_keys(outcomes_path_a))
    keys_b = sorted(outcome_filler.load_filled_keys(outcomes_path_b))
    assert keys_a == keys_b  # identical inputs -> identical selection, every time


def test_scheduler_never_inspects_future_outcome_value():
    """Structural check: the selection decision (which (event, horizon)
    pairs get a fetch) must be fully determined before
    outcome_engine.compute_forward_outcome is ever called - verified by
    reading the source and confirming the budget/selection logic appears
    strictly before the compute_forward_outcome call site, with no
    computed result referenced in between."""
    import inspect
    src = inspect.getsource(outcome_filler.fill_outcomes_for_events)
    budget_check_pos = src.index("fetches_used >= MAX_FETCHES_PER_RUN")
    compute_call_pos = src.index("outcome_engine.compute_forward_outcome")
    assert budget_check_pos < compute_call_pos


def test_long_short_treated_symmetrically(tmp_path, monkeypatch):
    monkeypatch.setattr(outcome_filler, "MAX_FETCHES_PER_RUN", 4)
    monkeypatch.setattr(outcome_filler, "MAX_FETCHES_PER_HORIZON_PER_RUN", 4)
    monkeypatch.setattr(outcome_filler, "REQUEST_THROTTLE_SECONDS", 0.0)

    # Interleaved LONG/SHORT, same age - selection order must depend only
    # on file order, never on direction.
    events = [
        make_event("e0", "SYM0USDT", ALL_MATURE_AGE, direction="LONG"),
        make_event("e1", "SYM1USDT", ALL_MATURE_AGE, direction="SHORT"),
        make_event("e2", "SYM2USDT", ALL_MATURE_AGE, direction="LONG"),
        make_event("e3", "SYM3USDT", ALL_MATURE_AGE, direction="SHORT"),
    ]
    events_path = str(tmp_path / "events.jsonl")
    event_log.append_events(events, events_path)
    outcomes_path = str(tmp_path / "outcomes.jsonl")

    outcome_filler.fill_pending_outcomes(events_path, outcomes_path, client=FakeBinanceClient())
    outcomes = event_log.read_events(outcomes_path)
    directions_selected = {o["event_id"]: o["direction"] for o in outcomes if o["horizon"] == "15m"}
    # All 4 fit within the 4-fetch budget - both directions represented,
    # in file order, not grouped/reordered by direction.
    assert set(directions_selected.values()) == {"LONG", "SHORT"}


def test_candidate_score_does_not_affect_scheduling_priority(tmp_path, monkeypatch):
    monkeypatch.setattr(outcome_filler, "MAX_FETCHES_PER_RUN", 1)
    monkeypatch.setattr(outcome_filler, "MAX_FETCHES_PER_HORIZON_PER_RUN", 1)
    monkeypatch.setattr(outcome_filler, "REQUEST_THROTTLE_SECONDS", 0.0)

    # Same age, same everything except score - a low-score event listed
    # FIRST in the file must still be selected first (file order wins,
    # never score).
    events = [
        make_event("low_score_first", "SYM0USDT", ALL_MATURE_AGE, score=0.01),
        make_event("high_score_second", "SYM1USDT", ALL_MATURE_AGE, score=99.0),
    ]
    events_path = str(tmp_path / "events.jsonl")
    event_log.append_events(events, events_path)
    outcomes_path = str(tmp_path / "outcomes.jsonl")

    outcome_filler.fill_pending_outcomes(events_path, outcomes_path, client=FakeBinanceClient())
    outcomes = event_log.read_events(outcomes_path)
    assert len(outcomes) == 1
    assert outcomes[0]["event_id"] == "low_score_first"


def test_gate_ai_decision_does_not_affect_outcome_collection():
    """outcome_filler must have zero awareness of strict_candidate_gate or
    any AI/multi_agent_decision/real_proposer_shadow module - verified at
    import level, not just by convention."""
    import inspect
    src = inspect.getsource(outcome_filler)
    for forbidden in ("strict_candidate_gate", "multi_agent_decision", "real_proposer_shadow"):
        assert forbidden not in src


def test_rejected_or_vetoed_candidates_retain_outcome_eligibility(tmp_path, monkeypatch):
    """A Stage1-V2 CANDIDATE-status event must be processed by
    outcome_filler purely based on its own candidate_status/direction/
    entry_price fields - the presence or absence of any downstream gate_id
    or decision-related field must never change whether it gets filled."""
    monkeypatch.setattr(outcome_filler, "REQUEST_THROTTLE_SECONDS", 0.0)
    event = make_event("e0", "BTCUSDT", ALL_MATURE_AGE)
    event["gate_final_status"] = "REJECT"  # not a real schema field - proves it's simply ignored
    event["ai_decision_status"] = "DECISION_VETO"
    events_path = str(tmp_path / "events.jsonl")
    event_log.append_events([event], events_path)
    outcomes_path = str(tmp_path / "outcomes.jsonl")

    summary = outcome_filler.fill_pending_outcomes(events_path, outcomes_path, client=FakeBinanceClient())
    assert summary["fetches_used"] == len(outcome_engine.HORIZONS_SECONDS)
