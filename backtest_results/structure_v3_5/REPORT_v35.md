# v3.5 Frozen Regime Allocation Diagnostic

**Not an untouched validation.** Thresholds were motivated by v3.4 on the same historical sample.

## Overall

- Baseline: signals=498, AvgR/signal=0.0730, PF=1.108, DD=47.10R, Sum=36.36R
- Hard filter: trades=101, AvgR=0.4100, PF=1.720, DD=7.79R, Sum=41.41R
- Soft: active=498/498, exposure=191.3 full-R equivalents, realized AvgR/signal=0.0679, AvgR/allocated-R=0.1768, PF=1.276, DD=11.75R, Sum=33.82R

## Frozen diagnostic decision

- Hard gate pass: **False**
- Soft allocation pass: **False**
- A pass means only: freeze it for separate untouched/forward paper validation. It does not authorize live trading.

## Weight distribution

- 0.10R: 13 signals
- 0.25R: 327 signals
- 0.50R: 57 signals
- 0.75R: 85 signals
- 1.00R: 16 signals

## Yearly comparison

- 2023: baseline -0.1329R/PF0.813; hard N1 AvgR-1.0486; soft Sum-1.12R PF0.690 DD2.18R
- 2024: baseline -0.1975R/PF0.743; hard N7 AvgR-0.2199; soft Sum-7.27R PF0.765 DD9.58R
- 2025: baseline 0.0700R/PF1.103; hard N25 AvgR1.0515; soft Sum18.55R PF1.606 DD3.38R
- 2026: baseline 0.2516R/PF1.408; hard N68 AvgR0.2605; soft Sum23.65R PF1.411 DD5.58R

## Caveats

- Same-sample reuse: v3.5 cannot establish a new independent edge.
- Current-universe survivorship bias from v3.2 remains.
- Soft allocation preserves signal count, but economic frequency must be judged by full-R-equivalent exposure, not raw signal count alone.
