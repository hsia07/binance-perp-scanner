# v3.8 Locked Temporal Stability + Forward Paper Gate

The v3.7 score and risk tiers are frozen. No tuning occurs here.
Historical v3.8 results are **not untouched validation** because v3.6 already inspected this period.

## Overall

Baseline: `{"avg_r": 0.07301768432885143, "max_dd_r": 47.0955190645111, "median_r": -1.0469633511559646, "n": 498, "pf": 1.108007207816251, "sum_r": 36.362806795768066, "win_rate": 0.3654618473895582}`

Allocated: `{"active_signals": 498, "avg_r_per_allocated_r": 0.15369615070900083, "avg_r_per_signal": 0.05374735872685238, "exposure_r": 174.14999999999986, "full_risk_equivalent_trades": 174.14999999999986, "max_dd_r": 12.049529827839859, "pf": 1.2349909557479697, "signals": 498, "sum_r": 26.766184645972476}`

## Corrected causal audit

`{"duplicate_timestamp_group_count": 17, "interpretation": "Same-timestamp rows are not future leakage. They are tracked separately and were excluded from each other's causal percentile history in v3.7.", "rows_in_duplicate_timestamp_groups": 48, "same_timestamp_pair_count_expected": 66, "same_timestamp_pair_count_matches": true, "same_timestamp_prior_pairs": 66, "strict_future_timestamp_leakage": 0}`

## Retrospective sanity checks

`{"core_years_favorable_positive": {"pass": true, "threshold": 2, "value": 2}, "overall_allocated_pf": {"pass": true, "threshold": 1.2, "value": 1.2349909557479697}, "overall_dd_ratio_vs_baseline": {"pass": true, "threshold_max": 0.35, "value": 0.25585299975852266}, "rolling_180d_high_minus_low_positive_fraction": {"eligible_windows": 35, "pass": true, "threshold": 0.6, "value": 0.8571428571428571}, "rolling_180d_positive_allocated_sum_fraction": {"eligible_windows": 36, "pass": false, "threshold": 0.6, "value": 0.5277777777777778}, "strict_future_timestamp_leakage": {"pass": true, "threshold": 0, "value": 0}}`

Diagnostic pass: **False**. Passing only means 'continue forward paper'; it is not live approval.

## STRONG anomaly monitor

`{"avg_r": -0.16986435357290974, "max_dd_r": 6.449149761655577, "median_r": -1.064000676504165, "n": 13, "pf": 0.7939372242826522, "sum_r": -2.2082365964478265, "win_rate": 0.23076923076923078}`

## Forward paper gate (frozen before new observations)

`{"all_metrics_net_of": ["fees", "slippage", "funding"], "avg_r_per_allocated_r_min": 0.15, "critical_execution_integrity_failures_max": 0, "favorable_min_closed_trades_for_check": 25, "favorable_raw_pf_min_when_checkable": 1.2, "fill_observation_coverage_min": 0.98, "high_score_minus_low_score_observed_avg_r_must_be_positive": true, "market_data_completeness_min": 0.995, "max_drawdown_r_max": 10.0, "minimum_calendar_days": 90, "minimum_closed_trades": 75, "net_pf_min": 1.25, "promotion_meaning": "Passing permits tiny-capital guarded live pilot only; it does not authorize unrestricted autonomous trading.", "strong_avg_r_min_when_checkable": 0.0, "strong_min_closed_trades_for_check": 25}`

## Limitations

- Current-universe survivorship bias remains in historical results because delisted historical perpetuals are not fully represented.
- Funding and open interest remain excluded from the frozen v1 score because full-history coverage is incomplete.
- Historical v3.8 windows are stability diagnostics, not untouched validation, because v3.6 discovery inspected the same overall period.
