# ai_market_context_v1 — Contract

`schema_version: ai_market_context_v1`

## Purpose

A deterministic, versioned, immutable, hash-verifiable **fact package** for
one candidate at one moment in time. Answers exactly one question: *what is
the objective market data for this candidate right now?* It never answers
*what should be done about it* — that judgment belongs to future AI
consumers (Claude Proposer / GPT Critic), not to this package.

## Guarantees

1. **No trading conclusions.** No field is ever a BUY/SELL action, a
   confidence score, a position size, or a stop-loss price. Enforced
   structurally (`builder.py` never computes one) and by a static AST test
   scanning for LLM SDK / BingX imports and forbidden field names.
2. **Deterministic given identical inputs.** The same `(candidate,
   origin_trace, client data, snapshot_timestamp)` always produces a
   byte-identical snapshot and the same `snapshot_hash`. `snapshot_timestamp`
   is an injectable parameter (defaults to wall-clock for live use) so tests
   and golden fixtures are fully reproducible.
3. **Immutable.** The returned snapshot is a deep-frozen structure
   (`FrozenDict`/tuple); any attempted mutation raises `TypeError`. A refresh
   never overwrites — `refresh()` always builds a brand-new snapshot with
   `parent_snapshot_id` pointing at the previous one's `snapshot_id`.
4. **Hash-verifiable.** `snapshot_hash` is a SHA256 over the canonical JSON
   serialization of the snapshot, excluding only the two provenance-only
   fields that are allowed to vary run-to-run without changing the meaning
   of the data (`generated_at`, `snapshot_hash` itself). Two independent
   consumers (Proposer/Critic) hashing the same snapshot always agree.
5. **Independent of `decision_snapshot/` and `scanner_v2/calibration/`.**
   This package never imports, modifies, or writes to either. It reuses only
   pure-math helpers (`scanner.indicators.TechnicalIndicators`) and the
   read-only `scanner.binance_client.BinanceClient`, the same reuse
   precedent already established by those two frozen packages.
6. **Own rate-limit budget.** Every live network call in a build goes
   through a `RequestBudget` (`ai_market_context/rate_limit.py`) — a
   throttle + hard per-run fetch cap, modeled on (but structurally separate
   from) the outcome filler's own protection. Exhausting the budget marks
   the remaining data `MISSING`, never retries past the cap.
7. **Closed-candle only.** Every kline series distinguishes closed vs.
   still-forming candles (`close_time_ms < now_ms`, evaluated against the
   injected `snapshot_timestamp`); the last-closed-candle in `price.*` is
   never the currently-forming bar.
8. **Per-family, per-timeframe freshness.** `data_quality.family_status`
   classifies `price/book/oi/funding` against fixed thresholds and each
   kline timeframe (`kline_5m` … `kline_1d`) against a threshold scaled to
   that timeframe's own duration (a 1d candle 20h old is `FRESH`; a 5m
   candle 20h old is `STALE`). `data_quality.ai_eligible` is `False` iff any
   *mandatory* family (`price, book, kline_1h, kline_4h, kline_1d`) is
   `STALE`, `MISSING`, or `INVALID`.
9. **No fabricated data.** Optional fields that could not be fetched are
   `None`, never a guessed or interpolated value. `structure.swing_high` /
   `swing_low` are explicitly `"NOT_IMPLEMENTED"` rather than a fake number.
10. **Payload bounded.** `payload.build_payload_report()` reports total byte
    size, field count, and the largest top-level blocks; `within_bound`
    checks against `MAX_SNAPSHOT_BYTES` (65536).
11. **Provenance everywhere.** Every major fetched or derived block carries
    a `provenance` sub-block: `source_exchange, endpoint, symbol,
    fetch_timestamp, exchange_timestamp, data_age_ms, raw_or_derived,
    formula (if derived), version`.
12. **Taker flow is not CVD.** `flow.<tf>.taker_sell_quote_volume` is
    derived per-bar from kline fields
    (`quote_volume - taker_buy_quote_volume`) with the formula recorded in
    provenance. No cumulative delta is computed or implied by any field
    name.
13. **Failure-isolated.** A failure anywhere inside a snapshot build can
    never propagate into the production scanner pipeline, `scanner_v2`
    scoring, or the outcome-calibration engine — this package is not wired
    into `scanner/runner.py`'s hourly pipeline at all in this milestone; it
    is invoked standalone (script / future consumer), so isolation is
    structural (separate call site) rather than only try/except.

## Top-level shape (see `ai_market_context_schema_v1.json` for full types)

```
schema_version, snapshot_id, snapshot_timestamp, generated_at,
candidate, instrument,
price, structure, volume, volatility,
positioning (incl. funding), flow, liquidity, market_regime,
stage1, deep_scan,        # same origin_trace object under both keys
data_quality,
provenance, parent_snapshot_id,
snapshot_hash
```

## Candidate identity

Two explicitly-tagged origins, never ambiguous
(`candidate.source_system`):

- `STAGE1_V2_SHADOW` — built from a `scanner_v2/calibration` candidate-event
  record (`identity.from_v2_event`).
- `STAGE1_V1` — built from an existing `decision_snapshot` (read-only
  reference; `source_decision_snapshot_id` / `source_decision_snapshot_hash`
  are populated, `decision_snapshot`'s own code is never touched).

## Timestamps (three distinct concepts, never conflated)

- `candidate.candidate_timestamp` — when the upstream system flagged this
  candidate.
- `snapshot_timestamp` — when this context snapshot began being built
  (participates in the content hash — it's meaningful market-fact content).
- `generated_at` — when the snapshot object finished assembling (excluded
  from the hash — pure finalization bookkeeping).

## Non-goals (explicitly out of scope for this schema version)

- No LLM call of any kind.
- No BingX integration.
- No true cumulative volume delta (CVD).
- No fractal/pivot swing-high/low detection (`NOT_IMPLEMENTED`).
- No cross-candidate market breadth (`market_regime.market_breadth: null`,
  reserved for a future version).
- No wiring into the hourly production pipeline.
