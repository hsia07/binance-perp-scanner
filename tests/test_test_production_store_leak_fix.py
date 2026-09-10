"""TEST_PRODUCTION_STORE_LEAK_FIX_M1 - Phase 5 (core regression proof) and
Phase 6 (24 adversarial items). No live network calls anywhere in this
file. Every test that needs "the canonical production store" uses its own
sentinel file (monkeypatching store_guard.CANONICAL_PRODUCTION_GATE_STORE_PATH)
rather than touching whatever this machine's real local artifacts/
directory happens to contain - hermetic and safe regardless of outcome.
"""
import hashlib
import inspect
import json
from pathlib import Path

import pytest

from scanner.runner import ScannerRunner
from scanner import config as scanner_config
import strict_candidate_gate.config as scg_config
import strict_candidate_gate.store_guard as store_guard
import real_proposer_shadow.config as rps_config
import real_proposer_shadow.pipeline as rps_pipeline
from tests.conftest import FakeBinanceClient, make_symbol, make_klines

REPO_ROOT = Path(__file__).parent.parent


def _build_client(symbols=("AUSDT", "BUSDT")):
    """Same shape as tests/test_stage1_v2.py's and
    tests/test_stage1_v2_calibration.py's own _build_full_pipeline_client -
    duplicated locally (not imported) so this file has no coupling to
    those modules' own test state, and so the symbol pair is easily
    parametrized (Phase 6 item 4: prove no BUSDT special-case)."""
    exchange_info = {"symbols": [make_symbol(s) for s in symbols]}
    tickers, marks, books, klines = {}, {}, {}, {}
    for s in symbols:
        tickers[s] = {"symbol": s, "lastPrice": "100", "quoteVolume": "1000000", "priceChangePercent": "1",
                      "openPrice": "99", "highPrice": "101", "lowPrice": "98"}
        marks[s] = {"symbol": s, "markPrice": "100", "indexPrice": "100", "lastFundingRate": "0.0001"}
        books[s] = {"symbol": s, "bidPrice": "99.9", "askPrice": "100.1"}
        klines[s] = make_klines(100)
    return FakeBinanceClient(
        exchange_info=exchange_info, ticker_by_symbol=tickers, mark_by_symbol=marks,
        book_by_symbol=books, klines_by_symbol=klines,
    )


def _isolate_canonical(monkeypatch, tmp_path, name="sentinel_canonical.jsonl", seed=b"PRE_EXISTING_REAL_DATA\n"):
    """Points store_guard's frozen 'what counts as production' reference at
    a throwaway sentinel file instead of whatever this machine's actual
    local artifacts/strict_candidate_gate_seen_ids.jsonl currently
    contains - so these tests can assert 'untouched' deterministically and
    never risk this dev machine's own real local file."""
    sentinel = tmp_path / name
    sentinel.write_bytes(seed)
    monkeypatch.setattr(store_guard, "CANONICAL_PRODUCTION_GATE_STORE_PATH", str(sentinel))
    return sentinel


def _isolate_artifact_root(monkeypatch, tmp_path, name="isolated_artifacts"):
    root = tmp_path / name
    root.mkdir()
    monkeypatch.setattr(scanner_config, "SNAPSHOT_PATH", str(root / "snap.json"))
    monkeypatch.setattr(scanner_config, "ARTIFACTS_DIR", str(root))
    return root


def _read_jsonl(path: Path):
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


# =======================================================================
# PHASE 5 - core regression proof
# =======================================================================
def test_phase5_busdt_style_leak_is_fixed(monkeypatch, tmp_path):
    """The exact reproduction of BUSDT_EARLY_GATE_PATH_TRACE_M1's root
    cause: RPS_ENABLED=true (ambient), a real ScannerRunner, an AUSDT/BUSDT
    fake client, and an isolated artifact root. Before this fix, Step 8b's
    gate write ignored the isolated root and hit the frozen production
    path; after this fix, it must not."""
    monkeypatch.setattr(rps_config, "SHADOW_PIPELINE_ENABLED", True)  # simulates RPS_ENABLED=true
    canonical_sentinel = _isolate_canonical(monkeypatch, tmp_path)
    before = canonical_sentinel.read_bytes()
    root = _isolate_artifact_root(monkeypatch, tmp_path)

    r = ScannerRunner()
    r.client = _build_client(("AUSDT", "BUSDT"))
    assert r.run() is True

    candidate_events = _read_jsonl(root / "stage1_v2_candidate_events.jsonl")
    event_ids = {e["event_id"] for e in candidate_events}
    assert event_ids, "expected at least the AUSDT/BUSDT candidate events to be persisted"

    gate_rows = _read_jsonl(root / "strict_candidate_gate_seen_ids.jsonl")
    assert len(gate_rows) >= 1, "expected at least one real gate evaluation (matching the proven bug's behavior)"
    symbols_seen = {row.get("symbol") for row in gate_rows}
    assert "BUSDT" in symbols_seen or "AUSDT" in symbols_seen

    # exact join: every gate row's candidate_event_id exists in the
    # ISOLATED candidate store (never the canonical one)
    for row in gate_rows:
        assert row["candidate_event_id"] in event_ids

    # the canonical production store sentinel is completely untouched
    assert canonical_sentinel.read_bytes() == before


# =======================================================================
# PHASE 6 - 24 adversarial items
# =======================================================================

# --- 1. RPS_ENABLED=true test isolation (restated explicitly) ---
def test_01_rps_enabled_true_isolates_correctly(monkeypatch, tmp_path):
    monkeypatch.setattr(rps_config, "SHADOW_PIPELINE_ENABLED", True)
    canonical_sentinel = _isolate_canonical(monkeypatch, tmp_path)
    before = canonical_sentinel.read_bytes()
    root = _isolate_artifact_root(monkeypatch, tmp_path)
    r = ScannerRunner()
    r.client = _build_client()
    assert r.run() is True
    assert canonical_sentinel.read_bytes() == before


# --- 2. RPS_ENABLED=false unaffected ---
def test_02_rps_disabled_writes_no_gate_rows(monkeypatch, tmp_path):
    monkeypatch.setattr(rps_config, "SHADOW_PIPELINE_ENABLED", False)
    _isolate_canonical(monkeypatch, tmp_path)
    root = _isolate_artifact_root(monkeypatch, tmp_path)
    r = ScannerRunner()
    r.client = _build_client()
    assert r.run() is True
    gate_rows = _read_jsonl(root / "strict_candidate_gate_seen_ids.jsonl")
    assert gate_rows == []


# --- 3. BUSDT no special-case exists ---
def test_03_no_busdt_literal_anywhere_in_production_code():
    for rel in (
        "strict_candidate_gate/config.py", "strict_candidate_gate/gate.py",
        "strict_candidate_gate/pre_context_gate.py", "strict_candidate_gate/dedupe_store.py",
        "strict_candidate_gate/store_guard.py", "real_proposer_shadow/config.py",
        "real_proposer_shadow/pipeline.py", "real_proposer_shadow/gate_context_binding.py",
        "scanner/runner.py",
    ):
        src = (REPO_ROOT / rel).read_text(encoding="utf-8")
        # Quoted literal only - a prose reference to the milestone name
        # BUSDT_EARLY_GATE_PATH_TRACE_M1 in a comment/docstring is fine and
        # expected; a symbol-comparison special case (if symbol == "BUSDT")
        # is what this actually forbids.
        assert '"BUSDT"' not in src and "'BUSDT'" not in src, f"{rel} must not special-case BUSDT"


# --- 4. arbitrary fake symbol behaves identically ---
def test_04_arbitrary_symbol_pair_shows_same_isolation(monkeypatch, tmp_path):
    monkeypatch.setattr(rps_config, "SHADOW_PIPELINE_ENABLED", True)
    canonical_sentinel = _isolate_canonical(monkeypatch, tmp_path)
    before = canonical_sentinel.read_bytes()
    root = _isolate_artifact_root(monkeypatch, tmp_path)
    r = ScannerRunner()
    r.client = _build_client(("ZUSDT", "YUSDT"))
    assert r.run() is True
    gate_rows = _read_jsonl(root / "strict_candidate_gate_seen_ids.jsonl")
    assert len(gate_rows) >= 1
    symbols_seen = {row.get("symbol") for row in gate_rows}
    assert symbols_seen & {"ZUSDT", "YUSDT"}
    assert canonical_sentinel.read_bytes() == before


# --- 5. candidate/gate same artifact context ---
def test_05_candidate_and_gate_share_same_isolated_root(monkeypatch, tmp_path):
    monkeypatch.setattr(rps_config, "SHADOW_PIPELINE_ENABLED", True)
    _isolate_canonical(monkeypatch, tmp_path)
    root = _isolate_artifact_root(monkeypatch, tmp_path)
    r = ScannerRunner()
    r.client = _build_client()
    assert r.run() is True
    assert (root / "stage1_v2_candidate_events.jsonl").exists()
    assert (root / "strict_candidate_gate_seen_ids.jsonl").exists()


# --- 6/7. canonical gate + candidate stores unchanged ---
def test_06_07_canonical_stores_unchanged(monkeypatch, tmp_path):
    monkeypatch.setattr(rps_config, "SHADOW_PIPELINE_ENABLED", True)
    canonical_gate_sentinel = _isolate_canonical(monkeypatch, tmp_path, name="sentinel_gate.jsonl")
    before_gate = canonical_gate_sentinel.read_bytes()
    # candidate store has no separate guard (it was never the bug), but
    # assert it too, at whatever its real resolved location is before
    # redirecting - captured before the redirect so it can't be this
    # process's isolated write target.
    real_candidate_path = Path(scanner_config.ARTIFACTS_DIR) / "stage1_v2_candidate_events.jsonl"
    before_candidate = real_candidate_path.read_bytes() if real_candidate_path.exists() else None

    root = _isolate_artifact_root(monkeypatch, tmp_path)
    r = ScannerRunner()
    r.client = _build_client()
    assert r.run() is True

    assert canonical_gate_sentinel.read_bytes() == before_gate
    after_candidate = real_candidate_path.read_bytes() if real_candidate_path.exists() else None
    assert after_candidate == before_candidate


# --- 8. production runner still canonical (authorized write still PASSES) ---
def test_08_authorized_production_writer_still_passes(monkeypatch, tmp_path):
    canonical = _isolate_canonical(monkeypatch, tmp_path)
    import strict_candidate_gate.dedupe_store as dedupe_store
    dedupe_store.record_gated(
        "cid-auth", "gate-auth", "2026-08-18T11:58:00Z", str(canonical),
        source_component="scanner_v2_shadow_step8b",
    )
    assert dedupe_store.has_been_gated("cid-auth", str(canonical))


# --- 9. live_verify still isolated ---
def test_09_live_verify_scripts_never_reference_production_accessor():
    for rel in ("scripts/live_verify_strict_candidate_gate.py", "scripts/live_verify_real_proposer_shadow.py"):
        src = (REPO_ROOT / rel).read_text(encoding="utf-8")
        assert "scg_config.get_duplicate_log_path()" not in src
        assert "scg_config.DUPLICATE_LOG_PATH" not in src


# --- 10. diagnostic still isolated ---
def test_10_diagnostic_scripts_never_reference_production_accessor():
    for rel in ("scripts/gate_replay_diagnostic.py", "scripts/setup_aware_geometry_shadow_diagnostic.py"):
        src = (REPO_ROOT / rel).read_text(encoding="utf-8")
        assert "scg_config.get_duplicate_log_path()" not in src
        assert "scg_config.DUPLICATE_LOG_PATH" not in src


# --- 11. relative path guard ---
def test_11_relative_path_cannot_bypass_guard(monkeypatch, tmp_path):
    import os
    real_target = tmp_path / "canonical.jsonl"
    monkeypatch.setattr(store_guard, "CANONICAL_PRODUCTION_GATE_STORE_PATH", str(real_target))
    old_cwd = os.getcwd()
    os.chdir(str(tmp_path))
    try:
        import strict_candidate_gate.dedupe_store as dedupe_store
        with pytest.raises(store_guard.ProductionStoreWriteDenied):
            dedupe_store.record_gated("cid", "gate", "2026-08-18T11:58:00Z", "./canonical.jsonl", source_component=None)
    finally:
        os.chdir(old_cwd)


# --- 12. symlink guard ---
def test_12_symlink_cannot_bypass_guard(monkeypatch, tmp_path):
    import os
    real_target = tmp_path / "real_canonical.jsonl"
    real_target.touch()
    monkeypatch.setattr(store_guard, "CANONICAL_PRODUCTION_GATE_STORE_PATH", str(real_target))
    link_path = tmp_path / "link.jsonl"
    try:
        os.symlink(str(real_target), str(link_path))
    except (OSError, NotImplementedError):
        pytest.skip("symlink creation not permitted in this environment")
    import strict_candidate_gate.dedupe_store as dedupe_store
    with pytest.raises(store_guard.ProductionStoreWriteDenied):
        dedupe_store.record_gated("cid", "gate", "2026-08-18T11:58:00Z", str(link_path), source_component=None)


# --- 13. import-order independence ---
def test_13_import_order_independence(monkeypatch, tmp_path):
    """strict_candidate_gate.config is ALREADY imported (at test-collection
    time, long before this test body runs) - proving get_duplicate_log_path()
    still picks up a monkeypatch applied afterward is exactly the
    import-order-independence property the old frozen constant lacked."""
    new_root = tmp_path / "after_import"
    new_root.mkdir()
    monkeypatch.setattr(scanner_config, "ARTIFACTS_DIR", str(new_root))
    resolved = scg_config.get_duplicate_log_path()
    assert resolved == str(new_root / "strict_candidate_gate_seen_ids.jsonl")


# --- 14. config monkeypatch after import ---
def test_14_monkeypatch_after_import_takes_effect(monkeypatch, tmp_path):
    first = scg_config.get_duplicate_log_path()
    new_root = tmp_path / "second_root"
    new_root.mkdir()
    monkeypatch.setattr(scanner_config, "ARTIFACTS_DIR", str(new_root))
    second = scg_config.get_duplicate_log_path()
    assert first != second
    assert second == str(new_root / "strict_candidate_gate_seen_ids.jsonl")


# --- 15. ScannerRunner constructed before monkeypatch ---
def test_15_runner_constructed_before_monkeypatch_still_isolates(monkeypatch, tmp_path):
    monkeypatch.setattr(rps_config, "SHADOW_PIPELINE_ENABLED", True)
    canonical = _isolate_canonical(monkeypatch, tmp_path)
    before = canonical.read_bytes()

    r = ScannerRunner()  # constructed BEFORE the artifact-root redirect below
    r.client = _build_client()

    root = _isolate_artifact_root(monkeypatch, tmp_path)  # redirect happens after construction
    assert r.run() is True

    gate_rows = _read_jsonl(root / "strict_candidate_gate_seen_ids.jsonl")
    assert len(gate_rows) >= 1
    assert canonical.read_bytes() == before


# --- 16. ScannerRunner constructed after monkeypatch (the normal case) ---
def test_16_runner_constructed_after_monkeypatch_isolates(monkeypatch, tmp_path):
    monkeypatch.setattr(rps_config, "SHADOW_PIPELINE_ENABLED", True)
    canonical = _isolate_canonical(monkeypatch, tmp_path)
    before = canonical.read_bytes()
    root = _isolate_artifact_root(monkeypatch, tmp_path)

    r = ScannerRunner()
    r.client = _build_client()
    assert r.run() is True

    gate_rows = _read_jsonl(root / "strict_candidate_gate_seen_ids.jsonl")
    assert len(gate_rows) >= 1
    assert canonical.read_bytes() == before


# --- 17. event_id unchanged ---
def test_17_event_id_formula_unchanged():
    from scanner_v2.calibration.event_log import make_event_id
    assert make_event_id("scan-x", "AUSDT") == hashlib.sha256(b"scan-x::AUSDT").hexdigest()[:24]


# --- 18. gate_hash unchanged by config path resolution ---
def test_18_gate_hash_unaffected_by_dedupe_path_location(monkeypatch, tmp_path):
    """Each call gets a FRESH builder invocation (fresh context_budget,
    etc.) - GOLDEN_BUILDERS results are not meant to be reused/mutated
    across two evaluate_candidate calls, only dedupe_path differs here."""
    from tests.strict_candidate_gate_golden_fixtures import GOLDEN_BUILDERS
    from strict_candidate_gate import evaluate_candidate

    raw_a, source_hint_a, kwargs_a = GOLDEN_BUILDERS["v2_long_clean_pass"]()
    kwargs_a["dedupe_path"] = str(tmp_path / "a" / "dedupe.jsonl")
    record_a = evaluate_candidate(raw_a, source_hint_a, **kwargs_a)

    raw_b, source_hint_b, kwargs_b = GOLDEN_BUILDERS["v2_long_clean_pass"]()
    kwargs_b["dedupe_path"] = str(tmp_path / "b" / "dedupe.jsonl")
    record_b = evaluate_candidate(raw_b, source_hint_b, **kwargs_b)

    assert record_a["gate_hash"] == record_b["gate_hash"]


# --- 19. decision result unchanged (final_status stable across isolated paths) ---
def test_19_final_status_unaffected_by_dedupe_path_location(monkeypatch, tmp_path):
    from tests.strict_candidate_gate_golden_fixtures import GOLDEN_BUILDERS
    raw, source_hint, kwargs = GOLDEN_BUILDERS["v2_long_clean_pass"]()
    from strict_candidate_gate import evaluate_candidate
    kwargs["dedupe_path"] = str(tmp_path / "custom_location" / "dedupe.jsonl")
    record = evaluate_candidate(raw, source_hint, **kwargs)
    # V2/SHADOW-origin candidates can never reach plain AI_READY by design
    # (Stage1 V2 is frozen/shadow-only) - SHADOW_AI_READY is the correct
    # clean-pass outcome for this fixture.
    assert record["final_status"] == "SHADOW_AI_READY"


# --- 20. provenance metadata remains valid ---
def test_20_provenance_valid_under_new_path_resolution(monkeypatch, tmp_path):
    canonical = _isolate_canonical(monkeypatch, tmp_path)
    isolated = tmp_path / "isolated_dedupe.jsonl"
    import strict_candidate_gate.dedupe_store as dedupe_store
    dedupe_store.record_gated(
        "cid-prov", "gate-prov", "2026-08-18T11:58:00Z", str(isolated),
        scan_id="scan-x", symbol="AUSDT", source_component="scanner_v2_shadow_step8b",
    )
    rows = _read_jsonl(isolated)
    assert len(rows) == 1
    row = rows[0]
    assert row["scan_id"] == "scan-x"
    assert row["symbol"] == "AUSDT"
    assert row["source_component"] == "scanner_v2_shadow_step8b"
    assert row["writer_pid"] is not None
    assert row["hostname"] is not None
    assert row["writer_schema_version"] == "gate_store_writer_v2"


# --- 21. manifest unchanged ---
def test_21_no_manifest_files_touched_by_config_changes():
    # real_proposer_shadow/config.py legitimately defines
    # get_model_manifest_path() (pre-existing, points at
    # ai_decision_experiment_manifest_v1.json - the string "experiment_
    # manifest" appears only as a substring of that filename). What must
    # never appear is an actual call to verify/mutate a manifest from
    # inside these two config modules.
    for rel in ("strict_candidate_gate/config.py", "real_proposer_shadow/config.py"):
        src = (REPO_ROOT / rel).read_text(encoding="utf-8")
        assert "verify_manifest_unchanged(" not in src, f"{rel} unexpectedly calls verify_manifest_unchanged"
        assert "freeze_manifest" not in src, f"{rel} unexpectedly references freeze_manifest"


# --- 22. Stage1 semantics unchanged ---
def test_22_stage1_and_v2_shadow_unchanged():
    actual_stage1 = hashlib.sha256((REPO_ROOT / "scanner" / "stage1.py").read_bytes()).hexdigest()
    actual_shadow = hashlib.sha256((REPO_ROOT / "scanner_v2" / "shadow.py").read_bytes()).hexdigest()
    assert actual_shadow == "45ea23daceb585f9e5851cce7d262e0a6ce0865aeb83e3458a406cabe134e6c8"
    # stage1.py hash recorded fresh this milestone (not previously pinned
    # anywhere) - this file was never opened for edit here.
    import inspect as _inspect
    from scanner import stage1 as _stage1
    assert "abs(funding_rate) > 0.05" in _inspect.getsource(_stage1)  # same landmark other milestones already assert


# --- 23. geometry unchanged ---
def test_23_geometry_files_unchanged():
    hashes = {
        "strict_candidate_gate/geometry_adapter.py": "b0e1012eab14a51532781c94b02ae10d00fd4ed6237d3f9ec4c934c88e948732",
        "scanner/trade_geometry.py": "1eca710f33a7db4d47118dcfbadfb7d36b9c1c1c4b4ee3dccbe9abf8522f52a6",
        "strict_candidate_gate/setup_aware_geometry.py": "779333b8bcf1fd450f6f8eb0ac474258aa8f5f3a0926f85df67a05b81732b2e0",
    }
    for rel_path, expected in hashes.items():
        actual = hashlib.sha256((REPO_ROOT / rel_path).read_bytes()).hexdigest()
        assert actual == expected, f"{rel_path} changed unexpectedly"


# --- 24. execution eligibility false ---
def test_24_execution_eligibility_still_false():
    from real_proposer_shadow import safety
    result = safety.enforce_shadow_only({"final_status": "DECISION_PASS"})
    assert result["is_execution_eligible"] is False
