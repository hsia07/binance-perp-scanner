"""Tests for the M1A FrozenDecisionSnapshotV1 pipeline (STEP 7).

All fixtures are hand-built dicts matching the exact shapes produced by
scanner/stage1.py, scanner/deep_scan.py, scanner/decision_gate.py, and
scanner/runner.py's _build_candidates - no live scan or network call is
made anywhere in this file (see test_no_binance_refetch for a static
guarantee of that).
"""

import ast
import copy
import glob
import json
import math
import os
from pathlib import Path

import pytest

from decision_snapshot import builder, candidate_selector, errors, schema

REPO_ROOT = Path(__file__).parent.parent


def make_indicators_1h(atr=10.0, support=100.0, resistance=115.0, current=100.0, rsi=65.0, rvol=1.2):
    return {
        "timeframe": "1h", "ema_12": 105.0, "ema_26": 100.0, "rsi": rsi, "atr": atr,
        "rvol": rvol, "highest_20": resistance, "lowest_20": support,
        "current_price": current, "price_from_high": -1.0,
    }


def make_geometry(rr=2.0, price_distance_atr=0.5, entry=100.0, stop=90.0, target=115.0):
    return {
        "reference_price": 100.0, "ideal_entry": entry, "stop_price": stop,
        "target_price": target, "atr": 10.0, "risk_distance": abs(entry - stop),
        "reward_distance": abs(target - entry), "rr": rr, "price_distance_atr": price_distance_atr,
    }


def make_candidate(symbol, decision="LONG", score=70, with_geometry=True, deep_scan_status="DEEP_SCAN_COMPLETE"):
    stage1 = {
        "symbol": symbol, "stage1_status": "STAGE1_TRIGGER", "last_price": 100.0,
        "mark_price": 100.0, "index_price": 100.0, "price_change_24h": 6.0,
        "volume_24h": 2_000_000.0, "bid": 99.9, "ask": 100.1, "spread": 0.2,
        "spread_bps": 20.0, "funding_rate": 0.0002,
    }
    deep_scan = {
        "symbol": symbol, "deep_scan_status": deep_scan_status,
        "indicators_5m": make_indicators_1h(), "indicators_15m": make_indicators_1h(),
        "indicators_1h": make_indicators_1h(),
        "avg_funding": 0.0001, "open_interest": 500000.0,
        "bid_depth": 1000.0, "ask_depth": 900.0,
        "klines_5m_count": 288, "klines_15m_count": 96, "klines_1h_count": 24,
    }
    decision_block = {
        "symbol": symbol, "decision": decision, "score": score,
        "setup_quality": "HIGH", "entry_quality": "GOOD",
        "reasons": ["1H trend: BULLISH", "RSI: 65.0"], "model_score": score,
    }
    if decision in ("LONG", "SHORT") and with_geometry:
        decision_block["geometry"] = make_geometry()

    return {
        "symbol": symbol, "contract_type": "PERPETUAL",
        "stage1": stage1, "deep_scan": deep_scan, "decision": decision_block,
    }


def make_artifact(candidates=None, scan_id="2026-08-18T00:00:00Z", all_fresh=True):
    return {
        "scan_id": scan_id,
        "started_at": "2026-08-18T00:00:00Z",
        "completed_at": "2026-08-18T00:03:00Z",
        "scan_status": "COMPLETE",
        "universe": {"valid_perpetual_count": len(candidates or [])},
        "reconciliation": {},
        "stage1": {},
        "deep_scan": {},
        "decisions": {},
        "audit": {"all_fresh": all_fresh, "max_data_age_seconds": 5, "scan_status": "COMPLETE"},
        "roster": [],
        "candidates": candidates or [],
    }


def write_artifact(tmp_path, artifact, name="snapshot.json"):
    path = tmp_path / name
    path.write_text(json.dumps(artifact, indent=2), encoding="utf-8")
    return str(path)


# ---------------------------------------------------------------------
# 2. same artifact -> same candidate ranking
# ---------------------------------------------------------------------
def test_same_artifact_same_candidate_ranking():
    artifact = make_artifact([
        make_candidate("BUSDT", "LONG", score=61),
        make_candidate("AUSDT", "LONG", score=80),
        make_candidate("CUSDT", "SHORT", score=20),
        make_candidate("DUSDT", "SHORT", score=10),
    ])
    ranking1 = [c["symbol"] for c in candidate_selector.select(artifact)]
    ranking2 = [c["symbol"] for c in candidate_selector.select(artifact)]
    assert ranking1 == ranking2
    # LONG ranks by score descending, SHORT by score ascending
    assert ranking1 == ["AUSDT", "BUSDT", "DUSDT", "CUSDT"]


# ---------------------------------------------------------------------
# 16. tie-breaking deterministic
# ---------------------------------------------------------------------
def test_tie_breaking_deterministic_by_symbol():
    artifact = make_artifact([
        make_candidate("ZUSDT", "LONG", score=70),
        make_candidate("AUSDT", "LONG", score=70),
        make_candidate("MUSDT", "LONG", score=70),
    ])
    ranking = [c["symbol"] for c in candidate_selector.select(artifact)]
    assert ranking == ["AUSDT", "MUSDT", "ZUSDT"]


# ---------------------------------------------------------------------
# 15. candidate cap deterministic
# ---------------------------------------------------------------------
def test_candidate_cap_deterministic_and_proportional():
    artifact = make_artifact(
        [make_candidate(f"L{i}USDT", "LONG", score=100 - i) for i in range(6)]
        + [make_candidate(f"S{i}USDT", "SHORT", score=i) for i in range(2)]
    )
    selected = candidate_selector.select(artifact, candidate_cap=4)
    assert len(selected) == 4
    longs = [c for c in selected if c["decision"]["decision"] == "LONG"]
    shorts = [c for c in selected if c["decision"]["decision"] == "SHORT"]
    # 6 LONG : 2 SHORT pool, cap 4 -> proportional split 3:1
    assert len(longs) == 3
    assert len(shorts) == 1
    # repeat -> identical result
    selected2 = candidate_selector.select(artifact, candidate_cap=4)
    assert [c["symbol"] for c in selected] == [c["symbol"] for c in selected2]


def test_candidate_cap_never_exceeds_pool():
    artifact = make_artifact([make_candidate("AUSDT", "LONG", score=70)])
    selected = candidate_selector.select(artifact, candidate_cap=50)
    assert len(selected) == 1


# ---------------------------------------------------------------------
# 7. WATCH rejected / 8. VETO rejected
# ---------------------------------------------------------------------
def test_watch_never_eligible():
    artifact = make_artifact([make_candidate("AUSDT", "WATCH", score=50, with_geometry=False)])
    selected = candidate_selector.select(artifact)
    assert selected == []


def test_veto_never_eligible():
    c = make_candidate("AUSDT", "VETO", score=70, with_geometry=False)
    c["decision"] = {"symbol": "AUSDT", "decision": "VETO", "veto_reason": "N7"}
    artifact = make_artifact([c])
    assert candidate_selector.select(artifact) == []


def test_watch_rejected_by_schema_builder_directly():
    artifact = make_artifact([])
    candidate = make_candidate("AUSDT", "WATCH", score=50, with_geometry=False)
    with pytest.raises(errors.DecisionSnapshotRejected) as exc:
        schema.build_frozen_snapshot(artifact, candidate, "deadbeef", "x.json")
    assert exc.value.reason_code == errors.INVALID_CANDIDATE_STATE


# ---------------------------------------------------------------------
# 3. same candidate -> same canonical snapshot hash
# ---------------------------------------------------------------------
def test_same_candidate_same_hash():
    artifact = make_artifact([])
    candidate = make_candidate("AUSDT", "LONG", score=70)
    snap1 = schema.build_frozen_snapshot(artifact, candidate, "abc123", "x.json", generated_at="2026-01-01T00:00:00Z")
    snap2 = schema.build_frozen_snapshot(artifact, candidate, "abc123", "x.json", generated_at="2026-06-06T00:00:00Z")
    assert snap1["snapshot_sha256"] == snap2["snapshot_sha256"]
    assert snap1["snapshot_id"] == snap2["snapshot_id"]


# ---------------------------------------------------------------------
# 4. mutation changes hash
# ---------------------------------------------------------------------
def test_mutation_changes_hash():
    artifact = make_artifact([])
    candidate = make_candidate("AUSDT", "LONG", score=70)
    snap1 = schema.build_frozen_snapshot(artifact, candidate, "abc123", "x.json")

    mutated_candidate = copy.deepcopy(candidate)
    mutated_candidate["decision"]["score"] = 71
    snap2 = schema.build_frozen_snapshot(artifact, mutated_candidate, "abc123", "x.json")

    assert snap1["snapshot_sha256"] != snap2["snapshot_sha256"]


# ---------------------------------------------------------------------
# 5. snapshot object immutable
# ---------------------------------------------------------------------
def test_snapshot_is_immutable():
    artifact = make_artifact([])
    candidate = make_candidate("AUSDT", "LONG", score=70)
    snap = schema.build_frozen_snapshot(artifact, candidate, "abc123", "x.json")

    with pytest.raises(TypeError):
        snap["symbol"] = "HACKED"

    with pytest.raises(TypeError):
        snap["trade_plan"]["rr"] = 999

    with pytest.raises((TypeError, AttributeError)):
        snap["trade_plan"]["targets"].append(1)


# ---------------------------------------------------------------------
# 6. missing != zero
# ---------------------------------------------------------------------
def test_missing_is_none_not_zero():
    artifact = make_artifact([])
    candidate = make_candidate("AUSDT", "LONG", score=70)
    snap = schema.build_frozen_snapshot(artifact, candidate, "abc123", "x.json")

    assert snap["klines"]["4h"] is None
    assert snap["klines"]["1d"] is None
    assert snap["open_interest"]["historical_points"] is None
    assert snap["taker_flow"] is None
    assert snap["regime"] is None
    # sanity: a real present numeric field is not confused with missing
    assert snap["open_interest"]["current"] == 500000.0
    assert snap["open_interest"]["current"] != 0


# ---------------------------------------------------------------------
# 9. stale required field rejected
# ---------------------------------------------------------------------
def test_stale_deep_scan_status_rejected():
    artifact = make_artifact([])
    candidate = make_candidate("AUSDT", "LONG", score=70, deep_scan_status="DEEP_SCAN_FAIL")
    with pytest.raises(errors.DecisionSnapshotRejected) as exc:
        schema.build_frozen_snapshot(artifact, candidate, "abc123", "x.json")
    assert exc.value.reason_code == errors.STALE_CORE_TIMEFRAME


def test_stale_scan_level_freshness_rejected():
    artifact = make_artifact([], all_fresh=False)
    candidate = make_candidate("AUSDT", "LONG", score=70)
    with pytest.raises(errors.DecisionSnapshotRejected) as exc:
        schema.build_frozen_snapshot(artifact, candidate, "abc123", "x.json")
    assert exc.value.reason_code == errors.STALE_CORE_TIMEFRAME


# ---------------------------------------------------------------------
# 10. candidate/run mismatch rejected
# ---------------------------------------------------------------------
def test_candidate_run_mismatch_rejected():
    with pytest.raises(errors.DecisionSnapshotRejected) as exc:
        builder.verify_candidate_belongs_to_run("otherrun::AUSDT", "thisrun")
    assert exc.value.reason_code == errors.CANDIDATE_RUN_MISMATCH

    # positive case does not raise
    builder.verify_candidate_belongs_to_run("thisrun::AUSDT", "thisrun")


# ---------------------------------------------------------------------
# 11. duplicate candidate ID rejected
# ---------------------------------------------------------------------
def test_duplicate_candidate_id_rejected(tmp_path):
    dup_symbol_candidates = [
        make_candidate("AUSDT", "LONG", score=70),
        make_candidate("AUSDT", "LONG", score=70),  # duplicate symbol -> duplicate candidate_id
    ]
    artifact = make_artifact(dup_symbol_candidates)
    path = write_artifact(tmp_path, artifact)

    result = builder.build_snapshots_for_run(path)
    assert len(result["snapshots"]) == 1
    assert any(r["reason_code"] == errors.DUPLICATE_CANDIDATE_ID for r in result["rejections"])


# ---------------------------------------------------------------------
# 12. source artifact hash mismatch rejected
# ---------------------------------------------------------------------
def test_source_artifact_hash_mismatch_detected():
    artifact = make_artifact([])
    candidate = make_candidate("AUSDT", "LONG", score=70)
    snap = schema.build_frozen_snapshot(artifact, candidate, "correcthash", "x.json")
    assert snap["source_artifact_sha256"] == "correcthash"

    tampered = dict(snap)
    tampered["source_artifact_sha256"] = "tamperedhash"
    # snapshot_sha256 no longer matches content because source hash changed
    assert schema.verify_content_hash(tampered) is False


# ---------------------------------------------------------------------
# 13. canonical serialization stable / 14. replay bit-equivalent
# ---------------------------------------------------------------------
def test_canonical_serialization_stable_and_replayable(tmp_path):
    artifact = make_artifact([make_candidate("AUSDT", "LONG", score=70)])
    path = write_artifact(tmp_path, artifact)

    result1 = builder.build_snapshots_for_run(path, generated_at="2026-01-01T00:00:00Z")
    result2 = builder.build_snapshots_for_run(path, generated_at="2099-12-31T00:00:00Z")

    snap1 = result1["snapshots"][0]
    snap2 = result2["snapshots"][0]
    assert snap1["snapshot_sha256"] == snap2["snapshot_sha256"]
    assert snap1["snapshot_id"] == snap2["snapshot_id"]

    # bit-equivalent canonical encoding (ignoring the provenance-only
    # generated_at field, which is expected to differ across replays)
    def strip_generated_at(d):
        return {k: v for k, v in d.items() if k != "generated_at"}

    from decision_snapshot.hashing import canonical_json_bytes
    assert canonical_json_bytes(strip_generated_at(snap1)) == canonical_json_bytes(strip_generated_at(snap2))


# ---------------------------------------------------------------------
# 17. scanner core scoring not touched by this package
# ---------------------------------------------------------------------
def test_decision_snapshot_package_does_not_import_decision_gate_internals():
    package_dir = REPO_ROOT / "decision_snapshot"
    for py_file in package_dir.glob("*.py"):
        source = py_file.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                assert "scanner" not in node.module, (
                    f"{py_file.name} imports from scanner ({node.module}) - "
                    "decision_snapshot must only read the artifact file, "
                    "never scanner internals"
                )
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith("scanner"), (
                        f"{py_file.name} imports scanner package directly"
                    )


# ---------------------------------------------------------------------
# 18. no Binance refetch occurs during decision snapshot construction
# ---------------------------------------------------------------------
def test_no_binance_refetch_anywhere_in_package():
    package_dir = REPO_ROOT / "decision_snapshot"
    forbidden = {"requests", "binance_client", "urllib", "httpx", "aiohttp"}
    for py_file in package_dir.glob("*.py"):
        source = py_file.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(py_file))
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            for name in names:
                assert not any(name == f or name.startswith(f + ".") for f in forbidden), (
                    f"{py_file.name} imports network module {name!r}"
                )


# ---------------------------------------------------------------------
# Fail-closed: artifact integrity / schema
# ---------------------------------------------------------------------
def test_artifact_not_found_fails_closed():
    result = builder.build_snapshots_for_run("/nonexistent/path/snapshot.json")
    assert result["snapshots"] == []
    assert result["rejections"][0]["reason_code"] == errors.ARTIFACT_INTEGRITY_FAIL


def test_artifact_invalid_json_fails_closed(tmp_path):
    path = tmp_path / "bad.json"
    path.write_text("{not valid json", encoding="utf-8")
    result = builder.build_snapshots_for_run(str(path))
    assert result["rejections"][0]["reason_code"] == errors.ARTIFACT_INTEGRITY_FAIL


def test_artifact_missing_required_keys_fails_closed(tmp_path):
    path = write_artifact(tmp_path, {"scan_id": "x"})
    result = builder.build_snapshots_for_run(path)
    assert result["rejections"][0]["reason_code"] == errors.SCHEMA_INVALID


# ---------------------------------------------------------------------
# Fail-closed: missing required field / invalid numeric / impossible ts
# ---------------------------------------------------------------------
def test_missing_mark_price_rejected():
    artifact = make_artifact([])
    candidate = make_candidate("AUSDT", "LONG", score=70)
    candidate["stage1"]["mark_price"] = None
    with pytest.raises(errors.DecisionSnapshotRejected) as exc:
        schema.build_frozen_snapshot(artifact, candidate, "abc123", "x.json")
    assert exc.value.reason_code == errors.MISSING_REQUIRED_FIELD


def test_missing_geometry_rejected():
    candidate = make_candidate("AUSDT", "LONG", score=70, with_geometry=False)
    artifact = make_artifact([])
    with pytest.raises(errors.DecisionSnapshotRejected) as exc:
        schema.build_frozen_snapshot(artifact, candidate, "abc123", "x.json")
    assert exc.value.reason_code == errors.MISSING_REQUIRED_FIELD


def test_nan_numeric_value_rejected():
    candidate = make_candidate("AUSDT", "LONG", score=70)
    candidate["deep_scan"]["indicators_1h"]["atr"] = float("nan")
    artifact = make_artifact([])
    with pytest.raises(errors.DecisionSnapshotRejected):
        schema.build_frozen_snapshot(artifact, candidate, "abc123", "x.json")


def test_impossible_timestamp_rejected():
    artifact = make_artifact([], scan_id="run1")
    artifact["started_at"] = "2026-08-18T05:00:00Z"
    artifact["completed_at"] = "2026-08-18T00:00:00Z"  # completed before started
    candidate = make_candidate("AUSDT", "LONG", score=70)
    with pytest.raises(errors.DecisionSnapshotRejected) as exc:
        schema.build_frozen_snapshot(artifact, candidate, "abc123", "x.json")
    assert exc.value.reason_code == errors.IMPOSSIBLE_TIMESTAMP


# ---------------------------------------------------------------------
# NO_CANDIDATE legal outcome
# ---------------------------------------------------------------------
def test_no_candidate_is_legal_empty_result(tmp_path):
    artifact = make_artifact([make_candidate("AUSDT", "WATCH", score=50, with_geometry=False)])
    path = write_artifact(tmp_path, artifact)
    result = builder.build_snapshots_for_run(path)
    assert result["snapshots"] == []
    assert result["rejections"] == []  # WATCH is filtered pre-selection, not rejected


# ---------------------------------------------------------------------
# Audit events (STEP 8)
# ---------------------------------------------------------------------
def test_created_and_rejected_events_have_required_fields(tmp_path):
    artifact = make_artifact([
        make_candidate("AUSDT", "LONG", score=70),
        make_candidate("BUSDT", "LONG", score=70, with_geometry=False),  # will be rejected
    ])
    path = write_artifact(tmp_path, artifact)
    result = builder.build_snapshots_for_run(path)

    created = [e for e in result["events"] if e["event"] == "DECISION_SNAPSHOT_CREATED"]
    rejected = [e for e in result["events"] if e["event"] == "DECISION_SNAPSHOT_REJECTED"]

    assert len(created) == 1
    for field in ("scan_run_id", "candidate_id", "snapshot_id", "snapshot_sha256", "source_artifact_sha256", "created_at", "schema_version"):
        assert field in created[0]

    assert len(rejected) == 1
    assert rejected[0]["reason_code"] == errors.MISSING_REQUIRED_FIELD


def test_events_persisted_as_jsonl(tmp_path):
    artifact = make_artifact([make_candidate("AUSDT", "LONG", score=70)])
    path = write_artifact(tmp_path, artifact)
    events_path = str(tmp_path / "logs" / "events.jsonl")

    builder.build_snapshots_for_run(path, events_log_path=events_path)
    assert os.path.exists(events_path)
    with open(events_path, encoding="utf-8") as f:
        lines = [json.loads(line) for line in f if line.strip()]
    assert len(lines) == 1
    assert lines[0]["event"] == "DECISION_SNAPSHOT_CREATED"
