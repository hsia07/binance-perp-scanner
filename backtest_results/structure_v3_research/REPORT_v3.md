# Structure Confluence v3 Research

Frozen v2 entries; SHORT + STATIC only for causal feature research.

## Baseline
- Full: {'trades': 482, 'win_rate': 0.3921161825726141, 'avg_r': 0.17117758501261485, 'pf': 1.2613939040609559, 'sum_r': 82.5075959760804, 'max_dd_r': 16.61262425924881, 'max_losing_streak': 14}
- Dev 2/3: {'trades': 297, 'win_rate': 0.4074074074074074, 'avg_r': 0.18424286923736155, 'pf': 1.288519734740399, 'sum_r': 54.72013216349643, 'max_dd_r': 14.59991909341299, 'max_losing_streak': 12}
- OOS 1/3: {'trades': 185, 'win_rate': 0.3675675675675676, 'avg_r': 0.15020250709504854, 'pf': 1.2205590797902945, 'sum_r': 27.787463812583983, 'max_dd_r': 16.612624259248776, 'max_losing_streak': 14}

## Loser autopsy
- {"eventual_target_after_stop_count": 184, "eventual_target_after_stop_rate": 0.6279863481228669, "fvg_low_quality_lt3": 80, "neck_accept_lt50": 121, "no_double": 69, "no_fib": 94, "no_prior_sweep": 174, "sl_count": 293, "tight_stop_lt_1pct": 80}

## Filter scan (sorted by OOS Avg R)

| Rule | Dev N | Dev WR | Dev AvgR | Dev PF | OOS N | OOS WR | OOS AvgR | OOS PF |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| fresh_fvg | 28 | 35.7% | -0.050 | 0.928 | 17 | 47.1% | 0.608 | 2.077 |
| fresh_fvg_q3 | 28 | 35.7% | -0.050 | 0.928 | 17 | 47.1% | 0.608 | 2.077 |
| double_fib_sweep | 59 | 33.9% | 0.019 | 1.027 | 41 | 43.9% | 0.373 | 1.625 |
| no_fvg | 87 | 41.4% | 0.245 | 1.388 | 58 | 43.1% | 0.366 | 1.596 |
| risk_1_3pct | 187 | 42.8% | 0.226 | 1.371 | 108 | 41.7% | 0.339 | 1.548 |
| quality_stack | 93 | 41.9% | 0.224 | 1.364 | 59 | 42.4% | 0.332 | 1.544 |
| three_confluence | 113 | 43.4% | 0.238 | 1.390 | 76 | 40.8% | 0.316 | 1.494 |
| sweep_double | 92 | 34.8% | -0.025 | 0.964 | 63 | 42.9% | 0.311 | 1.505 |
| double_fib_risk | 98 | 40.8% | 0.184 | 1.293 | 65 | 41.5% | 0.299 | 1.482 |
| risk_ge_1pct | 224 | 42.0% | 0.213 | 1.348 | 139 | 40.3% | 0.284 | 1.452 |
| double_fib_fvgq | 116 | 41.4% | 0.264 | 1.422 | 79 | 40.5% | 0.247 | 1.388 |
| fvg_q4 | 80 | 42.5% | 0.202 | 1.324 | 58 | 39.7% | 0.246 | 1.384 |
| sweep | 110 | 33.6% | -0.067 | 0.907 | 75 | 38.7% | 0.215 | 1.327 |
| fib | 197 | 41.1% | 0.241 | 1.383 | 133 | 37.6% | 0.201 | 1.300 |
| premium_50 | 115 | 45.2% | 0.413 | 1.706 | 90 | 36.7% | 0.186 | 1.274 |
| double_fib | 154 | 43.5% | 0.309 | 1.510 | 105 | 38.1% | 0.179 | 1.269 |
| double | 232 | 43.1% | 0.253 | 1.410 | 149 | 38.3% | 0.174 | 1.260 |
| reject_08 | 278 | 40.3% | 0.178 | 1.277 | 163 | 36.8% | 0.166 | 1.243 |
| near_4h_1atr | 297 | 40.7% | 0.184 | 1.289 | 185 | 36.8% | 0.150 | 1.221 |
| near_1d_15atr | 297 | 40.7% | 0.184 | 1.289 | 185 | 36.8% | 0.150 | 1.221 |
| fvg_q3 | 131 | 40.5% | 0.127 | 1.198 | 81 | 37.0% | 0.120 | 1.178 |
| reject_10 | 215 | 38.6% | 0.127 | 1.192 | 126 | 32.5% | 0.054 | 1.074 |
| neck_accept_75 | 125 | 36.8% | 0.051 | 1.075 | 73 | 34.2% | 0.037 | 1.052 |
| neck_accept_50 | 175 | 41.7% | 0.207 | 1.329 | 105 | 33.3% | 0.010 | 1.013 |
| neck_close_valid | 116 | 37.9% | 0.089 | 1.133 | 77 | 33.8% | -0.017 | 0.975 |
| double_fib_neck | 73 | 45.2% | 0.390 | 1.659 | 53 | 32.1% | -0.055 | 0.924 |
| premium_62 | 62 | 41.9% | 0.424 | 1.683 | 47 | 25.5% | -0.110 | 0.862 |

## Interpretation rules

- Do not promote a filter from full-sample performance alone.
- Prefer conditions that improve both dev and OOS Avg R/PF with useful sample size.
- FVG quality is contextual: displacement, BOS, prior sweep, freshness, fill depth, and acceptance are scored separately.
- `eventual_target_after_stop` distinguishes direction failures from stop-placement/timing failures.
- This pass does not change entries; it identifies candidates for a later frozen v3 entry rule.
