"""Tests for STAGE1_V2_OUTCOME_CALIBRATION_M1 (Part M, 20 required items).
No live network calls anywhere in this file.
"""

import json
from datetime import datetime, timedelta, timezone

import pytest

from scanner.runner import ScannerRunner
from scanner_v2 import shadow
from scanner_v2.calibration import (
    baselines, cost_model, data_quality, dedupe, event_log, freeze,
    outcome_engine, outcome_filler,
)
from tests.conftest import FakeBinanceClient, make_symbol, make_klines
from tests.test_stage1_v2 import full_bulk_client, make_ticker, make_mark, make_book


ENTRY_TS = "2026-08-18T00:00:00Z"


def make_1m_klines(start_ms, count, open_price, drift_per_min=0.0, high_extra=0.5, low_extra=0.5):
    """Deterministic 1-minute klines starting at start_ms, count candles,
    linear price drift per minute, fixed high/low padding around each
    candle's body so MFE/MAE are exactly computable by hand in tests."""
    klines = []
    price = open_price
    for i in range(count):
        open_p = price
        close_p = price + drift_per_min
        high_p = max(open_p, close_p) + high_extra
        low_p = min(open_p, close_p) - low_extra
        open_ms = start_ms + i * 60_000
        close_ms = open_ms + 59_999
        klines.append([open_ms, str(open_p), str(high_p), str(low_p), str(close_p), "10", close_ms, "1000", 5, "0", "0", "0"])
        price = close_p
    return klines


# ---------------------------------------------------------------------
# 1. candidate timestamp immutable
# ---------------------------------------------------------------------
def test_event_candidate_timestamp_immutable():
    client = full_bulk_client(["AUSDT"])
    result = shadow.run_shadow(["AUSDT"], {}, client)
    record = next(r for r in result["shadow_records"] if r["symbol"] == "AUSDT")
    event = event_log.build_event("scan1", record, result["btc_regime"])

    with pytest.raises(TypeError):
        event["candidate_timestamp"] = "2099-01-01T00:00:00Z"
    assert event["candidate_timestamp"] == record["candidate_timestamp"]


# ---------------------------------------------------------------------
# 2. no future leakage
# ---------------------------------------------------------------------
def test_outcome_engine_never_uses_candle_closing_after_horizon():
    """A candle whose close_time is AFTER target_time must never become
    future_price, even if it's the only candle available."""
    entry_ms = int(datetime.fromisoformat(ENTRY_TS[:-1] + "+00:00").timestamp() * 1000)
    # one candle that starts within the window but closes 1ms after the 15m horizon
    horizon_ms = outcome_engine.HORIZONS_SECONDS["15m"] * 1000
    late_candle = [entry_ms + 1000, "100", "101", "99", "999999", "10", entry_ms + horizon_ms + 1, "1000", 5, "0", "0", "0"]
    result = outcome_engine.compute_forward_outcome(ENTRY_TS, 100.0, "LONG", "15m", [late_candle])
    assert result["status"] == outcome_engine.STATUS_MISSING  # no valid in-window candle -> MISSING, never uses the late one


def test_outcome_engine_ignores_candles_before_entry():
    entry_ms = int(datetime.fromisoformat(ENTRY_TS[:-1] + "+00:00").timestamp() * 1000)
    early_candle = [entry_ms - 120_000, "1", "1", "1", "1", "10", entry_ms - 60_001, "1000", 5, "0", "0", "0"]
    valid_klines = make_1m_klines(entry_ms + 1, 15, 100.0, drift_per_min=0.1)
    result = outcome_engine.compute_forward_outcome(ENTRY_TS, 100.0, "LONG", "15m", [early_candle] + valid_klines)
    assert result["status"] == outcome_engine.STATUS_COMPLETED
    assert result["future_price"] != 1.0  # never picked up the pre-entry candle


# ---------------------------------------------------------------------
# 3. forward horizon exactness
# ---------------------------------------------------------------------
def test_horizon_status_pending_before_elapsed_eligible_after():
    entry = "2026-08-18T00:00:00Z"
    now_before = datetime(2026, 8, 18, 0, 10, tzinfo=timezone.utc)  # 10 min < 15m
    now_after = datetime(2026, 8, 18, 0, 15, 1, tzinfo=timezone.utc)  # 15m + 1s
    assert outcome_engine.horizon_status(entry, "15m", now=now_before) == outcome_engine.STATUS_PENDING
    assert outcome_engine.horizon_status(entry, "15m", now=now_after) == "ELIGIBLE"


def test_future_price_uses_target_time_boundary():
    entry_ms = int(datetime.fromisoformat(ENTRY_TS[:-1] + "+00:00").timestamp() * 1000)
    klines = make_1m_klines(entry_ms + 1, 20, 100.0, drift_per_min=1.0)  # 20 candles > 15m horizon
    result = outcome_engine.compute_forward_outcome(ENTRY_TS, 100.0, "LONG", "15m", klines)
    assert result["status"] == outcome_engine.STATUS_COMPLETED
    # the 15th candle (index 14, minute 15) is the last one closing at/before target
    expected_close = 100.0 + 15 * 1.0
    assert result["future_price"] == pytest.approx(expected_close)


# ---------------------------------------------------------------------
# 4. LONG return sign / 5. SHORT return sign
# ---------------------------------------------------------------------
def test_long_return_sign():
    entry_ms = int(datetime.fromisoformat(ENTRY_TS[:-1] + "+00:00").timestamp() * 1000)
    klines = make_1m_klines(entry_ms + 1, 15, 100.0, drift_per_min=1.0)  # price rises
    result = outcome_engine.compute_forward_outcome(ENTRY_TS, 100.0, "LONG", "15m", klines)
    assert result["gross_return"] > 0  # LONG + price up = positive return


def test_short_return_sign():
    entry_ms = int(datetime.fromisoformat(ENTRY_TS[:-1] + "+00:00").timestamp() * 1000)
    klines = make_1m_klines(entry_ms + 1, 15, 100.0, drift_per_min=1.0)  # price rises
    result = outcome_engine.compute_forward_outcome(ENTRY_TS, 100.0, "SHORT", "15m", klines)
    assert result["gross_return"] < 0  # SHORT + price up = negative return


def test_short_return_formula_exact():
    entry_ms = int(datetime.fromisoformat(ENTRY_TS[:-1] + "+00:00").timestamp() * 1000)
    klines = make_1m_klines(entry_ms + 1, 15, 100.0, drift_per_min=1.0)
    result = outcome_engine.compute_forward_outcome(ENTRY_TS, 100.0, "SHORT", "15m", klines)
    expected = 100.0 / result["future_price"] - 1
    assert result["gross_return"] == pytest.approx(expected)


# ---------------------------------------------------------------------
# 6. MFE correctness / 7. MAE correctness
# ---------------------------------------------------------------------
def test_mfe_mae_long():
    entry_ms = int(datetime.fromisoformat(ENTRY_TS[:-1] + "+00:00").timestamp() * 1000)
    # flat price with fixed high/low padding of +0.5/-0.5 around 100
    klines = make_1m_klines(entry_ms + 1, 15, 100.0, drift_per_min=0.0, high_extra=0.5, low_extra=0.3)
    result = outcome_engine.compute_forward_outcome(ENTRY_TS, 100.0, "LONG", "15m", klines)
    assert result["mfe"] == pytest.approx(100.5 / 100.0 - 1)
    assert result["mae"] == pytest.approx(99.7 / 100.0 - 1)


def test_mfe_mae_short():
    entry_ms = int(datetime.fromisoformat(ENTRY_TS[:-1] + "+00:00").timestamp() * 1000)
    klines = make_1m_klines(entry_ms + 1, 15, 100.0, drift_per_min=0.0, high_extra=0.5, low_extra=0.3)
    result = outcome_engine.compute_forward_outcome(ENTRY_TS, 100.0, "SHORT", "15m", klines)
    # SHORT favorable = price falling (low=99.7), adverse = price rising (high=100.5)
    assert result["mfe"] == pytest.approx(100.0 / 99.7 - 1)
    assert result["mae"] == pytest.approx(100.0 / 100.5 - 1)


# ---------------------------------------------------------------------
# 8. fee calculation / 9. slippage calculation
# ---------------------------------------------------------------------
def test_cost_model_fee_and_slippage_are_named_and_summed():
    cost = cost_model.compute_cost(100.0, 101.0)
    assert cost["entry_fee_rate"] == cost_model.ENTRY_FEE_RATE
    assert cost["exit_fee_rate"] == cost_model.EXIT_FEE_RATE
    assert cost["entry_slippage_rate"] == cost_model.ENTRY_SLIPPAGE_RATE
    assert cost["exit_slippage_rate"] == cost_model.EXIT_SLIPPAGE_RATE
    expected_total = (
        cost_model.ENTRY_FEE_RATE + cost_model.EXIT_FEE_RATE
        + cost_model.ENTRY_SLIPPAGE_RATE + cost_model.EXIT_SLIPPAGE_RATE
    )
    assert cost["total_cost_fraction"] == pytest.approx(expected_total)


def test_net_return_is_gross_minus_all_in_cost():
    entry_ms = int(datetime.fromisoformat(ENTRY_TS[:-1] + "+00:00").timestamp() * 1000)
    klines = make_1m_klines(entry_ms + 1, 15, 100.0, drift_per_min=1.0)
    result = outcome_engine.compute_forward_outcome(ENTRY_TS, 100.0, "LONG", "15m", klines)
    assert result["net_return"] == pytest.approx(result["gross_return"] - result["cost"]["all_in_cost_fraction"])


# ---------------------------------------------------------------------
# 10. funding sign
# ---------------------------------------------------------------------
def test_funding_cost_sign_long_pays_positive_funding():
    entry_ms = int(datetime.fromisoformat(ENTRY_TS[:-1] + "+00:00").timestamp() * 1000)
    klines = make_1m_klines(entry_ms + 1, 15, 100.0, drift_per_min=0.0)
    result = outcome_engine.compute_forward_outcome(ENTRY_TS, 100.0, "LONG", "15m", klines, funding_rate_at_entry=0.0005)
    assert result["cost"]["funding_cost_fraction"] > 0  # LONG pays when funding positive


def test_funding_cost_sign_short_receives_positive_funding():
    entry_ms = int(datetime.fromisoformat(ENTRY_TS[:-1] + "+00:00").timestamp() * 1000)
    klines = make_1m_klines(entry_ms + 1, 15, 100.0, drift_per_min=0.0)
    result = outcome_engine.compute_forward_outcome(ENTRY_TS, 100.0, "SHORT", "15m", klines, funding_rate_at_entry=0.0005)
    assert result["cost"]["funding_cost_fraction"] < 0  # SHORT receives (negative cost) when funding positive


# ---------------------------------------------------------------------
# 11. incomplete horizon remains pending
# ---------------------------------------------------------------------
def test_incomplete_horizon_stays_pending_not_missing(tmp_path):
    events = [{
        "event_id": "e1", "scan_id": "s1", "symbol": "AUSDT",
        "candidate_timestamp": datetime.now(timezone.utc).isoformat(),  # just created - nothing eligible yet
        "entry_price": 100.0, "v2_direction": "LONG", "candidate_status": "CANDIDATE",
        "funding_rate": 0.0001,
    }]
    events_path = str(tmp_path / "events.jsonl")
    event_log.append_events(events, events_path)
    outcomes_path = str(tmp_path / "outcomes.jsonl")

    summary = outcome_filler.fill_pending_outcomes(events_path, outcomes_path, client=FakeBinanceClient())
    assert summary["still_pending"] == len(outcome_engine.HORIZONS_SECONDS)
    assert summary["filled"] == 0
    assert summary["missing"] == 0


# ---------------------------------------------------------------------
# 12. delisted symbol retained
# ---------------------------------------------------------------------
def test_delisted_symbol_outcome_retained_as_missing_not_dropped(tmp_path):
    old_ts = (datetime.now(timezone.utc) - timedelta(hours=25)).isoformat()  # all horizons eligible
    events = [{
        "event_id": "delisted1", "scan_id": "s1", "symbol": "DELISTEDUSDT",
        "candidate_timestamp": old_ts, "entry_price": 100.0,
        "v2_direction": "LONG", "candidate_status": "CANDIDATE", "funding_rate": 0.0001,
    }]
    events_path = str(tmp_path / "events.jsonl")
    event_log.append_events(events, events_path)
    outcomes_path = str(tmp_path / "outcomes.jsonl")

    client = FakeBinanceClient()  # no klines configured for DELISTEDUSDT -> get_klines returns None
    summary = outcome_filler.fill_pending_outcomes(events_path, outcomes_path, client=client)

    assert summary["missing"] == len(outcome_engine.HORIZONS_SECONDS)
    outcomes = event_log.read_events(outcomes_path)
    assert len(outcomes) == len(outcome_engine.HORIZONS_SECONDS)  # retained, not dropped
    assert all(o["status"] == outcome_engine.STATUS_MISSING for o in outcomes)

    dq = data_quality.build_data_quality_report(events, outcomes)
    for horizon in outcome_engine.HORIZONS_SECONDS:
        assert dq[horizon]["missing_n"] == 1
        assert dq[horizon]["eligible_n"] == 1  # counted, never silently excluded from denominator


# ---------------------------------------------------------------------
# 13. deterministic random baseline
# ---------------------------------------------------------------------
def test_random_baseline_deterministic():
    candidate = {"event_id": "c1", "scan_id": "s1", "symbol": "AUSDT", "v2_direction": "LONG", "candidate_timestamp": ENTRY_TS}
    pool = [candidate] + [
        {"event_id": f"c{i}", "scan_id": "s1", "symbol": f"SYM{i}USDT", "entry_price": 100.0 + i, "v2_direction": "SHORT", "candidate_timestamp": ENTRY_TS}
        for i in range(10)
    ]
    baseline1 = baselines.build_direction_matched_random_baseline([candidate], pool)
    baseline2 = baselines.build_direction_matched_random_baseline([candidate], pool)
    assert baseline1 == baseline2
    assert baseline1[0]["v2_direction"] == "LONG"  # direction-matched to the source candidate
    assert baseline1[0]["symbol"] != "AUSDT"  # a different symbol


# ---------------------------------------------------------------------
# 14. deterministic dedupe
# ---------------------------------------------------------------------
def test_dedupe_deterministic_and_collapses_within_window():
    base = datetime(2026, 8, 18, 0, 0, tzinfo=timezone.utc)
    events = [
        {"symbol": "AUSDT", "v2_direction": "LONG", "candidate_status": "CANDIDATE",
         "candidate_timestamp": (base + timedelta(hours=h)).isoformat(), "scan_id": f"s{h}"}
        for h in (0, 1, 2, 5, 6)  # 0,1,2 within 4h window of each other; 5,6 start a new cohort after the gap
    ]
    result1 = dedupe.dedupe_events(events, window_hours=4)
    result2 = dedupe.dedupe_events(events, window_hours=4)
    assert result1 == result2  # deterministic
    assert len(result1) == 2  # one cohort at h=0 (covers 0,1,2), one new cohort starting at h=5
    assert result1[0]["candidate_timestamp"] == events[0]["candidate_timestamp"]


# ---------------------------------------------------------------------
# 15. RAW and DEDUPED both reconcile
# ---------------------------------------------------------------------
def test_raw_and_deduped_counts_reconcile(tmp_path):
    base = datetime(2026, 8, 18, 0, 0, tzinfo=timezone.utc)
    events = [
        {"symbol": "AUSDT", "v2_direction": "LONG", "candidate_status": "CANDIDATE",
         "candidate_timestamp": (base + timedelta(hours=h)).isoformat(), "scan_id": f"s{h}", "event_id": f"e{h}"}
        for h in range(3)  # all within 4h window -> collapse to 1
    ]
    deduped = dedupe.dedupe_events(events, window_hours=4)
    assert len(events) == 3
    assert len(deduped) == 1
    assert len(deduped) <= len(events)  # deduped count can never exceed raw


# ---------------------------------------------------------------------
# 16. production V1 unchanged / 17. Stage1 V2 scoring unchanged
# ---------------------------------------------------------------------
def test_v1_and_v2_scoring_source_hashes_match_freeze_manifest():
    """The freeze manifest generated at the start of this milestone must
    still match the live source files - if not, the score formula was
    touched, which this milestone forbids."""
    from pathlib import Path
    manifest_path = Path(__file__).parent.parent / "artifacts" / "stage1_v2_freeze_manifest.json"
    if not manifest_path.exists():
        pytest.skip("freeze manifest not generated yet in this environment")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    from scanner_v2.calibration.freeze import SCANNER_V2_DIR, _file_sha256
    for filename, frozen_hash in manifest["source_hashes"].items():
        live_hash = _file_sha256(SCANNER_V2_DIR / filename)
        assert live_hash == frozen_hash, f"{filename} was modified after the freeze manifest was generated"


def test_v1_stage1_and_decision_gate_source_unchanged_this_milestone():
    import inspect
    from scanner import stage1, decision_gate
    # same assertions as M1A_1/V2's own regression tests - re-asserted here
    # since this is a distinct milestone that could, in principle, have
    # touched them (it must not have).
    assert "abs(funding_rate) > 0.05" in inspect.getsource(stage1)
    assert "funding > 0.01" in inspect.getsource(decision_gate)


# ---------------------------------------------------------------------
# 18. shadow failure cannot affect production (calibration wiring too)
# ---------------------------------------------------------------------
def _build_full_pipeline_client():
    symbols = [make_symbol("AUSDT"), make_symbol("BUSDT")]
    exchange_info = {"symbols": symbols}
    tickers, marks, books, klines = {}, {}, {}, {}
    for s in ("AUSDT", "BUSDT"):
        tickers[s] = {"symbol": s, "lastPrice": "100", "quoteVolume": "1000000", "priceChangePercent": "1",
                      "openPrice": "99", "highPrice": "101", "lowPrice": "98"}
        marks[s] = {"symbol": s, "markPrice": "100", "indexPrice": "100", "lastFundingRate": "0.0001"}
        books[s] = {"symbol": s, "bidPrice": "99.9", "askPrice": "100.1"}
        klines[s] = make_klines(100)
    return FakeBinanceClient(
        exchange_info=exchange_info, ticker_by_symbol=tickers, mark_by_symbol=marks,
        book_by_symbol=books, klines_by_symbol=klines,
    )


def test_event_logging_failure_cannot_fail_production_scan(monkeypatch, tmp_path):
    from scanner import config as scanner_config
    monkeypatch.setattr(scanner_config, "SNAPSHOT_PATH", str(tmp_path / "snap.json"))
    monkeypatch.setattr(scanner_config, "ARTIFACTS_DIR", str(tmp_path))

    from scanner import runner as runner_module
    monkeypatch.setattr(
        runner_module.v2_event_log, "build_event",
        lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("event logging boom")),
    )

    r = ScannerRunner()
    r.client = _build_full_pipeline_client()
    assert r.run() is True  # production scan still completes


def test_unpersisted_v2_events_never_reach_shadow_gate(monkeypatch, tmp_path):
    """CANDIDATE_LINEAGE_INTEGRITY_M1: when Step 3b's candidate-event
    persistence fails (build_event/append_events raises), Step 8b must
    not route this run's candidates to the shadow gate at all - even
    when RPS is enabled - because doing so would record a gate
    evaluation whose candidate_event_id was never written to
    stage1_v2_candidate_events.jsonl (the exact lineage gap this
    milestone found and fixed)."""
    from scanner import config as scanner_config
    monkeypatch.setattr(scanner_config, "SNAPSHOT_PATH", str(tmp_path / "snap.json"))
    monkeypatch.setattr(scanner_config, "ARTIFACTS_DIR", str(tmp_path))

    from scanner import runner as runner_module
    monkeypatch.setattr(
        runner_module.v2_event_log, "build_event",
        lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("event logging boom")),
    )

    import real_proposer_shadow.config as rps_cfg
    import real_proposer_shadow.pipeline as rps_pipeline
    monkeypatch.setattr(rps_cfg, "SHADOW_PIPELINE_ENABLED", True)

    calls = []
    monkeypatch.setattr(rps_pipeline, "run_shadow_step", lambda *a, **kw: calls.append((a, kw)))

    r = ScannerRunner()
    r.client = _build_full_pipeline_client()
    assert r.run() is True  # production scan still completes
    assert calls == []  # Step 8b must never have called run_shadow_step this run


def test_persisted_v2_events_still_reach_shadow_gate(monkeypatch, tmp_path):
    """Sibling of the above: when Step 3b's persistence succeeds
    normally, Step 8b's existing wiring is unaffected by this
    milestone's fix - it still calls run_shadow_step exactly as before."""
    from scanner import config as scanner_config
    monkeypatch.setattr(scanner_config, "SNAPSHOT_PATH", str(tmp_path / "snap.json"))
    monkeypatch.setattr(scanner_config, "ARTIFACTS_DIR", str(tmp_path))

    import real_proposer_shadow.config as rps_cfg
    import real_proposer_shadow.pipeline as rps_pipeline
    monkeypatch.setattr(rps_cfg, "SHADOW_PIPELINE_ENABLED", True)

    calls = []
    monkeypatch.setattr(rps_pipeline, "run_shadow_step", lambda *a, **kw: calls.append((a, kw)))

    r = ScannerRunner()
    r.client = _build_full_pipeline_client()
    assert r.run() is True
    assert len(calls) == 1  # persistence succeeded -> Step 8b still runs normally


# ---------------------------------------------------------------------
# 19. artifacts reconcile
# ---------------------------------------------------------------------
def test_data_quality_horizons_sum_to_total_candidates(tmp_path):
    base = datetime.now(timezone.utc) - timedelta(hours=25)
    events = [{
        "event_id": f"e{i}", "scan_id": "s1", "symbol": f"SYM{i}USDT",
        "candidate_timestamp": base.isoformat(), "entry_price": 100.0,
        "v2_direction": "LONG", "candidate_status": "CANDIDATE", "funding_rate": 0.0001,
    } for i in range(3)]
    events_path = str(tmp_path / "events.jsonl")
    event_log.append_events(events, events_path)
    outcomes_path = str(tmp_path / "outcomes.jsonl")
    outcome_filler.fill_pending_outcomes(events_path, outcomes_path, client=FakeBinanceClient())  # all MISSING (no klines configured)

    outcomes = event_log.read_events(outcomes_path)
    dq = data_quality.build_data_quality_report(events, outcomes)
    for horizon in outcome_engine.HORIZONS_SECONDS:
        assert dq[horizon]["eligible_n"] == dq[horizon]["completed_n"] + dq[horizon]["missing_n"]
        assert dq[horizon]["eligible_n"] + dq[horizon]["pending_n"] == len(events)


# ---------------------------------------------------------------------
# 20. source/config freeze hash unchanged (self-consistency of the manifest)
# ---------------------------------------------------------------------
def test_freeze_manifest_hash_is_self_consistent():
    manifest = freeze.build_freeze_manifest()
    h1 = freeze.manifest_hash(manifest)
    h2 = freeze.manifest_hash(manifest)
    assert h1 == h2  # deterministic given the same content

    manifest2 = freeze.build_freeze_manifest()
    assert manifest["source_hashes"] == manifest2["source_hashes"]  # calling it twice in a row -> identical (nothing changed between calls)


# ---------------------------------------------------------------------
# Rate-limit safety regression (found live during this milestone's own
# testing: an unthrottled fill burst triggered a real Binance HTTP 418 IP
# ban). Two independent guards: a small kline `limit` sized to the
# horizon instead of a flat 1500, and a hard per-run fetch cap.
# ---------------------------------------------------------------------
def test_klines_limit_sized_to_horizon_not_flat_1500():
    assert outcome_filler._klines_limit_for_horizon("15m") < 100
    assert outcome_filler._klines_limit_for_horizon("24h") <= 1500
    for horizon, seconds in outcome_engine.HORIZONS_SECONDS.items():
        limit = outcome_filler._klines_limit_for_horizon(horizon)
        assert limit >= seconds // 60  # always enough candles to cover the window


def test_fetch_cap_prevents_unbounded_request_bursts(tmp_path, monkeypatch):
    monkeypatch.setattr(outcome_filler, "MAX_FETCHES_PER_RUN", 3)
    monkeypatch.setattr(outcome_filler, "REQUEST_THROTTLE_SECONDS", 0.0)

    old_ts = (datetime.now(timezone.utc) - timedelta(hours=25)).isoformat()
    events = [{
        "event_id": f"e{i}", "scan_id": "s1", "symbol": f"SYM{i}USDT",
        "candidate_timestamp": old_ts, "entry_price": 100.0,
        "v2_direction": "LONG", "candidate_status": "CANDIDATE", "funding_rate": 0.0001,
    } for i in range(5)]  # 5 events x 5 horizons = 25 possible fetches, capped to 3

    calls = []

    class CountingClient(FakeBinanceClient):
        def get_klines(self, symbol, interval, limit=100, start_time=None, end_time=None):
            calls.append(symbol)
            return None

    events_path = str(tmp_path / "events.jsonl")
    event_log.append_events(events, events_path)
    outcomes_path = str(tmp_path / "outcomes.jsonl")

    summary = outcome_filler.fill_pending_outcomes(events_path, outcomes_path, client=CountingClient())
    assert summary["fetches_used"] == 3
    assert len(calls) == 3  # never exceeded the cap regardless of how many were eligible


def test_short_horizon_fills_fairly_across_events_before_long_horizons(tmp_path, monkeypatch):
    """Horizon-outer, event-inner ordering: with a fetch budget too small
    to finish even one event's full 5-horizon set, every eligible event's
    shortest (15m) horizon must be attempted before any event's longer
    horizons are touched - otherwise the oldest events' long horizons
    would permanently starve every other event's short horizon out of the
    per-run budget (this was a real production bug: the forward-outcome
    log never advanced past its first-ever batch)."""
    monkeypatch.setattr(outcome_filler, "MAX_FETCHES_PER_RUN", 2)
    monkeypatch.setattr(outcome_filler, "REQUEST_THROTTLE_SECONDS", 0.0)

    old_ts = (datetime.now(timezone.utc) - timedelta(hours=25)).isoformat()  # all 5 horizons eligible
    events = [{
        "event_id": f"e{i}", "scan_id": "s1", "symbol": f"SYM{i}USDT",
        "candidate_timestamp": old_ts, "entry_price": 100.0,
        "v2_direction": "LONG", "candidate_status": "CANDIDATE", "funding_rate": 0.0001,
    } for i in range(2)]  # 2 events x 5 horizons = 10 possible fetches, capped to 2

    events_path = str(tmp_path / "events.jsonl")
    event_log.append_events(events, events_path)
    outcomes_path = str(tmp_path / "outcomes.jsonl")

    summary = outcome_filler.fill_pending_outcomes(events_path, outcomes_path, client=FakeBinanceClient())
    assert summary["fetches_used"] == 2

    outcomes = event_log.read_events(outcomes_path)
    horizons_seen = {(o["event_id"], o["horizon"]) for o in outcomes}
    # Both events' shortest horizon (15m, dict-insertion-order first) must
    # have been reached - not just the first event's first two horizons.
    assert ("e0", "15m") in horizons_seen
    assert ("e1", "15m") in horizons_seen
    # No event should have reached its second horizon (1h) yet - the
    # budget was spent breadth-first on 15m, not exhausted depth-first on e0.
    assert ("e0", "1h") not in horizons_seen
    assert ("e1", "1h") not in horizons_seen


def test_runner_step8c_wired_and_isolated():
    """Step 8c (outcome filling) must be present in ScannerRunner.run() -
    previously it was never called by the automatic hourly pipeline at
    all, which is why the forward-outcome log stopped advancing - and its
    call site must be wrapped in its own try/except so a raising filler
    can never crash the production scan, matching Step 3b/8b's pattern."""
    import inspect
    from scanner import runner as runner_module
    src = inspect.getsource(runner_module.ScannerRunner.run)
    assert "Step 8c" in src
    assert "fill_pending_outcomes" in src
    step8c_start = src.index("Step 8c")
    step8c_end = src.index("return True", step8c_start)
    step8c_section = src[step8c_start:step8c_end]
    assert "try:" in step8c_section
    assert "except Exception" in step8c_section
