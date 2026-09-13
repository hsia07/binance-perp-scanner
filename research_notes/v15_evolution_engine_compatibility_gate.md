# v15 Evolution Engine Compatibility Gate

Status: BLOCKED_BEFORE_SEARCH

The existing implementation
`scripts/run_universal_factor_zoo_v14_funding_aware_evolution_v2.py`
is a v14 runner. It hard-codes the v14 spec path and expects v14-only fields
such as `locked_inputs.market_template_universe`,
`evolution.base_seed`, and the v14 template counts.

The v15 umbrella preregistration intentionally has a different contract and
must not be silently coerced into that runner. Running the v14 runner under a
v15 filename would not be valid v15 evidence.

Required before Stage 1:

1. Create a v15 evolution-specific preregistration child spec whose fields
   exactly match the runner contract.
2. Make the runner read only that v15 child spec.
3. Verify the runner's feature families, windows, funding outcome, costs,
   gates, Random, and Null counts against both the umbrella v15 prereg and
   the child spec.
4. Run a compatibility smoke that fails closed on any v14 spec reference or
   Final read.
5. Only then launch the full Stage 1 Evolution workflow.

No strategy search or Final data read occurred under this gate.
