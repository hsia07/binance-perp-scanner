# M1A_FROZEN_DECISION_SNAPSHOT_CONTRACT — Report

Status: **implemented, tested, committed locally, NOT pushed to origin/main.** Waiting for human review before M1B, per instructions.

---

## 1. CURRENT ARTIFACT SCHEMA (before this round's change)

Read directly from `scanner/runner.py`, `scanner/stage1.py`, `scanner/deep_scan.py`, `scanner/decision_gate.py`, `scanner/audit.py` and the live artifact — not from memory of an earlier conversation.

Top-level keys in `artifacts/binance_usdm_snapshot.json`:
`scan_id, started_at, completed_at, scan_status, universe, reconciliation, stage1, deep_scan, decisions, audit, roster`.

`roster` (one entry per **valid perpetual**, 738 entries) — before this change, this was the *only* per-symbol data in the artifact:

```json
{"symbol": "BTCUSDT", "asset_class": "perpetual", "contract_type": "PERPETUAL",
 "stage1_status": "STAGE1_PASS_NO_TRIGGER", "deep_scan_status": "NOT_SCANNED",
 "decision": "N8", "score": 0, "data_age_seconds": 0}
```

`stage1`, `deep_scan`, `decisions` are **audit count summaries only** (e.g. `{"long_count": 21, ...}`), not per-symbol records.

**Finding:** the rich per-symbol data (klines, indicators, OI, funding, order-book depth, trade geometry) *is* computed in memory by `Stage1Scanner`, `DeepScanner`, and `DecisionGate` for every Stage1-triggered symbol, but was **discarded** after the thin roster was built — never written to the artifact. So the existing artifact, as-is, could **not** serve as the sole market-truth source for M1A. This is addressed in FILE CHANGES below via a purely additive fix, not a new fetch.

---

## 2. GAPS

Classification: PRESENT / PARTIAL / MISSING / NOT_REQUIRED, against the field list requested for `FrozenDecisionSnapshotV1`. "PRESENT (after fix)" means available only via the new `candidates` extension described in FILE CHANGES — the old artifact alone did not have it.

| Field | Status | Source | Note |
|---|---|---|---|
| schema_version | PRESENT | new, constant `"FrozenDecisionSnapshotV1"` | |
| run id (scan_id) | PRESENT | artifact `scan_id` | |
| generated timestamp | PRESENT | artifact `started_at`/`completed_at` | scan-time, not snapshot-build time |
| symbol | PRESENT (after fix) | `candidates[].symbol` | roster alone lacked it per-candidate detail |
| contract | PRESENT (after fix) | `candidates[].contract_type` | added in this round (was missing even from the rich in-memory data — sourced from `universe` instead) |
| direction | PRESENT (after fix) | `candidates[].decision.decision` | |
| scanner state | PRESENT (after fix) | `stage1_status` / `deep_scan_status` | |
| scanner score | PRESENT (after fix) | `decision.score` | |
| reason codes | PRESENT (after fix) | `decision.reasons` (free-text, not a coded enum) | see caveat below |
| reference price | PRESENT (after fix) | `stage1.last_price` | |
| mark price | PRESENT (after fix) | `stage1.mark_price` | |
| index price | PRESENT (after fix) | `stage1.index_price` | |
| 5m/15m/1h klines | PARTIAL | `deep_scan.indicators_{5m,15m,1h}` + `klines_{5m,15m,1h}_count` | only **derived indicators + candle count** are kept; raw OHLCV candle arrays are fetched then discarded by `DeepScanner` |
| 4h/1d klines | MISSING | — | scanner never fetches 4h/1d klines at all |
| volume metrics | PARTIAL / **suspect** | `stage1.volume_24h` | reads `ticker.get("quoteAsset")`; real Binance field is `quoteVolume` — this key is always absent, so `volume.raw` is **always 0.0** in every real sample. Pre-existing scanner bug, out of scope to fix this round (would touch stage1.py), flagged here per instructions. |
| OI | PARTIAL | `deep_scan.open_interest` | single current point only |
| OI history/trajectory | MISSING | — | not fetched |
| taker buy/sell | MISSING | — | not fetched anywhere |
| funding | PRESENT (after fix) | `stage1.funding_rate`, `deep_scan.avg_funding` | |
| spread | PRESENT (after fix) | `stage1.spread`, `spread_bps` | |
| depth | PRESENT (after fix) | `deep_scan.bid_depth`/`ask_depth` | summed top-20 levels only |
| regime | MISSING | — | no regime classifier upstream |
| entry/stop/TP/RR | PRESENT (after fix) | `decision.geometry` | only populated when `decision_gate` computed valid geometry (i.e. was a real LONG/SHORT candidate) |
| data timestamps | PARTIAL | scan-level `started_at`/`completed_at` only | no per-datapoint fetch timestamp |
| freshness | PRESENT | `audit.all_fresh`, `audit.max_data_age_seconds` | scan-level, not per-field |
| source metadata | PRESENT (after fix) | `provenance.*` (new) | |
| missing-data semantics | PRESENT (new, by design) | `null` used everywhere for "not available"; never coerced to `0` | verified by test `test_missing_is_none_not_zero` |

Secondary finding: 1h `ema_26` is **structurally always `null`** — Deep Scan fetches only 24 hourly candles (`limit=24`), and EMA-26 needs ≥26 points. This silently makes `_check_ema_cross` return `"UNKNOWN"` for every 1h evaluation (visible in every sample's `reason_codes: ["1H trend: UNKNOWN", ...]`). Also a pre-existing scanner limitation, not touched this round, flagged here since it affects `scanner.reason_codes` reliability.

**Per instruction J: no new external fetching was added anywhere.** Every MISSING field above stays `null`; the only change made was to stop discarding data the scanner already computed.

---

## 3. FROZEN_DECISION_SNAPSHOT_V1 — design

Implemented in `decision_snapshot/schema.py`. One snapshot object per eligible candidate.

**Key design decisions (the "why", since these aren't obvious from the field list alone):**

- **Content hash excludes only `generated_at` and `snapshot_sha256` itself.** Everything else — including `scan_run_id`, `candidate_id`, `source_artifact_sha256` — is hashed. This is what makes "same artifact + same candidate + same schema version → same hash" true *regardless of when you replay it* (tested: `test_canonical_serialization_stable_and_replayable`).
- **`snapshot_id` is deterministic**, derived via `sha256("FrozenDecisionSnapshotV1|{scan_run_id}|{candidate_id}|{source_artifact_sha256}")[:32]` — not a random UUID. A random id would break bit-equivalent replay.
- **Real immutability, not a comment.** The builder returns a recursively frozen structure (`FrozenDict` — a `dict` subclass that raises `TypeError` on any write; nested lists become tuples). `snap["symbol"] = "x"` genuinely raises. Still a normal `dict` for `isinstance`/`json.dumps` purposes.
- **`missing != 0`**: every field the scanner doesn't compute is `null`, never `0.0`/`0`. A real `0` (e.g. `volume.raw`, due to the pre-existing bug above) is indistinguishable from a *missing* value at the JSON level — this is itself evidence for fixing the `quoteAsset`→`quoteVolume` bug in a later, separately-scoped round, since right now `volume.raw == 0.0` cannot be trusted as either "truly zero" or "missing."
- **Staleness is evaluated against the artifact's own recorded freshness verdict** (`audit.all_fresh`, plus per-candidate `deep_scan_status`), never against wall-clock "now" — otherwise replaying an old artifact tomorrow would always fail staleness checks purely due to the passage of time, breaking the replay contract.

Full field list: see `decision_snapshot/schema.py::build_frozen_snapshot`. Top-level keys: `schema_version, snapshot_id, scan_run_id, candidate_id, source_artifact_sha256, symbol, market_type, contract_type, scanner{verdict,direction,setup_type,score,reason_codes}, market{reference_price,mark_price,index_price}, klines{5m,15m,1h,4h,1d}, volume{raw,relative,expansion_metrics}, open_interest{current,historical_points,trajectory}, taker_flow, funding{current_rate,avg_funding_24h}, microstructure{spread,spread_bps,bid_depth,ask_depth}, regime, trade_plan{proposed_entry,proposed_stop,targets,rr,invalidation}, indicators{5m,15m,1h}, data_quality{...}, provenance{...}, generated_at, snapshot_sha256`.

---

## 4. CANDIDATE_SELECTOR_V1

Implemented in `decision_snapshot/candidate_selector.py`.

- **Eligibility:** `decision.decision ∈ {LONG, SHORT}` only. WATCH/VETO/NO_TRADE/N8 are filtered before ranking even runs (and independently re-checked inside `schema.build_frozen_snapshot` as a defense-in-depth backstop — see `INVALID_CANDIDATE_STATE`).
- **Ranking:** LONG sorts by `score` descending, SHORT by `score` ascending (matches this scanner's scoring model: `score > 60` triggers LONG and higher is stronger; `score < 40` triggers SHORT and lower is stronger).
- **Tie-break:** symbol name ascending — pure string comparison, no reliance on dict/insertion order.
- **V1 recommended policy: no cap by default (`candidate_cap=None` → send every eligible candidate).** Reasoning: the scanner's own RR/ATR/veto gates already keep the eligible pool small — the real run used for this report had 31 eligible out of 738 valid perpetuals. A cap only matters once an LLM cost/rate budget exists downstream, which M1A explicitly does not connect. `candidate_cap` is implemented and tested for future use.
- **When a cap *is* set:** proportional split across LONG/SHORT by each side's pool size, largest-remainder rounding, deterministic — never by loosening the scanner's own score thresholds to "fill" a quota (that would require touching `decision_gate.py`, out of scope).
- **Zero eligible candidates → legal `NO_CANDIDATE`**, i.e. an empty list, not an error (`test_no_candidate_is_legal_empty_result`).

---

## 5. HASH / ID DESIGN

```
scan_run_id   = artifact["scan_id"]                                  (from frozen scanner)
candidate_id  = f"{scan_run_id}::{symbol}"                           (deterministic)
snapshot_id   = "snap_" + sha256(f"{schema_version}|{scan_run_id}|{candidate_id}|{source_artifact_sha256}")[:32]
```

- `source_artifact_sha256` = SHA256 of the artifact file's raw bytes (`hashing.file_sha256`), computed once when the artifact is loaded — this is the file **as GitHub Actions/the scanner produced it**, not a re-encoding.
- `snapshot_sha256` = SHA256 of the snapshot's canonical JSON (sorted keys, no whitespace, ASCII-safe), excluding only `generated_at`/`snapshot_sha256` itself.
- **No in-place overwrite anywhere.** `build_snapshots_for_run` (in `scripts/build_decision_snapshots.py`) writes each snapshot to `artifacts/decision_snapshots/{snapshot_id}.json` — a new file per unique `snapshot_id`; re-running with unchanged inputs produces byte-identical content at the same path (not a mutation of an existing record).
- Source-consistency verification: `schema.verify_content_hash(snapshot)` recomputes the hash and compares; `builder.verify_candidate_belongs_to_run(candidate_id, scan_run_id)` checks the `scan_run_id::` prefix before trusting a candidate against a given run.

---

## 6. FAIL-CLOSED RULES

Implemented in `decision_snapshot/errors.py` (reason codes) + `decision_snapshot/schema.py` / `builder.py` (enforcement). Every one of the required conditions is a distinct, tested reason code:

| Condition | Reason code | Where enforced |
|---|---|---|
| artifact missing/unreadable/corrupt JSON | `ARTIFACT_INTEGRITY_FAIL` | `builder.load_artifact` |
| artifact missing required top-level keys | `SCHEMA_INVALID` | `builder.load_artifact` |
| candidate not LONG/SHORT | `INVALID_CANDIDATE_STATE` | `schema.build_frozen_snapshot` |
| required market field missing (mark_price, ATR, geometry) | `MISSING_REQUIRED_FIELD` | `schema.build_frozen_snapshot` |
| deep-scan status not COMPLETE, or scan-level `all_fresh != true` | `STALE_CORE_TIMEFRAME` | `schema.build_frozen_snapshot` |
| NaN/Inf anywhere in the numeric tree | `INVALID_NUMERIC_VALUE` | `schema._check_numeric_fields` |
| `completed_at < started_at` / unparseable timestamps | `IMPOSSIBLE_TIMESTAMP` | `schema.build_frozen_snapshot` |
| duplicate `candidate_id` within a run | `DUPLICATE_CANDIDATE_ID` | `builder.build_snapshots_for_run` |
| candidate doesn't belong to the given `scan_run_id` | `CANDIDATE_RUN_MISMATCH` | `builder.verify_candidate_belongs_to_run` |
| computed hash ≠ claimed hash | `SNAPSHOT_HASH_FAIL` | `builder.build_snapshots_for_run` |
| `snapshot_id` collision within a run | `SNAPSHOT_ID_COLLISION` | `builder.build_snapshots_for_run` |

Every rejection is machine-readable: `{"event": "DECISION_SNAPSHOT_REJECTED", "reason_code": ..., "symbol": ..., "detail": ..., ...}`. Nothing is silently dropped — per-candidate failures never abort the batch (one bad symbol doesn't block the rest), but only artifact-level integrity/schema failures short-circuit the whole run (correctly — there's nothing safe to iterate at that point).

---

## 7. FILE CHANGES

**`scanner/runner.py`** (additive only — no scoring/trigger/veto logic touched):
- New `_build_candidates()` method: persists the stage1/deep_scan/decision dicts *already sitting in memory* for every symbol that reached Deep Scan, plus `contract_type` from the universe data, under a new top-level `candidates` key in the snapshot. Zero new fetches; zero change to any threshold, score, or veto.

**New package `decision_snapshot/`** (never imports from `scanner`, never imports `requests`/any HTTP client — verified by `test_decision_snapshot_package_does_not_import_decision_gate_internals` / `test_no_binance_refetch_anywhere_in_package`):
- `hashing.py` — canonical JSON + SHA256 helpers
- `errors.py` — `DecisionSnapshotRejected` + reason codes
- `schema.py` — `FrozenDecisionSnapshotV1` builder, `FrozenDict` immutability, content-hash verification
- `candidate_selector.py` — `CandidateSelectorV1`
- `builder.py` — orchestration + `DECISION_SNAPSHOT_CREATED`/`REJECTED` audit events

**New script `scripts/build_decision_snapshots.py`** — reads the artifact, writes one JSON file per snapshot to `artifacts/decision_snapshots/`, appends events to `logs/decision_snapshot_events.jsonl`.

**Tests:** `tests/test_decision_snapshot.py` (29 new tests, covers all 18 STEP-7 items), plus 2 new tests in `tests/test_invariants.py::TestCandidatesExtension` covering the `runner.py` additive change specifically.

**Committed locally as `1056335`, deliberately NOT pushed to `origin/main`** (the hourly-scheduled production pipeline reads from `main`, not local disk — nothing here is live until you say so).

---

## 8. TEST RESULTS

```
74 passed, 0 failed, 0 skipped
```
- 43 pre-existing tests: **all still pass, unmodified** (item 1 ✓)
- 2 new tests for the `runner.py` additive extension
- 29 new tests in `tests/test_decision_snapshot.py`, covering every STEP-7 item (2 through 18)

---

## 9. SAMPLE GENERATED SNAPSHOT

Built from a **real** live scan (`scan_id 2026-08-17T23:57:17.002762Z`, 738 valid perpetuals, 109 triggers, scan_status COMPLETE), symbol `FIGHTUSDT` (one of 31 real eligible LONG/SHORT candidates that run produced):

```json
{
  "candidate_id": "2026-08-17T23:57:17.002762Z::FIGHTUSDT",
  "contract_type": "PERPETUAL",
  "data_quality": {"all_fresh": true, "max_data_age_seconds": 0, "missing_fields": [], "quality_flags": [],
                    "scan_completed_at": "2026-08-17T23:59:33.868212Z", "scan_started_at": "2026-08-17T23:57:17.002762Z"},
  "funding": {"avg_funding_24h": 0.00015586149999999993, "current_rate": 9.878e-05},
  "generated_at": "2026-08-18T00:00:02.826572+00:00",
  "indicators": {
    "15m": {"atr": 2.497e-05, "current_price": 0.003888, "ema_12": 0.00388289, "ema_26": 0.00389213,
             "highest_20": 0.003923, "lowest_20": 0.003843, "price_from_high": -0.892, "rsi": 47.85, "rvol": 0.67, "timeframe": "15m"},
    "1h":  {"atr": 6.609e-05, "current_price": 0.003888, "ema_12": 0.00393183, "ema_26": null,
             "highest_20": 0.004286, "lowest_20": 0.003826, "price_from_high": -9.286, "rsi": 21.76, "rvol": 0.27, "timeframe": "1h"},
    "5m":  {"atr": 1.205e-05, "current_price": 0.003888, "ema_12": 0.00388306, "ema_26": 0.00388162,
             "highest_20": 0.003894, "lowest_20": 0.003855, "price_from_high": -0.154, "rsi": 54.19, "rvol": 0.77, "timeframe": "5m"}
  },
  "klines": {"15m": {"count": 96}, "1d": null, "1h": {"count": 24}, "4h": null, "5m": {"count": 288}},
  "market": {"index_price": 0.00387679, "mark_price": 0.00389266, "reference_price": 0.003894},
  "market_type": "USDM_PERPETUAL",
  "microstructure": {"ask_depth": 2196822.0, "bid_depth": 1563773.0, "spread": 2e-06, "spread_bps": 5.14},
  "open_interest": {"current": 909765613.0, "historical_points": null, "trajectory": null},
  "provenance": {"scan_id": "2026-08-17T23:57:17.002762Z", "scan_status": "COMPLETE",
                  "source_artifact_path": "C:\\binance-perp-scanner\\artifacts\\binance_usdm_snapshot.json"},
  "regime": null,
  "scan_run_id": "2026-08-17T23:57:17.002762Z",
  "scanner": {"direction": "LONG", "reason_codes": ["1H trend: UNKNOWN", "RSI: 21.8", "24h change: -10.17%", "Funding: 0.0001"],
              "score": 70, "setup_type": "MEDIUM", "verdict": "LONG"},
  "schema_version": "FrozenDecisionSnapshotV1",
  "snapshot_id": "snap_02a654aa7a072bba4f042a3fec5c0738",
  "snapshot_sha256": "2369f2f42ac40ba10eebcd573689c5a3b57a2e29411fdb645213227cbe43d65f",
  "source_artifact_sha256": "62c474243417d8566b54039a17cf7e25f2d3364cd04ca5b958b5c70200cbeda9",
  "symbol": "FIGHTUSDT",
  "taker_flow": null,
  "trade_plan": {"invalidation": "price crosses stop_price (0.00375991)", "proposed_entry": 0.003826,
                  "proposed_stop": 0.00375991, "rr": 6.9602, "targets": [0.004286]},
  "volume": {"expansion_metrics": null, "raw": 0.0, "relative": 0.27}
}
```

All 31 real snapshots from this run are on disk at `artifacts/decision_snapshots/*.json` (not committed — regenerable via `scripts/build_decision_snapshots.py`).

---

## 10. SAMPLE REJECTION

The real run produced **0 rejections** (everything that survived the scanner's own gates was internally consistent — a good sign, not a test gap). To demonstrate the fail-closed path actually firing, a real LONG candidate (`MEUSDT`) was deliberately corrupted (simulated Deep Scan regression) and re-run through the builder:

```json
{
  "event": "DECISION_SNAPSHOT_REJECTED",
  "scan_run_id": "2026-08-17T23:57:17.002762Z",
  "symbol": "MEUSDT",
  "reason_code": "STALE_CORE_TIMEFRAME",
  "detail": "MEUSDT: deep_scan_status",
  "created_at": "2026-08-18T00:00:09.419553+00:00",
  "schema_version": "FrozenDecisionSnapshotV1"
}
```

(All 11 other fail-closed reason codes are exercised directly in `tests/test_decision_snapshot.py`.)

---

## 11. EXISTING SCANNER REGRESSION RESULT

- Ran `scripts/run_scan.py` live against Binance after the `runner.py` change: **scan_status COMPLETE**, 738 valid perpetuals, 109 Stage1 triggers, 109/109 Deep Scan complete, decisions LONG 21 / SHORT 10 / WATCH 71 / VETO 7 / N8 0 — same shape and magnitude as the pre-change run, confirming the additive change didn't perturb the scan.
- `roster` (738 entries, thin schema) is **byte-for-byte the same shape** as before — nothing removed, nothing renamed.
- All pre-existing 43 tests pass unmodified.
- `decision_snapshot/` has zero imports from `scanner` and zero imports of any HTTP/network library (statically verified by AST-walking tests, not just convention).

---

## 12. FINAL VERDICT

**PASS** for M1A as scoped: FrozenDecisionSnapshotV1 + CandidateSelectorV1 built, tested (74/74), and validated against a real live artifact producing 31 real immutable, content-hashed, replayable snapshots and one real fail-closed rejection demonstration. No LLM, no BingX, no trading, no scanner core-logic change.

**Stopping here per instructions — not proceeding to M1B.** Two things worth your explicit sign-off before that:
1. **Push `1056335` to `origin/main`?** It's currently local-only; the hourly production pipeline won't see it (or the new `candidates` field) until pushed.
2. **The `volume.raw` bug** (`quoteAsset` → should be `quoteVolume`) and **1h `ema_26` always-null** finding — both pre-existing, both out of this round's scope, but both worth a small separately-scoped fix since they affect data quality flowing into every future snapshot.
