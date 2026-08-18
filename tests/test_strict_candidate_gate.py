"""Tests for STRICT_CANDIDATE_ELIGIBILITY_GATE_M1 (Part U, ~21 required
adversarial items, plus schema/determinism/immutability coverage). No live
network calls anywhere in this file.
"""

import ast
import copy
import json
from pathlib import Path

import pytest

from ai_market_context import identity as amc_identity
from ai_market_context import schema as amc_schema
from strict_candidate_gate import evaluate_candidate, hashing, reason_codes as rc
from strict_candidate_gate import identity_adapter, post_context_gate, pre_context_gate
from strict_candidate_gate.geometry_adapter import resolve_geometry
from strict_candidate_gate.resource_budget import RoutingBudget
from tests.strict_candidate_gate_golden_fixtures import (
    FIXED_TS, GOLDEN_BUILDERS, _client_for_v2, _fast_context_budget, _fresh_dedupe_path, _v2_event,
)

REPO_ROOT = Path(__file__).parent.parent


# ---------------------------------------------------------------------
# Golden fixtures: schema / determinism / immutability / SHADOW invariant
# ---------------------------------------------------------------------
@pytest.mark.parametrize("name", list(GOLDEN_BUILDERS.keys()))
def test_golden_fixtures_produce_expected_final_status(name):
    raw, source_hint, kwargs = GOLDEN_BUILDERS[name]()
    record = evaluate_candidate(raw, source_hint, **kwargs)
    if name == "v1_long_clean_pass":
        assert record["final_status"] == "AI_READY"
    elif name == "v2_spread_reject":
        assert record["final_status"] == "REJECT"
        assert "REJECT_SPREAD" in record["hard_vetoes"]
    else:
        assert record["final_status"] == "SHADOW_AI_READY"


def test_record_has_all_required_schema_fields():
    raw, source_hint, kwargs = GOLDEN_BUILDERS["v2_long_clean_pass"]()
    record = evaluate_candidate(raw, source_hint, **kwargs)
    for key in ("schema_version", "gate_id", "candidate_id", "candidate_timestamp", "evaluated_at",
                "source", "pre_context", "post_context", "final_status", "hard_vetoes", "diagnostics", "gate_hash"):
        assert key in record, f"missing top-level key {key}"
    for key in ("stage1_version", "deep_scan_version", "context_snapshot_id", "context_snapshot_hash"):
        assert key in record["source"]
    assert record["schema_version"] == "strict_candidate_gate_v1"


def test_determinism_same_inputs_same_gate_hash():
    raw1, source_hint1, kwargs1 = GOLDEN_BUILDERS["v2_long_clean_pass"]()
    raw2, source_hint2, kwargs2 = GOLDEN_BUILDERS["v2_long_clean_pass"]()
    record1 = evaluate_candidate(raw1, source_hint1, **kwargs1)
    record2 = evaluate_candidate(raw2, source_hint2, **kwargs2)
    assert record1["gate_hash"] == record2["gate_hash"]
    assert record1["final_status"] == record2["final_status"] == "SHADOW_AI_READY"


def test_record_is_immutable():
    raw, source_hint, kwargs = GOLDEN_BUILDERS["v2_long_clean_pass"]()
    record = evaluate_candidate(raw, source_hint, **kwargs)
    with pytest.raises(TypeError):
        record["final_status"] = "HACKED"
    with pytest.raises(TypeError):
        record["source"]["context_snapshot_hash"] = "HACKED"


def test_shadow_never_becomes_ai_ready():
    """Adversarial: a maximally-clean V2/SHADOW candidate (passes every
    single check) must still cap at SHADOW_AI_READY, never plain
    AI_READY - Stage1 V2 is frozen/shadow-only for this whole project."""
    raw, source_hint, kwargs = GOLDEN_BUILDERS["v2_long_clean_pass"]()
    record = evaluate_candidate(raw, source_hint, **kwargs)
    assert record["post_context"]["status"] == "PASS"
    assert record["final_status"] == "SHADOW_AI_READY"
    assert record["final_status"] != "AI_READY"


def test_v1_production_reaches_plain_ai_ready():
    raw, source_hint, kwargs = GOLDEN_BUILDERS["v1_long_clean_pass"]()
    record = evaluate_candidate(raw, source_hint, **kwargs)
    assert record["final_status"] == "AI_READY"


def test_gate_hash_roundtrip():
    raw, source_hint, kwargs = GOLDEN_BUILDERS["v2_long_clean_pass"]()
    record = evaluate_candidate(raw, source_hint, **kwargs)
    assert hashing.verify_gate_hash(record) is True
    tampered = dict(record)
    tampered["final_status"] = "AI_READY"  # simulate a tampered/forged record
    assert hashing.verify_gate_hash(tampered) is False


# ---------------------------------------------------------------------
# LONG/SHORT symmetry
# ---------------------------------------------------------------------
def test_long_short_symmetry_pre_context():
    raw_long, sh_long, kw_long = GOLDEN_BUILDERS["v2_long_clean_pass"]()
    raw_short, sh_short, kw_short = GOLDEN_BUILDERS["v2_short_clean_pass"]()
    record_long = evaluate_candidate(raw_long, sh_long, **kw_long)
    record_short = evaluate_candidate(raw_short, sh_short, **kw_short)
    assert record_long["pre_context"]["status"] == record_short["pre_context"]["status"] == "PASS"
    assert record_long["final_status"] == record_short["final_status"] == "SHADOW_AI_READY"


# ---------------------------------------------------------------------
# Candidate hygiene: stale / future / missing / invalid / duplicate
# ---------------------------------------------------------------------
def test_stale_candidate_rejected():
    symbol = "SCGSTALEUSDT"
    raw = _v2_event(symbol, "LONG", "stale-evt", candidate_timestamp="2026-08-01T00:00:00Z")
    client = _client_for_v2(symbol, "LONG")
    record = evaluate_candidate(
        raw, identity_adapter.SOURCE_V2_SHADOW, client, context_budget=_fast_context_budget(),
        evaluated_at=FIXED_TS, context_snapshot_timestamp=FIXED_TS, dedupe_path=_fresh_dedupe_path(),
    )
    assert record["final_status"] == "REJECT"
    assert "REJECT_STALE_CANDIDATE" in record["hard_vetoes"]
    assert record["post_context"]["status"] == "NOT_RUN"


def test_future_timestamp_candidate_rejected():
    symbol = "SCGFUTUREUSDT"
    raw = _v2_event(symbol, "LONG", "future-evt", candidate_timestamp="2026-08-19T00:00:00Z")
    client = _client_for_v2(symbol, "LONG")
    record = evaluate_candidate(
        raw, identity_adapter.SOURCE_V2_SHADOW, client, context_budget=_fast_context_budget(),
        evaluated_at=FIXED_TS, context_snapshot_timestamp=FIXED_TS, dedupe_path=_fresh_dedupe_path(),
    )
    assert record["final_status"] == "REJECT"
    assert "REJECT_STALE_CANDIDATE" in record["hard_vetoes"]


def test_missing_symbol_rejected():
    raw = _v2_event("SCGMISSINGUSDT", "LONG", "missing-symbol-evt")
    del raw["symbol"]
    client = _client_for_v2("SCGMISSINGUSDT", "LONG")
    record = evaluate_candidate(
        raw, identity_adapter.SOURCE_V2_SHADOW, client, context_budget=_fast_context_budget(),
        evaluated_at=FIXED_TS, context_snapshot_timestamp=FIXED_TS, dedupe_path=_fresh_dedupe_path(),
    )
    assert record["final_status"] == "REJECT"
    assert "REJECT_INVALID_CANDIDATE" in record["hard_vetoes"]
    assert record["post_context"]["status"] == "NOT_RUN"


def test_invalid_direction_rejected():
    symbol = "SCGINVALIDDIRUSDT"
    raw = _v2_event(symbol, "LONG", "invalid-dir-evt")
    raw["v2_direction"] = "SIDEWAYS"
    client = _client_for_v2(symbol, "LONG")
    record = evaluate_candidate(
        raw, identity_adapter.SOURCE_V2_SHADOW, client, context_budget=_fast_context_budget(),
        evaluated_at=FIXED_TS, context_snapshot_timestamp=FIXED_TS, dedupe_path=_fresh_dedupe_path(),
    )
    assert record["final_status"] == "REJECT"
    assert "REJECT_INVALID_CANDIDATE" in record["hard_vetoes"]


def test_duplicate_candidate_id_rejected():
    symbol = "SCGDUPUSDT"
    raw = _v2_event(symbol, "LONG", "dup-evt-1")
    client = _client_for_v2(symbol, "LONG")
    dedupe_path = _fresh_dedupe_path()
    record1 = evaluate_candidate(
        raw, identity_adapter.SOURCE_V2_SHADOW, client, context_budget=_fast_context_budget(),
        evaluated_at=FIXED_TS, context_snapshot_timestamp=FIXED_TS, dedupe_path=dedupe_path,
    )
    assert record1["final_status"] == "SHADOW_AI_READY"
    record2 = evaluate_candidate(
        raw, identity_adapter.SOURCE_V2_SHADOW, client, context_budget=_fast_context_budget(),
        evaluated_at=FIXED_TS, context_snapshot_timestamp=FIXED_TS, dedupe_path=dedupe_path,
    )
    assert record2["final_status"] == "REJECT"
    assert "REJECT_DUPLICATE" in record2["hard_vetoes"]


def test_v1_watch_not_promoted():
    raw, source_hint, kwargs = GOLDEN_BUILDERS["v1_long_clean_pass"]()
    raw = copy.deepcopy(raw)
    raw["scanner"]["direction"] = "WATCH"
    kwargs = dict(kwargs)
    kwargs["dedupe_path"] = _fresh_dedupe_path()
    record = evaluate_candidate(raw, source_hint, **kwargs)
    assert record["final_status"] == "REJECT"
    assert "REJECT_UPSTREAM_INVALID" in record["hard_vetoes"]
    assert record["post_context"]["status"] == "NOT_RUN"


@pytest.mark.parametrize("bad_status", ["VETO", "NO_CANDIDATE"])
def test_v2_non_candidate_status_rejected(bad_status):
    symbol = "SCGNOCANDUSDT"
    raw = _v2_event(symbol, "LONG", f"{bad_status.lower()}-evt")
    raw["candidate_status"] = bad_status
    raw["v2_direction"] = None
    client = _client_for_v2(symbol, "LONG")
    record = evaluate_candidate(
        raw, identity_adapter.SOURCE_V2_SHADOW, client, context_budget=_fast_context_budget(),
        evaluated_at=FIXED_TS, context_snapshot_timestamp=FIXED_TS, dedupe_path=_fresh_dedupe_path(),
    )
    assert record["final_status"] == "REJECT"
    assert "REJECT_UPSTREAM_INVALID" in record["hard_vetoes"]
    assert record["post_context"]["status"] == "NOT_RUN"


# ---------------------------------------------------------------------
# POST_CONTEXT_GATE: data quality / spread / liquidity / crossed book
# ---------------------------------------------------------------------
def test_huge_spread_rejected():
    raw, source_hint, kwargs = GOLDEN_BUILDERS["v2_spread_reject"]()
    record = evaluate_candidate(raw, source_hint, **kwargs)
    assert record["final_status"] == "REJECT"
    assert "REJECT_SPREAD" in record["hard_vetoes"]
    assert record["diagnostics"]["spread_bps"] > 50


def test_normal_spread_passes():
    raw, source_hint, kwargs = GOLDEN_BUILDERS["v2_long_clean_pass"]()
    record = evaluate_candidate(raw, source_hint, **kwargs)
    assert record["diagnostics"]["spread_bps"] <= 50
    assert "REJECT_SPREAD" not in record["hard_vetoes"]


def test_crossed_book_rejected():
    symbol = "SCGCROSSEDUSDT"
    client = _client_for_v2(symbol, "LONG")
    # Force a crossed/inverted book: bid > ask.
    client.book_by_symbol[symbol] = {"symbol": symbol, "bidPrice": "105.0", "askPrice": "100.0"}
    raw = _v2_event(symbol, "LONG", "crossed-book-evt")
    record = evaluate_candidate(
        raw, identity_adapter.SOURCE_V2_SHADOW, client, context_budget=_fast_context_budget(),
        evaluated_at=FIXED_TS, context_snapshot_timestamp=FIXED_TS, dedupe_path=_fresh_dedupe_path(),
    )
    assert record["final_status"] == "REJECT"
    assert "REJECT_CROSSED_BOOK" in record["hard_vetoes"]


def test_mandatory_context_stale_rejected():
    """Candidate itself is fresh enough for PRE_CONTEXT_GATE, but the
    context is built as-if from a moment 7 days after the underlying
    candle data - data_quality.ai_eligible must flip False and the gate
    must respect it verbatim, never override."""
    symbol = "SCGSTALECTXUSDT"
    client = _client_for_v2(symbol, "LONG")
    raw = _v2_event(symbol, "LONG", "stale-ctx-evt")
    record = evaluate_candidate(
        raw, identity_adapter.SOURCE_V2_SHADOW, client, context_budget=_fast_context_budget(),
        evaluated_at=FIXED_TS, context_snapshot_timestamp="2026-08-25T12:00:00Z", dedupe_path=_fresh_dedupe_path(),
    )
    assert record["final_status"] == "REJECT"
    assert "REJECT_DATA_QUALITY" in record["hard_vetoes"]
    assert record["diagnostics"]["data_quality_family_status"]["kline_1h"] in ("STALE", "DEGRADED")


def test_optional_field_missing_does_not_fabricate():
    """FakeBinanceClient.get_open_interest falls back to {"openInterest":
    "0"} rather than raising for an unconfigured symbol (tests/conftest.py)
    - a genuine fetch failure is simulated directly so ai_market_context's
    own try/except around the call leaves current_open_interest as None,
    the real MISSING path (not a zero value silently standing in for it)."""
    symbol = "SCGNOOIUSDT"
    client = _client_for_v2(symbol, "LONG")

    def _raise_oi(*_a, **_k):
        raise RuntimeError("simulated OI fetch failure")

    client.get_open_interest = _raise_oi
    raw = _v2_event(symbol, "LONG", "no-oi-evt")
    record = evaluate_candidate(
        raw, identity_adapter.SOURCE_V2_SHADOW, client, context_budget=_fast_context_budget(),
        evaluated_at=FIXED_TS, context_snapshot_timestamp=FIXED_TS, dedupe_path=_fresh_dedupe_path(),
    )
    # oi is not a mandatory family - its absence alone must not flip
    # ai_eligible, and no value is fabricated in its place.
    assert record["diagnostics"]["data_quality_family_status"]["oi"] == "MISSING"
    assert record["final_status"] == "SHADOW_AI_READY"


# ---------------------------------------------------------------------
# Context hash binding
# ---------------------------------------------------------------------
def test_context_hash_mismatch_rejected(monkeypatch):
    import strict_candidate_gate.gate as gate_module
    monkeypatch.setattr(gate_module.amc_schema, "verify_snapshot_hash", lambda snap: False)
    raw, source_hint, kwargs = GOLDEN_BUILDERS["v2_long_clean_pass"]()
    record = evaluate_candidate(raw, source_hint, **kwargs)
    assert record["final_status"] == "REJECT"
    assert "REJECT_CONTEXT_HASH_MISMATCH" in record["hard_vetoes"]
    assert record["post_context"]["status"] == "REJECT"


# ---------------------------------------------------------------------
# Resource budget / routing
# ---------------------------------------------------------------------
def test_resource_exhaustion_returns_deferred_not_crash():
    raw, source_hint, kwargs = GOLDEN_BUILDERS["v2_long_clean_pass"]()
    kwargs = dict(kwargs)
    kwargs["routing_budget"] = RoutingBudget(max_builds=0)
    record = evaluate_candidate(raw, source_hint, **kwargs)
    assert record["final_status"] == "DEFERRED"
    assert "DEFER_RESOURCE_BUDGET" in record["hard_vetoes"]
    assert record["post_context"]["status"] == "NOT_RUN"
    # Deferred candidates must remain eligible for a later run - dedupe
    # must NOT have recorded this candidate as already-gated.
    from strict_candidate_gate import dedupe_store
    assert dedupe_store.has_been_gated("golden-scg-long-evt", kwargs["dedupe_path"]) is False


def test_budget_ordering_is_fifo_deterministic():
    class FakeIdentity:
        def __init__(self, ts, eid):
            self.candidate_timestamp = ts
            self.candidate_event_id = eid

    candidates = [
        FakeIdentity("2026-08-18T12:00:00Z", "c"),
        FakeIdentity("2026-08-18T10:00:00Z", "a"),
        FakeIdentity("2026-08-18T11:00:00Z", "b"),
    ]
    budget = RoutingBudget(max_builds=2)
    admitted, deferred = budget.admit(candidates)
    assert [c.candidate_event_id for c in admitted] == ["a", "b"]
    assert [c.candidate_event_id for c in deferred] == ["c"]


# ---------------------------------------------------------------------
# Failure isolation: never mutate, never crash
# ---------------------------------------------------------------------
def test_gate_failure_does_not_mutate_upstream_candidate():
    symbol = "SCGNOMUTATEUSDT"
    raw = _v2_event(symbol, "LONG", "no-mutate-evt")
    raw_before = copy.deepcopy(raw)
    client = _client_for_v2(symbol, "LONG")
    evaluate_candidate(
        raw, identity_adapter.SOURCE_V2_SHADOW, client, context_budget=_fast_context_budget(),
        evaluated_at=FIXED_TS, context_snapshot_timestamp=FIXED_TS, dedupe_path=_fresh_dedupe_path(),
    )
    assert raw == raw_before


def test_gate_failure_does_not_mutate_context_snapshot():
    from ai_market_context import builder as amc_builder
    symbol = "SCGCTXNOMUTATEUSDT"
    client = _client_for_v2(symbol, "LONG")
    identity = amc_identity.from_v2_event(_v2_event(symbol, "LONG", "ctx-no-mutate-evt"))
    origin_trace = amc_identity.extract_v2_trace(_v2_event(symbol, "LONG", "ctx-no-mutate-evt"))
    snap = amc_builder.build_ai_market_context(identity, origin_trace, client, budget=_fast_context_budget(), snapshot_timestamp=FIXED_TS)
    before = json.dumps(dict(snap), sort_keys=True, default=str)
    post_context_gate.run_post_context_gate(identity, snap, None)
    after = json.dumps(dict(snap), sort_keys=True, default=str)
    assert before == after


def test_internal_error_fails_closed_not_crash(monkeypatch):
    import strict_candidate_gate.gate as gate_module

    def _raiser(*a, **k):
        raise RuntimeError("simulated total failure")

    monkeypatch.setattr(gate_module, "_extract_origin_trace", _raiser)
    raw, source_hint, kwargs = GOLDEN_BUILDERS["v2_long_clean_pass"]()
    record = evaluate_candidate(raw, source_hint, **kwargs)  # must not raise
    assert record["final_status"] == "REJECT"
    assert "REJECT_INTERNAL_ERROR" in record["hard_vetoes"]


# ---------------------------------------------------------------------
# No trading-conclusion fields / no forbidden imports
# ---------------------------------------------------------------------
def test_no_buy_sell_or_trading_action_fields_in_schema():
    raw, source_hint, kwargs = GOLDEN_BUILDERS["v2_long_clean_pass"]()
    record = evaluate_candidate(raw, source_hint, **kwargs)
    serialized = json.dumps(dict(record), default=str).lower()
    for forbidden in ('"buy"', '"sell"', '"confidence"', '"position_size"', '"leverage"', '"stop_loss"', '"take_profit"', '"order_id"'):
        assert forbidden not in serialized, f"forbidden field/value {forbidden} found in gate record"


def test_package_never_imports_llm_or_bingx_or_runner():
    package_dir = REPO_ROOT / "strict_candidate_gate"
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


def test_package_never_modifies_scanner_v2_or_decision_snapshot_source():
    """Import-shape check: strict_candidate_gate may only ever READ from
    scanner_v2/decision_snapshot (config constants, plain dicts) - it must
    never import their scoring/schema/builder internals in a way that
    would let it mutate frozen state."""
    package_dir = REPO_ROOT / "strict_candidate_gate"
    forbidden_modules = ("scanner_v2.shadow", "scanner_v2.scoring", "scanner_v2.gates",
                         "scanner_v2.calibration", "decision_snapshot.builder", "decision_snapshot.schema")
    for py_file in package_dir.glob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            elif isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            for name in names:
                assert name not in forbidden_modules, f"{py_file.name} imports forbidden module {name}"


# ---------------------------------------------------------------------
# Geometry adapter
# ---------------------------------------------------------------------
def test_geometry_adapter_matches_native_v1_geometry():
    raw, source_hint, kwargs = GOLDEN_BUILDERS["v1_long_clean_pass"]()
    identity = amc_identity.from_v1_decision_snapshot(raw)
    geometry, diagnostics = resolve_geometry(identity, raw, context_snapshot={})
    assert diagnostics == []
    assert geometry["rr"] == raw["trade_plan"]["rr"]
    assert geometry["ideal_entry"] == raw["trade_plan"]["proposed_entry"]
    assert geometry["stop_price"] == raw["trade_plan"]["proposed_stop"]
    assert geometry["target_price"] == raw["trade_plan"]["targets"][0]


def test_geometry_not_available_is_non_fatal_for_v2():
    """A V2 candidate whose 1h structure genuinely can't produce feasible
    geometry (e.g. inverted range) gets a non-fatal GEOMETRY_NOT_AVAILABLE
    diagnostic, not a hard REJECT_GEOMETRY - it was never designed to
    carry Deep-Scan-grade geometry."""
    symbol = "SCGNOGEOUSDT"
    client = _client_for_v2(symbol, "LONG")
    client.klines_by_symbol[symbol] = []  # no candles at all -> no structure/ATR
    raw = _v2_event(symbol, "LONG", "no-geo-evt")
    record = evaluate_candidate(
        raw, identity_adapter.SOURCE_V2_SHADOW, client, context_budget=_fast_context_budget(),
        evaluated_at=FIXED_TS, context_snapshot_timestamp=FIXED_TS, dedupe_path=_fresh_dedupe_path(),
    )
    # No klines at all also fails mandatory data_quality, so this
    # legitimately rejects on REJECT_DATA_QUALITY first - the important
    # invariant is that REJECT_GEOMETRY specifically never fires here.
    assert "REJECT_GEOMETRY" not in record["hard_vetoes"]


# ---------------------------------------------------------------------
# V1 / V2 / outcome-engine regression (this milestone touches neither)
# ---------------------------------------------------------------------
def test_v2_freeze_manifest_still_matches_live_source():
    manifest_path = REPO_ROOT / "artifacts" / "stage1_v2_freeze_manifest.json"
    if not manifest_path.exists():
        pytest.skip("freeze manifest not generated yet in this environment")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    from scanner_v2.calibration.freeze import SCANNER_V2_DIR, _file_sha256
    for filename, frozen_hash in manifest["source_hashes"].items():
        live_hash = _file_sha256(SCANNER_V2_DIR / filename)
        assert live_hash == frozen_hash, f"{filename} was modified after the freeze manifest was generated"


def test_outcome_engine_module_still_importable_and_unchanged_behavior():
    from scanner_v2.calibration import outcome_engine
    result = outcome_engine.compute_forward_outcome("2026-08-18T00:00:00Z", 100.0, "LONG", "15m", None)
    assert result["status"] == outcome_engine.STATUS_MISSING


def test_decision_snapshot_module_still_importable_and_unchanged():
    from decision_snapshot import schema as ds_schema
    assert ds_schema.SCHEMA_VERSION  # module still importable, no crash
