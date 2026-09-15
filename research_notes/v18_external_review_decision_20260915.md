# v18 external methodology review decision (2026-09-15)

This is adaptive design evidence created after v17 e. It cannot alter e or authorize v18.

## Adopt

- Train certification archive requires expectancy greater than zero and clustered lower-confidence-bound expectancy greater than zero, in addition to sample constraints.
- Chronological walk-forward folds use the existing 48-hour outcome purge at every boundary.
- Compute is released in stages: cheap Real/Fake canaries, temporal stability, full Null/Fake audit, then the unopened Final.
- Gods remain a separately frozen global risk filter and never modify a strategy DNA or rescue a failed generation.

## Modify

- Deflated Sharpe Ratio is reported only as a diagnostic because the engine optimizes clustered R expectancy, candidates are strongly dependent, and the effective number of trials is not the raw archive count. The binding correction remains an end-to-end null distribution of the complete selection pipeline.
- CPCV/PBO is a robustness diagnostic, not a replacement for chronological forward validation. Outcomes are purged and embargoed, but regime order still matters.
- The 20-Fake canary is only a catastrophic-overfit screen. It cannot establish a 5% false-king rate; the locked 100-Fake Wilson gate remains required.
- A cooldown may reduce operational haste but creates no new statistical independence. A successor still requires a new hypothesis, complete attempt accounting, preregistration, code hashes, and human review.

## Reject

- Do not use globally fitted PCA components as tradable genes. They weaken DNA interpretability, may drift across time, and can leak later distribution information unless fitted separately at each point in time. Use causal correlation clustering and an economic interaction whitelist instead.
- Do not accept a Git diff size as proof of a new hypothesis. Cosmetic or gameable changes do not justify another generation.
- Do not claim the project is one step from alpha. A stricter selector may correctly produce no eligible candidate.

## Proposed v18 binding selector

1. Evolution still receives a fixed 3,840-evaluation budget per world.
2. Only Train candidates with at least 200 trades, 120 effective anchor timestamps, positive expectancy, and positive clustered LCB enter the certification archive.
3. Phenotype deduplication occurs before an archive cap of 20.
4. Candidates are evaluated on four chronological folds with a 48-hour purge.
5. Eligibility requires at least three positive-expectancy folds. Ranking maximizes the worst-fold clustered LCB, then median-fold LCB, then minimizes drawdown and complexity.
6. One candidate is frozen before the final Development validation partition. Validation never selects or replaces it.
7. Every Real, Random, Null, and Fake world executes the identical selector.
8. End-to-end null p-values and the 100-Fake one-sided Wilson upper bound remain binding.

References: Bailey and Lopez de Prado, Deflated Sharpe Ratio, DOI 10.2139/ssrn.2460551; Bailey et al., Probability of Backtest Overfitting, eScholarship 4w1110bb; White, Reality Check for Data Snooping, DOI 10.1111/1468-0262.00152.
