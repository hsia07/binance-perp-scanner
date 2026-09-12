# v3.6 2024 Regime Autopsy

Research-only. Exact frozen trade rows; no Entry/SL/TP/allocation tuning.

## Trade groups

```json
{
  "2024_all": {
    "avg_r": -0.19750274729593525,
    "max_dd_r": 30.590898986647474,
    "median_r": -1.0543950888978977,
    "pf": 0.7425287400573783,
    "sum_r": -23.897832422808147,
    "trades": 121,
    "win_rate": 0.2809917355371901
  },
  "2024_losers": {
    "avg_r": -1.0668675372117664,
    "max_dd_r": 92.81747573742369,
    "median_r": -1.0655772616984402,
    "pf": 0.0,
    "sum_r": -92.81747573742369,
    "trades": 87,
    "win_rate": 0.0
  },
  "2024_winners": {
    "avg_r": 2.027048332782809,
    "max_dd_r": 0.0,
    "median_r": 1.8607354565054708,
    "pf": null,
    "sum_r": 68.9196433146155,
    "trades": 34,
    "win_rate": 1.0
  },
  "2025_2026_all": {
    "avg_r": 0.17711258422095946,
    "max_dd_r": 18.263650460099125,
    "median_r": -1.0450969446229044,
    "pf": 1.2753803953929488,
    "sum_r": 63.05207998266156,
    "trades": 356,
    "win_rate": 0.3960674157303371
  },
  "2025_2026_losers": {
    "avg_r": -1.0649468633123986,
    "max_dd_r": 228.96357561216573,
    "median_r": -1.0639385810199937,
    "pf": 0.0,
    "sum_r": -228.96357561216573,
    "trades": 215,
    "win_rate": 0.0
  },
  "2025_2026_winners": {
    "avg_r": 2.0710330184030306,
    "max_dd_r": 0.0,
    "median_r": 1.864036130964642,
    "pf": null,
    "sum_r": 292.01565559482725,
    "trades": 141,
    "win_rate": 1.0
  },
  "all": {
    "avg_r": 0.07301768432885143,
    "max_dd_r": 47.0955190645111,
    "median_r": -1.0469633511559646,
    "pf": 1.108007207816251,
    "sum_r": 36.362806795768066,
    "trades": 498,
    "win_rate": 0.3654618473895582
  }
}
```

## Largest 2024 vs 2025-2026 context differences

| Rank | Feature | abs(SMD) | SMD 2024-2526 | mean diff | bootstrap 95% CI |
|---:|---|---:|---:|---:|---|
| 1 | pump_top10pct_symbol_share_14d | 1.352 | -1.352 | -0.069423 | [-0.080176, -0.058632] |
| 2 | pump_continuation_rate_14d | 1.321 | -1.321 | -0.117824 | [-0.136516, -0.100618] |
| 3 | median_pump_return_14d | 0.676 | -0.676 | -0.008102 | [-0.010120, -0.006431] |
| 4 | p90_pump_return_14d | 0.564 | -0.564 | -0.133862 | [-0.169900, -0.101734] |
| 5 | median_quotevol_ratio_24h_to_30d | 0.538 | 0.538 | 0.335791 | [0.209980, 0.457837] |
| 6 | median_alt_corr_btc_7d | 0.367 | -0.367 | -0.046020 | [-0.073179, -0.018401] |
| 7 | breadth_7d_gt10 | 0.324 | 0.324 | 0.088541 | [0.027172, 0.148826] |
| 8 | pump_symbol_hhi_14d | 0.253 | -0.253 | -0.007994 | [-0.014454, -0.001185] |
| 9 | median_alt_beta_7d | 0.253 | -0.253 | -0.093190 | [-0.169088, -0.016145] |
| 10 | pump_active_symbols_14d | 0.234 | -0.234 | -3.220007 | [-5.782849, -0.625731] |
| 11 | dispersion_24h | 0.232 | -0.232 | -0.007320 | [-0.013204, -0.001671] |
| 12 | breadth_24h_gt3 | 0.206 | 0.206 | 0.061967 | [-0.005558, 0.129346] |

## Interpretation rules

- Large effect size is descriptive evidence, not a trading gate.
- Outcome-selected comparisons are diagnostic only and especially prone to overfit.
- A useful candidate should also show coherent quartile behavior across 2024, 2025 and 2026.
- Funding/OI were excluded because full-history availability is insufficient.
- Current-universe survivorship bias remains.
- Any candidate feature set must be frozen separately before untouched/forward validation.
