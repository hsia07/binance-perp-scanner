"""PRODUCTION_EVENT_STORE_ISOLATION_M1 - Phase 8 adversarial tests (26
required items). No live network calls; no test in this file ever writes
to the real production strict_candidate_gate_seen_ids.jsonl - every test
that needs "the canonical path" monkeypatches
store_guard.CANONICAL_PRODUCTION_GATE_STORE_PATH to a tmp_path first."""

import hashlib
import inspect
import json
import os
import socket
from pathlib import Path

import pytest

from strict_candidate_gate import dedupe_store, identity_adapter, store_guard
from strict_candidate_gate.resource_budget import RoutingBudget
from real_proposer_shadow.gate_context_binding import evaluate_candidate_with_shared_context
from real_proposer_shadow import pipeline as rps_pipeline
from tests.strict_candidate_gate_golden_fixtures import FIXED_TS, _client_for_v2, _fast_context_budget, _v2_event

REPO_ROOT = Path(__file__).parent.parent


def _canonical(monkeypatch, tmp_path, name="gate_seen_ids.jsonl") -> str:
    path = str(tmp_path / name)
    monkeypatch.setattr(store_guard, "CANONICAL_PRODUCTION_GATE_STORE_PATH", path)
    return path


# ---------------------------------------------------------------------
# 1. production runner authorized write PASS
# ---------------------------------------------------------------------
def test_production_runner_authorized_write_pass(monkeypatch, tmp_path):
    path = _canonical(monkeypatch, tmp_path)
    dedupe_store.record_gated(
        "cid-1", "gate-1", FIXED_TS, path,
        source_component="scanner_v2_shadow_step8b",
    )
    assert dedupe_store.has_been_gated("cid-1", path)


# ---------------------------------------------------------------------
# 2. diagnostic -> production gate path DENIED
# ---------------------------------------------------------------------
def test_diagnostic_to_production_path_denied(monkeypatch, tmp_path):
    path = _canonical(monkeypatch, tmp_path)
    with pytest.raises(store_guard.ProductionStoreWriteDenied):
        dedupe_store.record_gated("cid-2", "gate-2", FIXED_TS, path, source_component=None)
    assert not dedupe_store.has_been_gated("cid-2", path)


# ---------------------------------------------------------------------
# 3. test -> production gate path DENIED
# ---------------------------------------------------------------------
def test_test_source_to_production_path_denied(monkeypatch, tmp_path):
    path = _canonical(monkeypatch, tmp_path)
    with pytest.raises(store_guard.ProductionStoreWriteDenied):
        dedupe_store.record_gated("cid-3", "gate-3", FIXED_TS, path, source_component="pytest_test_suite")


# ---------------------------------------------------------------------
# 4. live_verify -> production gate path DENIED
# ---------------------------------------------------------------------
def test_live_verify_to_production_path_denied(monkeypatch, tmp_path):
    path = _canonical(monkeypatch, tmp_path)
    with pytest.raises(store_guard.ProductionStoreWriteDenied):
        dedupe_store.record_gated("cid-4", "gate-4", FIXED_TS, path, source_component="live_verify_strict_candidate_gate")


def test_live_verify_scripts_never_default_to_production_path():
    """Structural: both live-verify scripts must not compute a
    production-resolving dedupe_path by default any more (Phase 3).
    Checks both the old (removed) attribute name and the current
    function-based accessor - TEST_PRODUCTION_STORE_LEAK_FIX_M1 renamed
    DUPLICATE_LOG_PATH to get_duplicate_log_path()."""
    for rel in ("scripts/live_verify_strict_candidate_gate.py", "scripts/live_verify_real_proposer_shadow.py"):
        src = (REPO_ROOT / rel).read_text(encoding="utf-8")
        assert "scg_config.DUPLICATE_LOG_PATH" not in src, f"{rel} still references the removed production-path attribute"
        assert "scg_config.get_duplicate_log_path()" not in src, f"{rel} still references the production path directly"


# ---------------------------------------------------------------------
# 5. replay -> production gate path DENIED
# ---------------------------------------------------------------------
def test_replay_to_production_path_denied(monkeypatch, tmp_path):
    path = _canonical(monkeypatch, tmp_path)
    with pytest.raises(store_guard.ProductionStoreWriteDenied):
        dedupe_store.record_gated("cid-5", "gate-5", FIXED_TS, path, source_component="gate_replay_diagnostic")


# ---------------------------------------------------------------------
# 6. isolated diagnostic store write PASS
# ---------------------------------------------------------------------
def test_isolated_diagnostic_store_write_pass(monkeypatch, tmp_path):
    _canonical(monkeypatch, tmp_path, name="the_real_one.jsonl")
    isolated_path = str(tmp_path / "diagnostic_scratch.jsonl")
    dedupe_store.record_gated("cid-6", "gate-6", FIXED_TS, isolated_path, source_component=None)
    assert dedupe_store.has_been_gated("cid-6", isolated_path)


# ---------------------------------------------------------------------
# 7. isolated duplicate test still works
# ---------------------------------------------------------------------
def test_isolated_duplicate_test_still_works(monkeypatch, tmp_path):
    isolated_path = str(tmp_path / "diagnostic_scratch.jsonl")
    dedupe_store.record_gated("cid-7", "gate-7", FIXED_TS, isolated_path, source_component=None)
    assert dedupe_store.has_been_gated("cid-7", isolated_path)
    assert not dedupe_store.has_been_gated("cid-7-different", isolated_path)


# ---------------------------------------------------------------------
# 8/9/15/16 shared setup: a real, gate-passing V2 candidate exercised
# through evaluate_candidate_with_shared_context in "production mode"
# ---------------------------------------------------------------------
def _run_production_mode(monkeypatch, tmp_path, symbol, event_id, persisted_ids):
    path = _canonical(monkeypatch, tmp_path)
    client = _client_for_v2(symbol, "LONG")
    raw = _v2_event(symbol, "LONG", event_id)
    record, snapshot = evaluate_candidate_with_shared_context(
        raw, identity_adapter.SOURCE_V2_SHADOW, client, evaluated_at=FIXED_TS,
        routing_budget=RoutingBudget(max_builds=5), context_budget=_fast_context_budget(),
        dedupe_path=path, source_component="scanner_v2_shadow_step8b",
        persisted_candidate_event_ids=persisted_ids,
    )
    return record, snapshot, path


# ---------------------------------------------------------------------
# 8. production gate requires existing candidate (persisted -> writes)
# ---------------------------------------------------------------------
def test_production_gate_requires_existing_candidate(monkeypatch, tmp_path):
    event_id = "peis-existing-evt"
    record, snapshot, path = _run_production_mode(
        monkeypatch, tmp_path, "PEISEXISTUSDT", event_id, frozenset({event_id}),
    )
    assert record["final_status"] == "SHADOW_AI_READY"
    assert dedupe_store.has_been_gated(event_id, path)


# ---------------------------------------------------------------------
# 9. missing candidate -> fail closed (gate decision itself unaffected)
# ---------------------------------------------------------------------
def test_missing_candidate_fails_closed_on_persistence_only(monkeypatch, tmp_path):
    event_id = "peis-missing-evt"
    record, snapshot, path = _run_production_mode(
        monkeypatch, tmp_path, "PEISMISSUSDT", event_id, frozenset(),  # nothing persisted this run
    )
    # The candidate's own gate verdict is untouched by the persistence
    # invariant - only whether it gets WRITTEN to the store is affected.
    assert record["final_status"] == "SHADOW_AI_READY"
    assert not dedupe_store.has_been_gated(event_id, path)


# ---------------------------------------------------------------------
# 10. provenance source_component correct
# ---------------------------------------------------------------------
def test_provenance_source_component_correct(monkeypatch, tmp_path):
    path = _canonical(monkeypatch, tmp_path)
    dedupe_store.record_gated("cid-10", "gate-10", FIXED_TS, path, source_component="scanner_v2_shadow_step8b")
    line = json.loads(Path(path).read_text(encoding="utf-8").strip())
    assert line["source_component"] == "scanner_v2_shadow_step8b"


# ---------------------------------------------------------------------
# 11. provenance PID populated
# ---------------------------------------------------------------------
def test_provenance_pid_populated(monkeypatch, tmp_path):
    path = _canonical(monkeypatch, tmp_path)
    dedupe_store.record_gated("cid-11", "gate-11", FIXED_TS, path, source_component="scanner_v2_shadow_step8b")
    line = json.loads(Path(path).read_text(encoding="utf-8").strip())
    assert line["writer_pid"] == os.getpid()


# ---------------------------------------------------------------------
# 12. provenance hostname populated
# ---------------------------------------------------------------------
def test_provenance_hostname_populated(monkeypatch, tmp_path):
    path = _canonical(monkeypatch, tmp_path)
    dedupe_store.record_gated("cid-12", "gate-12", FIXED_TS, path, source_component="scanner_v2_shadow_step8b")
    line = json.loads(Path(path).read_text(encoding="utf-8").strip())
    assert line["hostname"] == socket.gethostname()


# ---------------------------------------------------------------------
# 13. commit populated when available (never fabricated when not)
# ---------------------------------------------------------------------
def test_git_commit_populated_when_available(monkeypatch, tmp_path):
    path = _canonical(monkeypatch, tmp_path)
    monkeypatch.setenv("GITHUB_SHA", "deadbeef1234")
    dedupe_store.record_gated("cid-13a", "gate-13a", FIXED_TS, path, source_component="scanner_v2_shadow_step8b")
    line = json.loads(Path(path).read_text(encoding="utf-8").splitlines()[-1])
    assert line["git_commit"] == "deadbeef1234"


def test_git_commit_null_when_unavailable(monkeypatch, tmp_path):
    path = _canonical(monkeypatch, tmp_path)
    monkeypatch.delenv("GITHUB_SHA", raising=False)
    dedupe_store.record_gated("cid-13b", "gate-13b", FIXED_TS, path, source_component="scanner_v2_shadow_step8b")
    line = json.loads(Path(path).read_text(encoding="utf-8").splitlines()[-1])
    assert line["git_commit"] is None  # never fabricated


# ---------------------------------------------------------------------
# 14. workflow id null-safe
# ---------------------------------------------------------------------
def test_workflow_run_id_null_safe(monkeypatch, tmp_path):
    path = _canonical(monkeypatch, tmp_path)
    monkeypatch.delenv("GITHUB_RUN_ID", raising=False)
    dedupe_store.record_gated("cid-14", "gate-14", FIXED_TS, path, source_component="scanner_v2_shadow_step8b")
    line = json.loads(Path(path).read_text(encoding="utf-8").splitlines()[-1])
    assert line["workflow_run_id"] is None


# ---------------------------------------------------------------------
# 15. provenance does not affect gate decision
# ---------------------------------------------------------------------
def test_provenance_does_not_affect_gate_decision(monkeypatch, tmp_path):
    # Two separate canonical-store subdirectories, one per call, so the
    # first call's own successful persistence can never make the second
    # call see a false REJECT_DUPLICATE - the thing under test here is
    # solely whether the persistence-invariant OUTCOME (persisted vs not)
    # changes the gate's own decision/hash, not cross-call dedupe state.
    event_id = "peis-hash-evt"

    def build(persisted_ids, subdir):
        (tmp_path / subdir).mkdir()
        record, _snapshot, _path = _run_production_mode(
            monkeypatch, tmp_path / subdir, "PEISHASHUSDT", event_id, persisted_ids,
        )
        return record

    record_a = build(frozenset({event_id}), "a")
    record_b = build(frozenset(), "b")  # different persistence outcome
    assert record_a["gate_hash"] == record_b["gate_hash"]
    assert record_a["final_status"] == record_b["final_status"] == "SHADOW_AI_READY"


# ---------------------------------------------------------------------
# 16. event_id unchanged
# ---------------------------------------------------------------------
def test_event_id_unchanged_by_provenance_params(monkeypatch, tmp_path):
    event_id = "peis-id-stable-evt"
    record, _snapshot, _path = _run_production_mode(
        monkeypatch, tmp_path, "PEISIDUSDT", event_id, frozenset({event_id}),
    )
    assert record["candidate_id"] == event_id


# ---------------------------------------------------------------------
# 17. historical JSONL untouched (structural - no write-mode/delete on
# any persistent research store anywhere in this milestone's new code)
# ---------------------------------------------------------------------
def test_no_destructive_writes_to_persistent_stores_in_new_code():
    for rel in ("strict_candidate_gate/store_guard.py", "strict_candidate_gate/dedupe_store.py"):
        src = (REPO_ROOT / rel).read_text(encoding="utf-8")
        assert '"w"' not in src and "'w'" not in src, f"{rel} must never open a persistent store in write(truncate) mode"
        assert "os.remove" not in src and ".unlink(" not in src


# ---------------------------------------------------------------------
# 18. concurrent unauthorized writer denied (order-independent)
# ---------------------------------------------------------------------
def test_concurrent_unauthorized_writer_denied(monkeypatch, tmp_path):
    path = _canonical(monkeypatch, tmp_path)
    dedupe_store.record_gated("cid-18a", "gate-18a", FIXED_TS, path, source_component="scanner_v2_shadow_step8b")
    with pytest.raises(store_guard.ProductionStoreWriteDenied):
        dedupe_store.record_gated("cid-18b", "gate-18b", FIXED_TS, path, source_component="some_other_process")
    # the authorized write from before is untouched by the denied attempt
    assert dedupe_store.has_been_gated("cid-18a", path)
    assert not dedupe_store.has_been_gated("cid-18b", path)


# ---------------------------------------------------------------------
# 19. symlink cannot bypass path guard
# ---------------------------------------------------------------------
def test_symlink_cannot_bypass_path_guard(monkeypatch, tmp_path):
    real_target = tmp_path / "real_canonical.jsonl"
    real_target.touch()
    monkeypatch.setattr(store_guard, "CANONICAL_PRODUCTION_GATE_STORE_PATH", str(real_target))
    link_path = tmp_path / "link_to_canonical.jsonl"
    try:
        os.symlink(str(real_target), str(link_path))
    except (OSError, NotImplementedError):
        pytest.skip("symlink creation not permitted in this environment")
    with pytest.raises(store_guard.ProductionStoreWriteDenied):
        dedupe_store.record_gated("cid-19", "gate-19", FIXED_TS, str(link_path), source_component=None)


# ---------------------------------------------------------------------
# 20. relative path cannot bypass guard
# ---------------------------------------------------------------------
def test_relative_path_cannot_bypass_guard(monkeypatch, tmp_path):
    real_target = tmp_path / "canonical.jsonl"
    monkeypatch.setattr(store_guard, "CANONICAL_PRODUCTION_GATE_STORE_PATH", str(real_target))
    old_cwd = os.getcwd()
    os.chdir(str(tmp_path))
    try:
        with pytest.raises(store_guard.ProductionStoreWriteDenied):
            dedupe_store.record_gated("cid-20", "gate-20", FIXED_TS, "./canonical.jsonl", source_component=None)
    finally:
        os.chdir(old_cwd)


# ---------------------------------------------------------------------
# 21. path normalization (redundant segments) cannot bypass guard
# ---------------------------------------------------------------------
def test_path_normalization_cannot_bypass_guard(monkeypatch, tmp_path):
    real_target = tmp_path / "sub" / "canonical.jsonl"
    real_target.parent.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(store_guard, "CANONICAL_PRODUCTION_GATE_STORE_PATH", str(real_target))
    noisy_path = str(tmp_path / "sub" / ".." / "sub" / "canonical.jsonl")
    with pytest.raises(store_guard.ProductionStoreWriteDenied):
        dedupe_store.record_gated("cid-21", "gate-21", FIXED_TS, noisy_path, source_component=None)


# ---------------------------------------------------------------------
# 22. fixture isolation (existing golden-fixture path never resolves to
# the real production store)
# ---------------------------------------------------------------------
def test_fixture_isolation_never_touches_real_production_path():
    from tests.strict_candidate_gate_golden_fixtures import _fresh_dedupe_path
    fresh = _fresh_dedupe_path()
    assert os.path.realpath(fresh) != os.path.realpath(store_guard.CANONICAL_PRODUCTION_GATE_STORE_PATH)


# ---------------------------------------------------------------------
# 23. manifest files never referenced by the new isolation code
# ---------------------------------------------------------------------
def test_new_isolation_code_never_touches_manifests():
    # pipeline.py's own pre-existing verify_manifest_unchanged() call
    # (from REAL_PROPOSER_SHADOW_M1, unrelated to this milestone) is
    # deliberately excluded - this checks the files this milestone
    # actually added/materially touched for store isolation.
    for rel in (
        "strict_candidate_gate/store_guard.py", "strict_candidate_gate/dedupe_store.py",
        "real_proposer_shadow/gate_context_binding.py",
    ):
        src = (REPO_ROOT / rel).read_text(encoding="utf-8")
        for forbidden in ("freeze_manifest", "experiment_manifest", "verify_manifest_unchanged"):
            assert forbidden not in src, f"{rel} unexpectedly references {forbidden}"


# ---------------------------------------------------------------------
# 24. V2 semantics unchanged
# ---------------------------------------------------------------------
def test_v2_shadow_scoring_unchanged():
    # Pinned at this milestone's Phase 0 freeze - scanner_v2/shadow.py was
    # never opened for edit this milestone.
    actual = hashlib.sha256((REPO_ROOT / "scanner_v2" / "shadow.py").read_bytes()).hexdigest()
    assert actual == "45ea23daceb585f9e5851cce7d262e0a6ce0865aeb83e3458a406cabe134e6c8"


# ---------------------------------------------------------------------
# 25. geometry unchanged
# ---------------------------------------------------------------------
def test_geometry_files_unchanged():
    hashes = {
        "strict_candidate_gate/geometry_adapter.py": "b0e1012eab14a51532781c94b02ae10d00fd4ed6237d3f9ec4c934c88e948732",
        "scanner/trade_geometry.py": "1eca710f33a7db4d47118dcfbadfb7d36b9c1c1c4b4ee3dccbe9abf8522f52a6",
        "strict_candidate_gate/setup_aware_geometry.py": "779333b8bcf1fd450f6f8eb0ac474258aa8f5f3a0926f85df67a05b81732b2e0",
    }
    for rel_path, expected in hashes.items():
        actual = hashlib.sha256((REPO_ROOT / rel_path).read_bytes()).hexdigest()
        assert actual == expected, f"{rel_path} changed unexpectedly"


# ---------------------------------------------------------------------
# 26. execution eligibility false (unchanged)
# ---------------------------------------------------------------------
def test_execution_eligibility_still_hardcoded_false():
    from real_proposer_shadow import safety
    result = safety.enforce_shadow_only({"final_status": "DECISION_PASS"})
    assert result["is_execution_eligible"] is False
    src = inspect.getsource(safety.enforce_shadow_only)
    assert '"is_execution_eligible": False' in src or "'is_execution_eligible': False" in src
