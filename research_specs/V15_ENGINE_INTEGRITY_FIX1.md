# v15 engine integrity repair: after-discovery revision

Baseline: `c19b7a0ef8d1bbc63e3fa7f6112c0f4f8610d14f`.
This revision preserves the historical files and results. It is NOT a claim that
the corrected semantics were preregistered before the original v15 search.

## Historical result disposition

- Run 34784690691: invalid empty-partition implementation attempt.
- Run 34785480712 and aggregate 34785694556: completed computations from the
  audited, defective implementation; retain as historical diagnostics, not
  reliable evidence for certification or reliable rejection of the v15 family.
- No attempt is deleted. Do not select the best of old and corrected results.
- The v14 Final remains FAIL, consumed, no deployment, no rescue, no second Final.

## Isolated implementation

`universal_evolution_v15_core_fix1.py` is a copy of the previously executed core
with narrowly identified changes; it does not modify the historical v14 module.
`run_universal_factor_zoo_v15_stage1_fix1.py` imports the corrected copy only.
Existing v15 workflow files are intentionally unchanged. Do NOT dispatch the
legacy Stage 1 workflow to run this revision.

## Repairs and explicit semantic amendments

1. Genes come from the frozen, hash-checked gene registry (54 enabled genes), not
   numeric dtype discovery. Reject metadata, availability/coverage indicators,
   outcome columns, unknown columns, duplicates, and missing ATR/liquidity.
   The source registry is v14 corrected artifact 10316899205, digest
   `fdbfbfc4c2a08e84b4a21acbbb3dd40bc9154448ca61f07200636d7740338130`.
   Reusing the registry does not add new FVG/order-book/AI abilities.
2. Include initial zero equity in DD. For concurrent trades, net realized R at
   identical exit timestamps and accumulate in exit-time order. This is explicitly
   **realized cashflow DD**, NOT mark-to-market equity DD or a complete shared-
   capital portfolio model. Do not describe it as deployment-grade risk validation.
3. Positive-month denominator is every UTC calendar month intersecting the full
   partition; no-trade months count as not positive. Assign P&L to exit month.
   This clarifies/changes underspecified legacy behavior after results were seen.
4. Retain the same population, generations and 1,536 train-score calls/world.
   Re-score elites/repeated genomes instead of charging a cached metric as a new
   call. Report actual calls separately from unique genomes. This is equal train
   metric-call budgeting, NOT equal CPU time or equal unique-search coverage.
   Outcome/feature caches remain deterministic implementation optimizations.
5. Exclude anchors whose maximum 48h outcome can reach the partition's exclusive
   end. Apply this genome-independent purge to threshold fitting, search,
   selection, validation and null mappings. Do not keep boundary trades merely
   because the observed exit happened early. Preserve original window endpoints.
6. Normalize timestamps explicitly to milliseconds; reject mixed units, empty
   partitions, key/row mismatches, invalid liquidity and malformed path endpoints.
   Out-of-development and disclosed-gap rows are forbidden, as are Final rows.
7. Aggregate only unique groups/world IDs with consistent input/spec hashes,
   seeds, null families and actual budget. Keep no-candidate worlds in the
   median denominator as negative infinity rather than dropping them. The Stage
   1 continuation comparison remains Real median > Random and pooled Null median,
   with at least one Real validation pass. This missing-world policy is an
   explicit after-discovery amendment, not a retroactive change to old reports.

Costs, funding signs, adverse-first, DNA parameter ranges and numerical pass
gates are unchanged. The 48h purge changes fitted training thresholds: this is
a fresh corrected development run, never a patch to a frozen Final candidate.

## Current authorization: search blocked

The checked-in repair spec has `search_authorized=false` and a null
`input_manifest_sha256`. This is intentional fail-closed, not a completed data
audit. Tests use synthetic fixtures only. No new market data are fetched by CI.

Before a corrected development run:

1. Obtain and verify the frozen development substrate artifact 10325831153
   (run 34782926882, ZIP digest
   `ddbf454541879274035c2b66553256bb3814edbd2292b984b89dd5b48173a252`)
   and the corrected registry artifact above. No Final artifact is needed.
2. Independently audit the real 806,043-row inputs and 54-gene registry. Record
   SHA256 of the three input gzip files and `gene_registry.csv`, plus audit SHA256,
   in a reviewed manifest: status `LOCKED_DEVELOPMENT_INPUTS`, final_holdout_read
   false, exact `files` mapping. Preserve archive provenance separately; ZIP
   digests and extracted-file digests are not interchangeable.
3. Commit the manifest hash into a follow-up locked revision, then run the new
   runner in `--mode preflight`. It must not perform search. Preflight alone does
   not grant search authorization or establish complete point-in-time provenance.
4. Review real-input audit and unresolved portfolio/statistical limitations,
   explicitly authorize corrected development search, and wire a NEW workflow
   to the fix1 runner/aggregator. Do not change the frozen performance gates.
5. Only then launch a corrected Stage 1. Log all attempts. Never open Final here.

Residual review items include full mark-to-market/shared-capital accounting,
clone-cap semantics, confidence-bound calibration and null-world assumptions.
Synthetic regression success does not close those research questions or establish
a trading edge. Any certification step requires its own unchanged/frozen rules.

## Verification

`python -m unittest discover -s tests -p test_v15_engine_integrity_fix1.py -v`

CI runs synthetic fixtures on Python 3.11/pandas 2.2.3 and Python 3.12/pandas 3.0.0,
both using NumPy 2.3.5. It neither downloads historical market artifacts nor
searches a real candidate. It cannot open any Final period.
