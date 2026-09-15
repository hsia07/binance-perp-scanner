# Reviewed v15 Development input lock

Audit run: https://github.com/hsia07/binance-perp-scanner/actions/runs/34787258897

Audit commit: `b9a7b2fb5046bde4a801e9e2cbf92b5d1c03a010`.
Artifact: `10326757588`; ZIP SHA256:
`47da169ce430f6c836d6027a500c3aa62afa681a25bef93d40b76bd0572ac1f3`.

The downloaded result ZIP was independently hashed after the run. The audit,
manifest and preflight JSON are retained byte-for-byte from that verified ZIP.
The manifest's original `AWAITING_COMMIT_REVIEW_NO_SEARCH` field records its
creation state; this review and the separate inputs-locked spec record acceptance
of its hashes without rewriting history. Search remains disabled.

## Evidence accepted

- All three source ZIPs matched their locked ID, name, run, head and SHA256.
- 806,043 rows and 565 symbols; no duplicate keys or factor/path/funding key mismatch.
- Exactly 54 enabled registry genes; the five metadata columns are excluded.
- 7,188 anchors-by-symbol rows are purged by the frozen 48h boundary rule.
- Remaining eligible rows: Train 365,671; Selection 214,784; Validation 218,400.
- Eight incomplete paths are quarantined and contain no unsafe first-hit endpoints.
- 772 full-path rows have invalid ATR and are not usable for outcomes.
- All 16 expected funding endpoint columns exist. Missing required endpoint
  values remain missing (for example 2,400 missing 48h hold values across the
  full pre-purge substrate); counts across endpoints overlap and must not be
  summed as distinct bad trades. No candidate was scored.
- Minimum finite coverage across all genes/partitions is approximately 99.5466%.
- The actual corrected loader independently agreed with the audit's partition
  counts and passed preflight. Numerical gates and research windows are unchanged.

## Limits: not a certification or a GO-to-search decision

This is full-row input integrity, not independent reconstruction of every
point-in-time feature. The panel contains no `input_time_min/input_time_max`
columns; as-known causality still relies on frozen upstream construction/provenance.
This is reported, not silently counted as a successful timestamp re-audit.

No historical Final artifact was downloaded; no candidate search, threshold fit,
portfolio scoring, reranking, or Final opening was performed in this run.

Before authorizing corrected Development search, review the previously documented
clone-cap, shared-capital/mark-to-market and statistical limitations and the new
workflow wiring. Any search will need an explicit new authorization record;
the committed inputs-locked spec still has `search_authorized=false`.

Do not edit the original null-manifest repair spec. Use
`research_specs/universal_factor_zoo_v15_inputs_locked_v1.json` for this input lock.
v14 remains Final FAIL, permanently consumed, no rescue and no deployment.
