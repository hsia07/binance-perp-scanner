# Universal Factor Zoo v15 — Start Preflight

Status: `PREFLIGHT_IN_PROGRESS`

This branch is the formal v15 research line. It is separate from the failed v14 Final and does not reopen or modify v14.

## Locked boundaries

- v14 Final was opened once and failed. No rescue, no threshold relaxation, and no second v14 Final.
- The v14 Final window is disclosed development evidence for v15; it is not an untouched v15 certification holdout.
- No full Evolution, Null certification, or Final is started from this commit.

## Preflight evidence

- Substrate scripts compile successfully.
- A valid synthetic row passes the schema validator.
- A feature timestamp after `anchor_t` is rejected.
- Missing data must remain explicit UNKNOWN with an availability mask.
- Outcome/future/PnL fields are forbidden in the causal substrate.
- Historical orderbook/depth data must be point-in-time; current snapshots cannot substitute for historical coverage.

## Next gates

1. Freeze and commit the v15 preregistration: factor families, causal timestamps, missing-data policy, grammar, mutation/crossover, equal-compute Random, Null worlds, selection gates, validation gates, and the new untouched holdout definition.
2. Run the GitHub Actions substrate and Evolution smoke tests from this branch.
3. Start full Stage 1 Evolution only after both gates pass.

This file is a process record, not a strategy result or certification.
