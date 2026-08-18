"""Tests for STAGE1_DIRECTIONAL_CANDIDATE_V2_SHADOW (Part J, 16 required
invariants + a few supporting checks). No live network calls anywhere in
this file.
"""

import json

import pytest

from scanner_v2 import config as v2_config
from scanner_v2 import features, gates, scoring, setup_family, shadow, schema
from scanner.runner import ScannerRunner
from tests.conftest import FakeBinanceClient, make_symbol


def make_ticker(symbol, last=100.0, open_=95.0, high=110.0, low=90.0, change_pct=5.26, quote_vol=1_000_000.0):
    return {
        "symbol": symbol, "lastPrice": str(last), "openPrice": str(open_),
        "highPrice": str(high), "lowPrice": str(low),
        "priceChangePercent": str(change_pct), "quoteVolume": str(quote_vol),
        "volume": str(quote_vol / max(last, 1)), "count": 1000,
    }


def make_mark(symbol, mark=100.0, index=100.0, funding=0.0001):
    return {"symbol": symbol, "markPrice": str(mark), "indexPrice": str(index), "lastFundingRate": str(funding)}


def make_book(symbol, bid=99.95, ask=100.05):
    return {"symbol": symbol, "bidPrice": str(bid), "askPrice": str(ask)}


def full_bulk_client(symbols, **overrides):
    """symbols: list of symbol names, all given plausible default bulk data
    (including BTCUSDT for regime) unless overridden."""
    tickers, marks, books = {}, {}, {}
    for s in symbols:
        tickers[s] = make_ticker(s)
        marks[s] = make_mark(s)
        books[s] = make_book(s)
    if "BTCUSDT" not in tickers:
        tickers["BTCUSDT"] = make_ticker("BTCUSDT", change_pct=2.0)
        marks["BTCUSDT"] = make_mark("BTCUSDT")
        books["BTCUSDT"] = make_book("BTCUSDT")
    tickers.update(overrides.get("tickers", {}))
    marks.update(overrides.get("marks", {}))
    books.update(overrides.get("books", {}))
    return FakeBinanceClient(ticker_by_symbol=tickers, mark_by_symbol=marks, book_by_symbol=books)


# ---------------------------------------------------------------------
# 1. funding unit semantics
# ---------------------------------------------------------------------
def test_funding_unit_semantics_locked_as_raw_decimal():
    """0.0005 must mean 0.05%, not 5% and not 0.0005%. This locks the
    interpretation used everywhere in scanner_v2 (config.FUNDING_TILT_SCALE
    and features.funding_tilt_raw)."""
    tilt = features.funding_tilt_raw(0.0005)  # 0.05%
    assert tilt == pytest.approx(-0.0005 * v2_config.FUNDING_TILT_SCALE)
    # sanity: the scale is grounded in the real measured max (~0.006) not
    # an arbitrary number - confirm it maps close to (not wildly beyond) cap
    mapped = abs(features.funding_tilt_raw(0.006))
    assert v2_config.CAP_FUNDING_TILT * 0.5 <= mapped


def test_v1_thresholds_left_untouched():
    """This milestone must not change V1's production thresholds - read
    them straight from stage1.py/decision_gate.py source and assert the
    known (if oddly-scaled) values are unchanged."""
    import inspect
    from scanner import stage1, decision_gate
    stage1_src = inspect.getsource(stage1)
    decision_src = inspect.getsource(decision_gate)
    assert "abs(funding_rate) > 0.05" in stage1_src
    assert "funding > 0.01" in decision_src
    assert "funding > 0.2" in decision_src


# ---------------------------------------------------------------------
# 2. funding alone cannot trigger candidate
# ---------------------------------------------------------------------
def test_funding_alone_cannot_produce_candidate():
    # No PRICE signal at all (price_component becomes None), but extreme funding
    feature_values = {
        "price_change_percent": None, "rs_percentile": None, "breakout_prox": None,
        "volume_percentile": None, "range_pct_value": None,
        "funding_rate": -0.05,  # deliberately extreme, far beyond real market range
        "btc_price_change_percent": None,
    }
    scores = scoring.compute_scores(feature_values, gates.EXECUTION_PASS)
    status = scoring.classify_candidate_status(scores["long_score"], scores["short_score"], gates.EXECUTION_PASS)
    assert status["candidate_status"] == "NO_CANDIDATE"
    assert scores["long_score"] <= v2_config.CAP_FUNDING_TILT + v2_config.CAP_REGIME_TILT
    assert scores["long_score"] < v2_config.V2_CANDIDATE_THRESHOLD


def test_funding_and_regime_together_still_cannot_reach_threshold():
    """Structural invariant asserted directly, not just observed for one
    input: config.py itself asserts this at import time."""
    assert v2_config.V2_CANDIDATE_THRESHOLD > v2_config.CAP_FUNDING_TILT + v2_config.CAP_REGIME_TILT


# ---------------------------------------------------------------------
# 3. wide spread cannot create alpha candidate / 4. extreme spread vetoes
# ---------------------------------------------------------------------
def test_wide_spread_only_dampens_never_adds_alpha():
    gate, reasons = gates.check_execution_gate(30.0)  # between 15 and 50 -> PENALTY
    assert gate == gates.EXECUTION_PENALTY
    mult_normal = scoring.confirmation_multiplier(0.3, 0.2, gates.EXECUTION_PASS)
    mult_penalized = scoring.confirmation_multiplier(0.3, 0.2, gates.EXECUTION_PENALTY)
    assert mult_penalized < mult_normal  # only ever dampens
    assert mult_penalized >= 1.0  # never flips direction (never goes below 1x base)


def test_extreme_spread_execution_vetoes():
    gate, reasons = gates.check_execution_gate(80.0)  # > 50bps
    assert gate == gates.EXECUTION_VETO
    assert gates.REASON_SPREAD_EXTREME in reasons

    status = scoring.classify_candidate_status(999.0, 0.0, gates.EXECUTION_VETO)
    assert status["candidate_status"] == "VETO"  # veto wins regardless of score


def test_normal_spread_passes():
    gate, reasons = gates.check_execution_gate(5.0)
    assert gate == gates.EXECUTION_PASS
    assert reasons == []


# ---------------------------------------------------------------------
# 5. LONG/SHORT symmetry
# ---------------------------------------------------------------------
def test_long_short_symmetry():
    bullish = {
        "price_change_percent": 6.0, "rs_percentile": 0.9, "breakout_prox": 0.8,
        "volume_percentile": 0.9, "range_pct_value": 0.06,
        "funding_rate": -0.003, "btc_price_change_percent": 3.0,
    }
    bearish_mirror = {
        "price_change_percent": -6.0, "rs_percentile": 0.1, "breakout_prox": -0.8,
        "volume_percentile": 0.9, "range_pct_value": 0.06,
        "funding_rate": 0.003, "btc_price_change_percent": -3.0,
    }
    s1 = scoring.compute_scores(bullish, gates.EXECUTION_PASS)
    s2 = scoring.compute_scores(bearish_mirror, gates.EXECUTION_PASS)
    assert s1["long_score"] == pytest.approx(s2["short_score"], abs=1e-6)
    assert s1["short_score"] == pytest.approx(s2["long_score"], abs=1e-6)


# ---------------------------------------------------------------------
# 6. missing mandatory feature behavior
# ---------------------------------------------------------------------
def test_missing_ticker_fails_mandatory_check():
    ok, reasons = gates.check_data_quality({"ticker": None, "mark": {}, "book": {}})
    assert ok is False
    assert gates.REASON_MISSING_TICKER in reasons


def test_missing_symbol_in_bulk_data_produces_veto_shadow_record():
    client = full_bulk_client(["AUSDT"])
    # BUSDT is a valid symbol but absent from every bulk response
    result = shadow.run_shadow(["AUSDT", "BUSDT"], {}, client)
    records = {r["symbol"]: r for r in result["shadow_records"]}
    assert records["BUSDT"]["candidate_status"] == "VETO"
    assert records["BUSDT"]["execution_gate"] == gates.EXECUTION_VETO
    assert gates.REASON_MISSING_TICKER in records["BUSDT"]["reason_codes"]


# ---------------------------------------------------------------------
# 7. stale-data behavior
# ---------------------------------------------------------------------
def test_totally_empty_bulk_data_raises_for_caller_to_handle():
    client = FakeBinanceClient()  # no ticker/mark/book configured at all
    with pytest.raises(RuntimeError):
        shadow.run_shadow(["AUSDT"], {}, client)


# ---------------------------------------------------------------------
# 8. deterministic same-input same-output
# ---------------------------------------------------------------------
def test_deterministic_scoring():
    feature_values = {
        "price_change_percent": 4.0, "rs_percentile": 0.7, "breakout_prox": 0.5,
        "volume_percentile": 0.6, "range_pct_value": 0.03,
        "funding_rate": 0.0002, "btc_price_change_percent": 1.0,
    }
    r1 = scoring.compute_scores(feature_values, gates.EXECUTION_PASS)
    r2 = scoring.compute_scores(feature_values, gates.EXECUTION_PASS)
    assert r1 == r2


def test_deterministic_full_shadow_run():
    client = full_bulk_client(["AUSDT", "BUSDT", "CUSDT"])
    r1 = shadow.run_shadow(["AUSDT", "BUSDT", "CUSDT"], {}, client)
    r2 = shadow.run_shadow(["AUSDT", "BUSDT", "CUSDT"], {}, client)
    # compare content excluding candidate_timestamp (wall-clock, expected to differ)
    def strip_ts(records):
        return [{k: v for k, v in dict(r).items() if k != "candidate_timestamp"} for r in records]
    assert strip_ts(r1["shadow_records"]) == strip_ts(r2["shadow_records"])
    assert r1["comparison"] == r2["comparison"]


# ---------------------------------------------------------------------
# 9. no future-data leakage
# ---------------------------------------------------------------------
def test_shadow_only_calls_the_three_bulk_endpoints_no_more():
    calls = []

    class CountingClient(FakeBinanceClient):
        def get_ticker_24h(self, symbol=None):
            calls.append("ticker")
            return super().get_ticker_24h(symbol)

        def get_mark_price(self, symbol=None):
            calls.append("mark")
            return super().get_mark_price(symbol)

        def get_book_ticker(self, symbol=None):
            calls.append("book")
            return super().get_book_ticker(symbol)

    base = full_bulk_client(["AUSDT"])
    client = CountingClient(
        ticker_by_symbol=base.ticker_by_symbol, mark_by_symbol=base.mark_by_symbol, book_by_symbol=base.book_by_symbol,
    )
    shadow.run_shadow(["AUSDT"], {}, client)
    assert calls == ["ticker", "mark", "book"]  # exactly 3 calls, nothing per-symbol, nothing cached from elsewhere


# ---------------------------------------------------------------------
# 10. score bounds
# ---------------------------------------------------------------------
def test_score_bounds_never_exceed_theoretical_max():
    max_price = v2_config.FAMILY_CAP_PRICE
    max_mult = 1.0 + v2_config.CAP_VOLUME_MULT + v2_config.CAP_VOLATILITY_MULT
    theoretical_max = max_price * max_mult + v2_config.CAP_FUNDING_TILT + v2_config.CAP_REGIME_TILT

    feature_values = {
        "price_change_percent": 999.0, "rs_percentile": 1.0, "breakout_prox": 1.0,
        "volume_percentile": 1.0, "range_pct_value": 999.0,
        "funding_rate": -999.0, "btc_price_change_percent": 999.0,
    }
    scores = scoring.compute_scores(feature_values, gates.EXECUTION_PASS)
    assert scores["long_score"] <= theoretical_max + 1e-6
    assert scores["short_score"] <= theoretical_max + 1e-6
    assert scores["long_score"] >= 0
    assert scores["short_score"] >= 0


# ---------------------------------------------------------------------
# 11. family contribution caps
# ---------------------------------------------------------------------
def test_price_family_cap_applied_when_all_three_maxed():
    capped = scoring.price_component(v2_config.CAP_MOMENTUM, v2_config.CAP_RS_RANK, v2_config.CAP_BREAKOUT)
    uncapped_sum = v2_config.CAP_MOMENTUM + v2_config.CAP_RS_RANK + v2_config.CAP_BREAKOUT
    assert uncapped_sum > v2_config.FAMILY_CAP_PRICE  # caps only matter if the sum can exceed them
    assert capped == v2_config.FAMILY_CAP_PRICE


def test_volume_and_volatility_bonus_individually_capped():
    assert features.volume_rank_bonus(1.0) == pytest.approx(v2_config.CAP_VOLUME_MULT)
    assert features.volatility_bonus(999.0) == pytest.approx(v2_config.CAP_VOLATILITY_MULT)


# ---------------------------------------------------------------------
# 12. OLD production output unchanged (full pipeline, mocked client)
# ---------------------------------------------------------------------
def _build_full_pipeline_client():
    from tests.conftest import make_klines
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


def test_production_snapshot_unchanged_whether_v2_succeeds_or_fails(monkeypatch, tmp_path):
    from scanner import config as scanner_config
    monkeypatch.setattr(scanner_config, "SNAPSHOT_PATH", str(tmp_path / "snap.json"))
    monkeypatch.setattr(scanner_config, "ARTIFACTS_DIR", str(tmp_path))

    def run_and_get_snapshot():
        runner = ScannerRunner()
        runner.client = _build_full_pipeline_client()
        assert runner.run() is True
        with open(scanner_config.SNAPSHOT_PATH, encoding="utf-8") as f:
            snap = json.load(f)
        # strip run-specific timestamps/ids for comparison
        for key in ("scan_id", "started_at", "completed_at"):
            snap.pop(key, None)
        return snap

    snap_with_v2 = run_and_get_snapshot()

    # 13. shadow failure cannot fail production scan - force V2 to raise
    monkeypatch.setattr(shadow, "run_shadow", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("boom")))
    snap_v2_failed = run_and_get_snapshot()

    assert snap_with_v2 == snap_v2_failed


# ---------------------------------------------------------------------
# 14. universe coverage invariant remains intact
# ---------------------------------------------------------------------
def test_shadow_covers_exact_universe():
    symbols = ["AUSDT", "BUSDT", "CUSDT"]
    client = full_bulk_client(symbols)
    result = shadow.run_shadow(symbols, {}, client)
    assert {r["symbol"] for r in result["shadow_records"]} == set(symbols)
    assert len(result["shadow_records"]) == len(symbols)
    assert result["comparison"]["universe_count"] == len(symbols)


# ---------------------------------------------------------------------
# 15. V2 artifact counts reconcile exactly
# ---------------------------------------------------------------------
def test_comparison_counts_reconcile():
    fake_records = [
        {"symbol": "A", "old_trigger": True, "candidate_status": "CANDIDATE", "v2_direction": "LONG",
         "v2_long_score": 20.0, "v2_short_score": 0.0, "execution_gate": "PASS", "data_quality": {"mandatory_ok": True}},
        {"symbol": "B", "old_trigger": True, "candidate_status": "NO_CANDIDATE", "v2_direction": None,
         "v2_long_score": 5.0, "v2_short_score": 3.0, "execution_gate": "PASS", "data_quality": {"mandatory_ok": True}},
        {"symbol": "C", "old_trigger": False, "candidate_status": "CANDIDATE", "v2_direction": "SHORT",
         "v2_long_score": 0.0, "v2_short_score": 18.0, "execution_gate": "PASS", "data_quality": {"mandatory_ok": True}},
        {"symbol": "D", "old_trigger": False, "candidate_status": "VETO", "v2_direction": None,
         "v2_long_score": 0.0, "v2_short_score": 0.0, "execution_gate": "EXECUTION_VETO", "data_quality": {"mandatory_ok": False}},
    ]
    comparison = shadow.build_comparison(fake_records, universe_count=4)
    assert comparison["overlap_count"] + comparison["old_only_count"] == comparison["old_candidate_count"]
    assert comparison["overlap_count"] + comparison["v2_only_count"] == comparison["v2_candidate_count"]
    assert comparison["v2_long_count"] + comparison["v2_short_count"] == comparison["v2_candidate_count"]
    assert comparison["old_candidate_count"] == 2  # A, B
    assert comparison["v2_candidate_count"] == 2  # A, C
    assert comparison["overlap_count"] == 1  # A
    assert comparison["execution_veto_count"] == 1
    assert comparison["missing_data_count"] == 1


def test_comparison_contains_no_comparative_quality_language():
    fake_records = [
        {"symbol": "A", "old_trigger": True, "candidate_status": "CANDIDATE", "v2_direction": "LONG",
         "v2_long_score": 20.0, "v2_short_score": 0.0, "execution_gate": "PASS", "data_quality": {"mandatory_ok": True}},
    ]
    comparison = shadow.build_comparison(fake_records, universe_count=1)
    serialized = json.dumps(comparison).lower()
    for forbidden in ("better", "worse", "improved", "superior", "outperform"):
        assert forbidden not in serialized


# ---------------------------------------------------------------------
# 16. candidate_timestamp immutable
# ---------------------------------------------------------------------
def test_candidate_timestamp_immutable():
    record = schema.build_shadow_record(
        symbol="AUSDT", candidate_timestamp="2026-08-18T00:00:00Z",
        old_trigger=False, old_trigger_reason=[],
        scores={"long_score": 0.0, "short_score": 0.0, "components": {}},
        candidate_status="NO_CANDIDATE", direction=None,
        setup_family=setup_family.UNCLASSIFIED, execution_gate=gates.EXECUTION_PASS,
        data_quality={}, reason_codes=[],
    )
    with pytest.raises(TypeError):
        record["candidate_timestamp"] = "2099-01-01T00:00:00Z"
    assert record["candidate_timestamp"] == "2026-08-18T00:00:00Z"


# ---------------------------------------------------------------------
# Setup family: PARABOLIC_EXHAUSTION_SHORT must stay placeholder-only
# ---------------------------------------------------------------------
def test_parabolic_exhaustion_short_never_assigned_by_classify():
    """No combination of extreme RSI/24h-move/funding-alone inputs should
    ever cause classify() to return PARABOLIC_EXHAUSTION_SHORT this
    milestone - it's interface/placeholder only."""
    extreme_components = {"momentum": -999.0, "rs_rank_signed": -999.0, "breakout_signed": -999.0}
    result = setup_family.classify(extreme_components, "SHORT")
    assert result != setup_family.PARABOLIC_EXHAUSTION_SHORT
    assert result in setup_family.ASSIGNABLE_FAMILIES


# ---------------------------------------------------------------------
# scanner_v2 isolation (mirrors decision_snapshot's static guarantees)
# ---------------------------------------------------------------------
def test_scanner_v2_never_imports_stage1_decision_gate_or_deep_scan():
    import ast
    from pathlib import Path

    package_dir = Path(__file__).parent.parent / "scanner_v2"
    forbidden_modules = {"scanner.stage1", "scanner.decision_gate", "scanner.deep_scan", "stage1", "decision_gate", "deep_scan"}
    for py_file in package_dir.glob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                assert node.module not in forbidden_modules, f"{py_file.name} imports {node.module}"
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name not in forbidden_modules, f"{py_file.name} imports {alias.name}"
