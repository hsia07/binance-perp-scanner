# Fixed economic hypothesis screen v1

## Evidence boundary

This is adaptive Development evidence, not certification. It ran no evolution,
performed no candidate selection, and did not read the future Final Holdout. Six
economic hypotheses and one common exit geometry were fixed in the JSON spec
before the first outcome evaluation. Every hypothesis is reported individually.

- Spec SHA-256: `e38b01cf43ac4a156bec6ca700389b1018aaf5342cbdb5cbebad72f0c6f4f59c`
- Result SHA-256: `ce619ca1d93b9787993f77c8f4ff07bb503de9e6e7dc735277eaeff867ef8639`
- Runner SHA-256: `b5b8cb3cfafa1d25895a3b8d201a9b5606f64bba4cda2f7a50dd0010a06c6c09`
- Bootstrap module SHA-256: `32d8c05376e584e1d4cc218555b87890a3143d4386ce5807deccb5fb0e9ca1ca`
- Vector-cache manifest SHA-256: `f847d8dba4a379fb5f274a023ec719e8fb95279c19b79be0c5ca807b3cd8cb4e`
- Exit geometry: 1.5 ATR stop, 2.0 ATR take profit, 24-hour maximum hold
- Costs: 0.20% round trip plus realized funding
- Stability: four chronological folds with a 48-hour gap between folds
- Confidence: stratified 7-day moving-block bootstrap, 5,000 resamples

## Result

| Hypothesis | Trades | Entry anchors | Net expectancy | 95% lower bound | Zero-cost expectancy* | Positive folds | Gate |
|---|---:|---:|---:|---:|---:|---:|---|
| H1 short crowded upside | 3,622 | 1,889 | -0.05071R | -0.08733R | +0.01122R | 1/4 | FAIL |
| H2 long capitulation | 4,507 | 2,314 | -0.12090R | -0.14673R | -0.04532R | 0/4 | FAIL |
| H3 short volume climax | 6,639 | 2,713 | -0.00561R | -0.03629R | +0.04246R | 2/4 | FAIL |
| H4 long volatility flush | 5,391 | 2,567 | -0.08237R | -0.11139R | -0.03754R | 0/4 | FAIL |
| H5 short idiosyncratic euphoria | 3,090 | 1,221 | -0.07267R | -0.12114R | +0.00483R | 0/4 | FAIL |
| H6 long idiosyncratic panic | 3,764 | 1,468 | -0.15005R | -0.18672R | -0.06851R | 0/4 | FAIL |

\* The zero-cost figure is a post-hoc cost attribution diagnostic. It was not a
gate and cannot be used to promote a hypothesis.

All six hypotheses had ample sample counts and all six failed. H3 is the only
one with a meaningful positive zero-cost estimate, but its cost-adjusted result
is negative, its lower confidence bound is negative, and it is positive in only
two of four folds. This is insufficient evidence of a tradable effect.

## Decision

Do not resume evolution, expand the factor zoo, or run Null certification from
these results. The immediate hypotheses did not establish a stable cost-adjusted
signal before search. H3 may be recorded as a future forward-observation topic,
but changing its thresholds, holding period, or costs against these already-seen
folds would be outcome-driven tuning.

The result file was regenerated a second time and its SHA-256 was identical.
The diagnostic is deterministic on the locked local substrate.
