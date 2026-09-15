# v17 e terminal failure autopsy (2026-09-15)

## Evidence boundary

This note is adaptive research evidence created after `codex-v17-20260915-e` stopped. It cannot rescue e, change its terminal FAIL, or authorize reuse of its Development or Final tests. Any successor requires a new preregistration, seed, review artifact, and complete restart.

## Terminal result

The fixed primary world `real:0000` completed all 3,840 Train evaluations and failed frozen Validation. The aggregate rule requires this fixed primary to pass Validation, so FAIL was mathematically invariant and the run stopped after two concurrently executing Real worlds completed. Final remained unread.

| Partition | Trades | Effective anchors | Expectancy | LCB expectancy | PF | DD | Positive months |
|---|---:|---:|---:|---:|---:|---:|---:|
| Train | 2,380 | 1,062 | -0.00293R | -0.01449R | 0.9853 | 33.60R | 0.50 |
| Selection | 1,463 | 614 | +0.02419R | -0.00399R | 1.1302 | 11.16R | 0.833 |
| Validation | 1,827 | 687 | -0.00420R | -0.01782R | 0.9795 | 41.09R | 0.50 |

The sparse PF=999 defect did not recur. Final-generation island champions had 112-607 trades and PF 1.177-2.047. `USDCUSDT` was absent after the pegged-base universe correction.

## Main diagnosis

The certification archive admitted sample-qualified candidates even when their Train edge estimate was negative. Forty archive candidates were then compared on one contiguous Selection partition and the highest Selection score was frozen. The primary winner therefore moved from negative Train evidence to a favorable Selection realization and reverted on Validation. The null and fake pipelines would calibrate the same multiplicity if allowed to complete, but this policy has low power and poor temporal stability for choosing a real candidate.

`real:0001`, which completed concurrently, was stronger on Train and Selection but also missed Validation: expectancy +0.02323R versus the +0.03 gate, PF 1.0628 versus 1.10, and DD 20.41R versus 20R. Two worlds are insufficient to call this universal.

## Proposed v18 diagnostic sequence

1. Run the remaining ten Real searches as explicitly non-certifying engineering diagnostics. Do not run Null worlds yet.
2. Measure how often Train-positive candidates retain sign and gates across rolling chronological folds.
3. Replace the single Selection winner rule with preregistered walk-forward stability constraints. Candidate eligibility should require positive lower-bound expectancy across multiple pre-Validation folds; the final frozen Validation must remain selection-blind.
4. Recheck equal-budget random and no-edge fake controls with the revised selector.
5. Start a full fixed-count Null certification only if the revised selector shows credible Real stability without increasing false kings on fake data.

The Six-AI market filter, if pursued, is a separate composite hypothesis and must follow the same new freeze and validation path. It cannot be added to e retroactively.
