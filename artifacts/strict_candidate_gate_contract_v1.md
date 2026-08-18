# strict_candidate_gate_v1 — Contract

`schema_version: strict_candidate_gate_v1`

## Purpose

A deterministic, hard-veto **eligibility/routing gate** between candidate
generation (Stage1 V1 production, Stage1 V2 shadow) and the expensive
`ai_market_context` builder / any future AI decision stage. Answers exactly
one question: *is this candidate worth passing to the next (future,
not-yet-built) AI decision stage?* It never answers *will it go up?*,
*LONG or SHORT?*, or anything a trading decision would answer.

## Absolute research boundary

No threshold in this package was ever chosen or tuned from Stage1 V2's
accumulating forward-outcome data (`scanner_v2/calibration/` is never
imported here). Every threshold either:
- reuses an existing production constant with a citation
  (`scanner_v2.config.SPREAD_VETO_BPS`, `scanner.config.MIN_RR`,
  `scanner.config.MAX_PRICE_DISTANCE_ATR`), or
- is a plainly-labeled new operational/hygiene constant
  (`MAX_CANDIDATE_AGE_MS`, `MAX_CONTEXT_BUILDS_PER_RUN`), or
- is explicitly `NOT_IMPLEMENTED` (symbol/direction cooldown, market
  activity/dead-market check, structural-contradiction check) because no
  defensible non-alpha justification exists in this repo today.

**PASS never means edge.** It means: not stale, not duplicate, not
malformed, upstream-consistent, liquid enough to execute in, data-quality
sufficient, and (when computable) geometrically feasible.

## Architecture

```
raw candidate → PRE_CONTEXT_GATE → [routing budget admit?] →
  ai_market_context.builder.build_ai_market_context →
  hash verification → POST_CONTEXT_GATE → final_status
```

**PRE_CONTEXT_GATE** (`pre_context_gate.py`) uses only data that already
exists — zero new Binance calls for anything rejected here:
1. Candidate identity validity (via `ai_market_context.identity`, reused
   not duplicated)
2. Candidate age vs `MAX_CANDIDATE_AGE_MS` (covers both too-old and
   impossible-future timestamps)
3. Duplicate protection (`candidate_event_id`, append-only JSONL log)
4. Contradictory identity (raw upstream direction vs resolved identity)
5. Upstream failure (V2: `candidate_status` VETO/NO_CANDIDATE; V1:
   `scanner.direction` not LONG/SHORT — WATCH is never auto-promoted)
6. Instrument validity (`contract_type`/`quote_asset`, reused upstream
   evidence only)

**Routing budget** (`resource_budget.py`): `MAX_CONTEXT_BUILDS_PER_RUN`
per-run cap, deterministic FIFO admission by `candidate_timestamp`
(tie-broken by `candidate_event_id`). Independent of, and layered above,
`ai_market_context`'s own per-build `RequestBudget`. Budget-exhausted
candidates get `final_status: DEFERRED` (not disqualified — never recorded
in the dedupe log, so a later run can re-admit them).

**Context hash binding**: the built `ai_market_context` snapshot's own
`snapshot_hash` is re-verified (`ai_market_context.schema.
verify_snapshot_hash`) before trusting it. A mismatch is a hard
`REJECT_CONTEXT_HASH_MISMATCH`, regardless of anything else.

**POST_CONTEXT_GATE** (`post_context_gate.py`) uses only the already-built
context snapshot — zero additional Binance calls:
1. `data_quality.ai_eligible` verbatim, never overridden →
   `REJECT_DATA_QUALITY`
2. Bid/ask presence + crossed/inverted book → `REJECT_LIQUIDITY` /
   `REJECT_CROSSED_BOOK`
3. Live spread vs `SPREAD_VETO_BPS` → `REJECT_SPREAD`
4. Mandatory 1h ATR missing/non-positive → `REJECT_VOLATILITY_PATHOLOGY`
   ("high ATR" alone never rejects — normal breakout behavior, not
   pathology)
5. Market activity / dead-market — `NOT_IMPLEMENTED`
6. Trade geometry feasibility (`geometry_adapter.py`, reuses
   `scanner/trade_geometry.py` unmodified via a field-rename adapter over
   `ai_market_context`'s own 1h structure/volatility for V2; reads the
   already-valid `trade_plan` straight from the `decision_snapshot` for
   V1) vs `MIN_RR`/`MAX_PRICE_DISTANCE_ATR` → `REJECT_GEOMETRY`. A missing
   geometry is a **non-fatal** `GEOMETRY_NOT_AVAILABLE` diagnostic, not a
   hard reject — V2/SHADOW candidates were never designed to carry
   Deep-Scan-grade geometry, so hard-vetoing the whole SHADOW population on
   that structural gap would be wrong for a hygiene gate.
7. Structural contradiction — `NOT_IMPLEMENTED` (audited: neither origin's
   current schema carries an independent opposite-direction veto signal
   distinct from the candidate's own direction field; checking against it
   would be a tautology).

## SHADOW/PRODUCTION hard invariant

Every gate record carries the candidate's `source_mode` (derived from
`source_system`): `STAGE1_V1` → `PRODUCTION`, `STAGE1_V2_SHADOW` →
`SHADOW`. **A SHADOW-origin candidate can never reach plain `AI_READY`,
no matter how clean the gate result** — it caps at `SHADOW_AI_READY`.
Enforced in code (`gate.py`), not just documentation: any unrecognized
`source_mode` fails closed to `REJECT`, never silently to `AI_READY`.
Stage1 V2 remains frozen/shadow-only for this whole project regardless of
this gate's verdict.

## Output schema

```
schema_version, gate_id, candidate_id, candidate_timestamp, evaluated_at,
source{stage1_version, deep_scan_version, context_snapshot_id, context_snapshot_hash},
pre_context{status, reason_codes},
post_context{status, reason_codes},
final_status ∈ {AI_READY, SHADOW_AI_READY, REJECT, DEFERRED},
hard_vetoes[],
diagnostics{...},
gate_hash
```

No field is ever a BUY/SELL action, confidence score, position size,
leverage, stop-loss, or take-profit value — enforced by a dedicated
key-scan test and a static AST import-isolation test (no LLM SDK, no
BingX, no `scanner.runner` import anywhere in this package).

## Immutability / hash

The returned record is deep-frozen (own `FrozenDict`, a third independent
copy of the same proven pattern `decision_snapshot` and `ai_market_context`
each use independently). `gate_hash` = SHA256 over canonical JSON,
excluding only `evaluated_at` and `gate_hash` itself — same inputs (same
candidate, same context, same rules) always produce the same hash,
regardless of exactly when the record was materialized.

## Failure isolation

Any exception anywhere in `evaluate_candidate`'s flow is caught at the
outer boundary and converted into a `REJECT` record with
`REJECT_INTERNAL_ERROR` — this function never raises into the caller.
`raw_candidate` and the built `context_snapshot` are only ever read, never
mutated.

## Integration policy

Standalone package + tests + fixtures + a live dry-run script this
milestone. **Not wired into `scanner/runner.py`'s hourly pipeline** — not
even shadow-routing. A future milestone could add shadow-routing logging
(record what the gate *would* have decided for every candidate the hourly
run already produces, without acting on it) as a natural next step, but
that is not built or executed here.
