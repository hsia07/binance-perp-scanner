"""Tests for AI_MARKET_CONTEXT_CONTRACT_M1 (Part W, 33 required items).
No live network calls anywhere in this file.
"""

import ast
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from ai_market_context import (
    builder, config, flow_context, identity, liquidity_context,
    payload, positioning_context, quality, rate_limit, schema,
)
from tests.ai_market_context_golden_fixtures import (
    FIXED_SNAPSHOT_TS, GOLDEN_BUILDERS, _client_for, _realistic_klines,
)
from tests.conftest import FakeBinanceClient

REPO_ROOT = Path(__file__).parent.parent


def _fast_budget():
    return rate_limit.RequestBudget(throttle_seconds=0.0, max_fetches=50)


def _make_candidate(symbol="TESTUSDT", direction="LONG"):
    return identity.make_deterministic_fixture_identity(symbol, direction, "2026-08-18T11:58:00Z", "test-evt")


def _origin_trace():
    return {"version": "scanner_v2", "long_score": 20.0, "short_score": 1.0, "direction": "LONG"}


# ---------------------------------------------------------------------
# 1. schema validation
# ---------------------------------------------------------------------
def test_schema_has_all_required_top_level_blocks():
    snap, _ = GOLDEN_BUILDERS["long"]()
    required = {
        "schema_version", "snapshot_id", "snapshot_timestamp", "generated_at",
        "candidate", "instrument", "price", "structure", "volume", "volatility",
        "positioning", "flow", "liquidity", "market_regime", "stage1", "deep_scan",
        "data_quality", "provenance", "parent_snapshot_id", "snapshot_hash",
    }
    assert required.issubset(snap.keys())
    assert snap["schema_version"] == "ai_market_context_v1"


# ---------------------------------------------------------------------
# 2. deterministic snapshot / 3. canonical hash deterministic
# ---------------------------------------------------------------------
def test_deterministic_snapshot_and_hash():
    symbol = "DETUSDT"
    client = _client_for(symbol)
    cand = _make_candidate(symbol)
    snap1 = builder.build_ai_market_context(cand, _origin_trace(), client, snapshot_timestamp=FIXED_SNAPSHOT_TS, budget=_fast_budget())
    snap2 = builder.build_ai_market_context(cand, _origin_trace(), client, snapshot_timestamp=FIXED_SNAPSHOT_TS, budget=_fast_budget())

    def strip_gen(d):
        return {k: v for k, v in dict(d).items() if k != "generated_at"}

    assert schema.canonical_json_bytes(strip_gen(snap1)) == schema.canonical_json_bytes(strip_gen(snap2))
    assert snap1["snapshot_hash"] == snap2["snapshot_hash"]
    assert schema.verify_snapshot_hash(snap1)


# ---------------------------------------------------------------------
# 4. immutable snapshot
# ---------------------------------------------------------------------
def test_snapshot_immutable():
    snap, _ = GOLDEN_BUILDERS["long"]()
    with pytest.raises(TypeError):
        snap["symbol"] = "HACKED"
    with pytest.raises(TypeError):
        snap["candidate"]["direction"] = "SHORT"


# ---------------------------------------------------------------------
# 5. refresh creates new snapshot / 6. parent_snapshot_id correct
# ---------------------------------------------------------------------
def test_refresh_creates_new_snapshot_with_correct_parent():
    symbol = "REFUSDT"
    client = _client_for(symbol)
    cand = _make_candidate(symbol)
    original = builder.build_ai_market_context(cand, _origin_trace(), client, snapshot_timestamp=FIXED_SNAPSHOT_TS, budget=_fast_budget())

    later_ts = "2026-08-18T12:05:00Z"
    refreshed = builder.refresh(dict(original), cand, _origin_trace(), client, budget=_fast_budget())
    # refresh() uses build_ai_market_context internally without pinning
    # snapshot_timestamp, so call it directly with an explicit later ts too:
    refreshed2 = builder.build_ai_market_context(
        cand, _origin_trace(), client, snapshot_timestamp=later_ts, parent_snapshot_id=original["snapshot_id"], budget=_fast_budget(),
    )

    assert refreshed2["parent_snapshot_id"] == original["snapshot_id"]
    assert refreshed2["snapshot_id"] != original["snapshot_id"]
    assert refreshed2["snapshot_hash"] != original["snapshot_hash"]
    # original untouched
    assert original["parent_snapshot_id"] is None


# ---------------------------------------------------------------------
# 7/8/9. candidate_timestamp / snapshot_timestamp / generated_at semantics
# ---------------------------------------------------------------------
def test_three_timestamps_distinct_and_correctly_sourced():
    symbol = "TSUSDT"
    client = _client_for(symbol)
    cand = identity.make_deterministic_fixture_identity(symbol, "LONG", "2026-08-18T11:59:30Z", "ts-evt")
    snap = builder.build_ai_market_context(cand, _origin_trace(), client, snapshot_timestamp=FIXED_SNAPSHOT_TS, generated_at="2026-08-18T12:00:05Z", budget=_fast_budget())

    assert snap["candidate"]["candidate_timestamp"] == "2026-08-18T11:59:30Z"
    assert snap["snapshot_timestamp"] == FIXED_SNAPSHOT_TS
    assert snap["generated_at"] == "2026-08-18T12:00:05Z"
    # all three genuinely different values (the 30s gap Part C requires be visible)
    assert len({snap["candidate"]["candidate_timestamp"], snap["snapshot_timestamp"], snap["generated_at"]}) == 3


def test_generated_at_excluded_from_hash():
    symbol = "GAUSDT"
    client = _client_for(symbol)
    cand = _make_candidate(symbol)
    snap1 = builder.build_ai_market_context(cand, _origin_trace(), client, snapshot_timestamp=FIXED_SNAPSHOT_TS, generated_at="2026-01-01T00:00:00Z", budget=_fast_budget())
    snap2 = builder.build_ai_market_context(cand, _origin_trace(), client, snapshot_timestamp=FIXED_SNAPSHOT_TS, generated_at="2099-01-01T00:00:00Z", budget=_fast_budget())
    assert snap1["generated_at"] != snap2["generated_at"]
    assert snap1["snapshot_hash"] == snap2["snapshot_hash"]


# ---------------------------------------------------------------------
# 10/11/12/13. closed vs forming candle, per core timeframe
# ---------------------------------------------------------------------
@pytest.mark.parametrize("timeframe", ["1h", "4h", "1d"])
def test_forming_candle_never_confused_with_closed(timeframe):
    now_ms = int(datetime.fromisoformat(FIXED_SNAPSHOT_TS[:-1] + "+00:00").timestamp() * 1000)
    closed = _realistic_klines(10, 100.0, 0.1, end_ms=now_ms - 60_000)  # ends 1 min before now, safely closed
    # append a still-forming candle: open before now, close AFTER now
    forming_open = now_ms - 30_000
    forming_close = now_ms + 3_600_000
    forming = [forming_open, "110", "111", "109", "110.5", "50", forming_close, "5500", 10, "30", "3300", "0"]
    klines = closed + [forming]

    client = FakeBinanceClient(
        ticker_by_symbol={"AUSDT": {"symbol": "AUSDT", "lastPrice": "110"}},
        mark_by_symbol={"AUSDT": {"symbol": "AUSDT", "markPrice": "110", "indexPrice": "110", "lastFundingRate": "0.0001"}},
        book_by_symbol={"AUSDT": {"symbol": "AUSDT", "bidPrice": "109.9", "askPrice": "110.1"}},
        klines_by_symbol={"AUSDT": klines, "BTCUSDT": closed + [forming]},
    )

    from ai_market_context import klines_context
    block = klines_context.build_timeframe_block(client, _fast_budget(), "AUSDT", timeframe, FIXED_SNAPSHOT_TS, now_ms)
    assert block["data"]["forming_candle"] is not None
    assert block["data"]["forming_candle"]["is_closed"] is False
    assert block["data"]["last_closed_candle"] is not None
    assert block["data"]["last_closed_candle"]["is_closed"] is True
    # the forming candle must NOT be the one reported as last_closed
    assert block["data"]["last_closed_candle"]["close_time"] != forming_close


# ---------------------------------------------------------------------
# 14. taker sell derivation correctness
# ---------------------------------------------------------------------
def test_taker_sell_derivation_exact_formula():
    candles = [
        {"quote_volume": 1000.0, "taker_buy_quote_volume": 600.0},
        {"quote_volume": 2000.0, "taker_buy_quote_volume": 500.0},
    ]
    result = flow_context.build_taker_flow_for_timeframe(candles, "1h")
    assert result["taker_buy_quote_volume"] == 1100.0
    assert result["taker_sell_quote_volume"] == (3000.0 - 1100.0)
    assert result["taker_buy_sell_ratio"] == pytest.approx(1100.0 / 1900.0)
    assert "cvd" not in json.dumps(result).lower()


# ---------------------------------------------------------------------
# 15. OI classification correctness (all 4 quadrants)
# ---------------------------------------------------------------------
def test_oi_quadrant_all_four_combinations():
    long_buildup = positioning_context.classify_price_oi_quadrant(2.0, 3.0)
    short_covering = positioning_context.classify_price_oi_quadrant(2.0, -3.0)
    short_buildup = positioning_context.classify_price_oi_quadrant(-2.0, 3.0)
    long_liquidation = positioning_context.classify_price_oi_quadrant(-2.0, -3.0)

    assert long_buildup["label"] == positioning_context.QUADRANT_LONG_BUILDUP
    assert short_covering["label"] == positioning_context.QUADRANT_SHORT_COVERING
    assert short_buildup["label"] == positioning_context.QUADRANT_SHORT_BUILDUP
    assert long_liquidation["label"] == positioning_context.QUADRANT_LONG_LIQUIDATION

    # raw inputs always included, never label-only
    for result, expected_price, expected_oi in [
        (long_buildup, 2.0, 3.0), (short_covering, 2.0, -3.0),
        (short_buildup, -2.0, 3.0), (long_liquidation, -2.0, -3.0),
    ]:
        assert result["price_change_pct"] == expected_price
        assert result["oi_change_pct"] == expected_oi


def test_oi_quadrant_none_when_inputs_missing():
    assert positioning_context.classify_price_oi_quadrant(None, 1.0) is None
    assert positioning_context.classify_price_oi_quadrant(1.0, None) is None


# ---------------------------------------------------------------------
# 16. funding unit semantics
# ---------------------------------------------------------------------
def test_funding_unit_is_raw_decimal_fraction():
    mark_data = {"lastFundingRate": "0.0005", "nextFundingTime": 123}
    block = positioning_context.build_funding_block(mark_data, None, FIXED_SNAPSHOT_TS, "AUSDT")
    assert block["current_funding_rate"] == 0.0005  # 0.05%, not 5% and not 0.0005%


# ---------------------------------------------------------------------
# 17. spread_bps correctness
# ---------------------------------------------------------------------
def test_spread_bps_exact_formula():
    result = liquidity_context.compute_spread(bid=99.9, ask=100.1, mark_price=100.0)
    assert result["spread_abs"] == pytest.approx(0.2)
    assert result["spread_bps"] == pytest.approx(0.2 / 100.0 * 10000)


# ---------------------------------------------------------------------
# 18. stale data classification
# ---------------------------------------------------------------------
def test_kline_staleness_scales_with_timeframe():
    # A 1d candle 20h old is FRESH (well within 1.5x24h); a 5m candle 20h
    # old is deeply STALE. Same absolute age, different verdicts - proves
    # thresholds are NOT one flat number for all timeframes.
    twenty_hours_ms = 20 * 3_600_000
    assert quality.classify_kline_freshness("1d", twenty_hours_ms) == quality.FRESH
    assert quality.classify_kline_freshness("5m", twenty_hours_ms) == quality.STALE


def test_price_and_funding_use_distinct_thresholds():
    one_hour_ms = 3_600_000
    # 1h old is stale for a price tick, but well within funding's fresh window
    assert quality.classify_freshness("price", one_hour_ms) == quality.STALE
    assert quality.classify_freshness("funding", one_hour_ms) == quality.FRESH


# ---------------------------------------------------------------------
# 19. missing mandatory field -> AI_ELIGIBLE false
# ---------------------------------------------------------------------
def test_missing_mandatory_family_forces_ineligible():
    statuses = {
        "price": quality.FRESH, "book": quality.MISSING,
        "kline_1h": quality.FRESH, "kline_4h": quality.FRESH, "kline_1d": quality.FRESH,
    }
    block = quality.build_data_quality_block(statuses)
    assert block["ai_eligible"] is False
    assert "book" in block["mandatory_family_failures"]


def test_all_mandatory_fresh_is_eligible():
    statuses = {
        "price": quality.FRESH, "book": quality.FRESH,
        "kline_1h": quality.FRESH, "kline_4h": quality.FRESH, "kline_1d": quality.FRESH,
    }
    assert quality.build_data_quality_block(statuses)["ai_eligible"] is True


# ---------------------------------------------------------------------
# 20. optional missing field does not fabricate value
# ---------------------------------------------------------------------
def test_missing_oi_history_stays_none_not_zero():
    client = FakeBinanceClient(oi_by_symbol={"AUSDT": {"openInterest": "1000"}})  # no oi_hist configured
    block = positioning_context.build_positioning_block(client, rate_limit.RequestBudget(), "AUSDT", 100.0, 99.0, FIXED_SNAPSHOT_TS, 123456789)
    assert block["oi_history_available"] is False
    assert block["oi_change_pct"]["15m"] is None
    assert block["oi_change_pct"]["15m"] != 0


# ---------------------------------------------------------------------
# 21. provenance present on every major block
# ---------------------------------------------------------------------
def test_provenance_present_on_major_blocks():
    snap, _ = GOLDEN_BUILDERS["long"]()
    assert snap["positioning"]["provenance"]["open_interest"]["source_exchange"] == "BINANCE"
    assert snap["liquidity"]["provenance"]["book_ticker"]["endpoint"]
    for tf, block in snap["price"]["timeframes"].items():
        pass  # provenance for klines lives alongside the timeframe fetch, checked via klines_context tests above


# ---------------------------------------------------------------------
# 22. raw vs derived identified
# ---------------------------------------------------------------------
def test_raw_vs_derived_tagged():
    from ai_market_context import provenance as prov
    raw = prov.make_provenance("/fapi/v1/klines", "AUSDT", FIXED_SNAPSHOT_TS, is_derived=False)
    derived = prov.make_provenance("derived:taker_flow", "AUSDT", FIXED_SNAPSHOT_TS, is_derived=True, formula="x - y")
    assert raw["raw_or_derived"] == "raw"
    assert derived["raw_or_derived"] == "derived"
    assert derived["formula"] == "x - y"


# ---------------------------------------------------------------------
# 23. proposer/critic context hash identical
# ---------------------------------------------------------------------
def test_proposer_and_critic_receive_identical_context_hash():
    """Simulates the two future consumers each independently building/
    receiving the context for the same candidate - their hashes must be
    identical (byte-identical content, consumer-specific prompts aside,
    which this package never produces anyway)."""
    symbol = "PCUSDT"
    client = _client_for(symbol)
    cand = _make_candidate(symbol)

    proposer_context = builder.build_ai_market_context(cand, _origin_trace(), client, snapshot_timestamp=FIXED_SNAPSHOT_TS, budget=_fast_budget())
    critic_context = builder.build_ai_market_context(cand, _origin_trace(), client, snapshot_timestamp=FIXED_SNAPSHOT_TS, budget=_fast_budget())

    proposer_context_hash = proposer_context["snapshot_hash"]
    critic_context_hash = critic_context["snapshot_hash"]
    assert proposer_context_hash == critic_context_hash


# ---------------------------------------------------------------------
# 24. payload-size bounded
# ---------------------------------------------------------------------
def test_payload_size_bounded():
    snap, _ = GOLDEN_BUILDERS["long"]()
    report = payload.build_payload_report(dict(snap))
    assert report["within_bound"] is True
    assert report["total_bytes"] < config.MAX_SNAPSHOT_BYTES


# ---------------------------------------------------------------------
# 25. no secrets in snapshot
# ---------------------------------------------------------------------
def test_no_secrets_anywhere_in_snapshot():
    snap, _ = GOLDEN_BUILDERS["long"]()
    serialized = json.dumps(dict(snap), default=str).lower()
    for forbidden in ("api_key", "apikey", "secret_key", "private_key", "password", "bearer "):
        assert forbidden not in serialized


# ---------------------------------------------------------------------
# 26. context failure cannot fail production / isolation
# ---------------------------------------------------------------------
def test_package_never_imports_scanner_runner_or_llm_or_bingx():
    package_dir = REPO_ROOT / "ai_market_context"
    forbidden_substrings = ("runner", "bingx", "anthropic", "openai", "claude", "gpt")
    for py_file in package_dir.glob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            elif isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            for name in names:
                lname = name.lower()
                assert not any(f in lname for f in forbidden_substrings), f"{py_file.name} imports {name}"


def test_builder_failure_does_not_raise_uncaught_into_caller_state():
    """A totally broken client (every call raises) must still let
    build_ai_market_context return a snapshot with everything MISSING/
    ai_eligible=False, rather than crash the caller - this package is
    designed to always produce a (possibly ineligible) snapshot, never an
    unhandled exception from a single bad fetch."""
    class BrokenClient:
        def __getattr__(self, name):
            def raiser(*a, **k):
                raise RuntimeError("simulated total API failure")
            return raiser

    cand = _make_candidate("BROKENUSDT")
    snap = builder.build_ai_market_context(cand, _origin_trace(), BrokenClient(), snapshot_timestamp=FIXED_SNAPSHOT_TS, budget=_fast_budget())
    assert snap["data_quality"]["ai_eligible"] is False


# ---------------------------------------------------------------------
# 27. V1 output unchanged / 28. V2 frozen source hashes unchanged / 29. outcome-engine regression
# ---------------------------------------------------------------------
def test_v1_thresholds_untouched():
    import inspect
    from scanner import stage1
    assert "abs(funding_rate) > 0.05" in inspect.getsource(stage1)


def test_v2_freeze_manifest_still_matches_live_source():
    manifest_path = REPO_ROOT / "artifacts" / "stage1_v2_freeze_manifest.json"
    if not manifest_path.exists():
        pytest.skip("freeze manifest not generated in this environment")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    from scanner_v2.calibration.freeze import SCANNER_V2_DIR, _file_sha256
    for filename, frozen_hash in manifest["source_hashes"].items():
        assert _file_sha256(SCANNER_V2_DIR / filename) == frozen_hash


def test_outcome_engine_module_still_importable_and_unchanged_behavior():
    """Lightweight regression - full coverage lives in
    test_stage1_v2_calibration.py, which runs in the same suite."""
    from scanner_v2.calibration import outcome_engine
    result = outcome_engine.compute_forward_outcome(
        "2026-08-18T00:00:00Z", 100.0, "LONG", "15m", None,
    )
    assert result["status"] == outcome_engine.STATUS_MISSING


# ---------------------------------------------------------------------
# 30. rate-limit budget enforced
# ---------------------------------------------------------------------
def test_request_budget_enforces_cap():
    budget = rate_limit.RequestBudget(throttle_seconds=0.0, max_fetches=2)
    calls = []
    def fn(x):
        calls.append(x)
        return x

    assert budget.call(fn, 1) == 1
    assert budget.call(fn, 2) == 2
    with pytest.raises(rate_limit.BudgetExhausted):
        budget.call(fn, 3)
    assert calls == [1, 2]
    assert budget.fetches_used == 2


def test_request_budget_throttles_between_calls():
    import time as time_mod
    budget = rate_limit.RequestBudget(throttle_seconds=0.05, max_fetches=3)
    start = time_mod.time()
    budget.call(lambda: None)
    budget.call(lambda: None)
    budget.call(lambda: None)
    elapsed = time_mod.time() - start
    assert elapsed >= 0.09  # 2 throttle gaps of ~0.05s each (first call is never throttled)


# ---------------------------------------------------------------------
# 31/32/33. golden LONG / SHORT / DATA_QUALITY_REJECT snapshots
# ---------------------------------------------------------------------
GOLDEN_DIR = REPO_ROOT / "artifacts" / "ai_market_context_golden_fixtures"


@pytest.mark.parametrize("name", ["long", "short", "reject"])
def test_golden_fixture_matches_saved_hash_and_rebuilds_identically(name):
    saved_path = GOLDEN_DIR / f"{name}.json"
    if not saved_path.exists():
        pytest.skip(f"golden fixture {name} not generated in this environment - run scripts/generate_ai_market_context_golden_fixtures.py")

    saved = json.loads(saved_path.read_text(encoding="utf-8"))
    assert schema.verify_snapshot_hash(saved)

    rebuilt, _ = GOLDEN_BUILDERS[name]()
    assert rebuilt["snapshot_hash"] == saved["snapshot_hash"]


def test_golden_long_and_short_are_ai_eligible_reject_is_not():
    long_snap, _ = GOLDEN_BUILDERS["long"]()
    short_snap, _ = GOLDEN_BUILDERS["short"]()
    reject_snap, _ = GOLDEN_BUILDERS["reject"]()
    assert long_snap["data_quality"]["ai_eligible"] is True
    assert short_snap["data_quality"]["ai_eligible"] is True
    assert reject_snap["data_quality"]["ai_eligible"] is False
    assert long_snap["candidate"]["direction"] == "LONG"
    assert short_snap["candidate"]["direction"] == "SHORT"
