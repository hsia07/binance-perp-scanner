# v3.4 Market Behavior Regime

Frozen v3.2 Candidate A trades; no entry/SL/TP tuning.

## Pre-specified regime v1

- MR_STRONG: reversal >=55%, continuation <=30%, BTC 7d range <=20%.
- MOMENTUM_DOMINANT: reversal <40% OR continuation >45% OR BTC 7d range >20%.
- MR_NEUTRAL: otherwise.
- INSUFFICIENT: <20 resolved pump events in prior 14d.

## Baseline

{"avg_r": 0.07301768432885143, "max_dd_r": 47.0955190645111, "max_losing_streak": 9, "pf": 1.108007207816251, "sum_r": 36.362806795768066, "trades": 498, "win_rate": 0.3654618473895582}

## Regimes

### MR_STRONG

{"by_year": {"2023": {"trades": 0}, "2024": {"avg_r": 2.2890413931535765, "max_dd_r": 0.0, "max_losing_streak": 0, "pf": null, "sum_r": 2.2890413931535765, "trades": 1, "win_rate": 1.0}, "2025": {"avg_r": 0.8198446387346853, "max_dd_r": 1.0689702261488483, "max_losing_streak": 1, "pf": 3.300844173242276, "sum_r": 2.4595339162040557, "trades": 3, "win_rate": 0.6666666666666666}, "2026": {"trades": 0}}, "full": {"avg_r": 1.187143827339408, "max_dd_r": 1.0689702261488483, "max_losing_streak": 1, "pf": 5.442196043630891, "sum_r": 4.748575309357632, "trades": 4, "win_rate": 0.75}, "older_history": {"avg_r": 1.187143827339408, "max_dd_r": 1.0689702261488483, "max_losing_streak": 1, "pf": 5.442196043630891, "sum_r": 4.748575309357632, "trades": 4, "win_rate": 0.75}, "recent_365d": {"trades": 0}}

### MR_NEUTRAL

{"by_year": {"2023": {"avg_r": 0.31048288502104826, "max_dd_r": 1.073373620336613, "max_losing_streak": 1, "pf": 1.5785178229434778, "sum_r": 0.6209657700420965, "trades": 2, "win_rate": 0.5}, "2024": {"avg_r": 0.2634648096430732, "max_dd_r": 2.178714853774572, "max_losing_streak": 2, "pf": 1.388365098227544, "sum_r": 2.1077184771445854, "trades": 8, "win_rate": 0.375}, "2025": {"avg_r": 0.403436628226047, "max_dd_r": 5.264522991981682, "max_losing_streak": 5, "pf": 1.7149630672670424, "sum_r": 6.051549423390705, "trades": 15, "win_rate": 0.4666666666666667}, "2026": {"avg_r": 0.3267413277992188, "max_dd_r": 7.131564119197069, "max_losing_streak": 6, "pf": 1.5842436565203915, "sum_r": 13.069653111968755, "trades": 40, "win_rate": 0.475}}, "full": {"avg_r": 0.33615210434686366, "max_dd_r": 7.131564119197066, "max_losing_streak": 6, "pf": 1.5852405269121486, "sum_r": 21.849886782546147, "trades": 65, "win_rate": 0.46153846153846156}, "older_history": {"avg_r": 0.6288914232039652, "max_dd_r": 2.178714853774572, "max_losing_streak": 2, "pf": 2.168731905637484, "sum_r": 10.062262771263441, "trades": 16, "win_rate": 0.5}, "recent_365d": {"avg_r": 0.2405637553322999, "max_dd_r": 7.131564119197073, "max_losing_streak": 6, "pf": 1.4103564730835427, "sum_r": 11.787624011282698, "trades": 49, "win_rate": 0.4489795918367347}}

### MOMENTUM_DOMINANT

{"by_year": {"2023": {"avg_r": -0.2091450035471463, "max_dd_r": 7.8890914108088985, "max_losing_streak": 7, "pf": 0.7164541937228208, "sum_r": -2.7188850461129013, "trades": 13, "win_rate": 0.3076923076923077}, "2024": {"avg_r": -0.24740393057207155, "max_dd_r": 30.379766455201565, "max_losing_streak": 9, "pf": 0.6801741578243086, "sum_r": -26.22481664063957, "trades": 106, "win_rate": 0.27358490566037735}, "2025": {"avg_r": 0.021975631644068863, "max_dd_r": 26.291892880757135, "max_losing_streak": 12, "pf": 1.0313824686559765, "sum_r": 2.7909052187967385, "trades": 127, "win_rate": 0.3464566929133858}, "2026": {"avg_r": 0.23393392263044005, "max_dd_r": 12.413480565057633, "max_losing_streak": 9, "pf": 1.371532036505178, "sum_r": 39.76876684717481, "trades": 170, "win_rate": 0.40588235294117647}}, "full": {"avg_r": 0.03273069802696891, "max_dd_r": 60.405800932205594, "max_losing_streak": 12, "pf": 1.047350348342172, "sum_r": 13.61597037921908, "trades": 416, "win_rate": 0.35096153846153844}, "older_history": {"avg_r": -0.31420633045287505, "max_dd_r": 60.405800932205594, "max_losing_streak": 12, "pf": 0.6064826894981424, "sum_r": -53.415076176988734, "trades": 170, "win_rate": 0.2529411764705882}, "recent_365d": {"avg_r": 0.2724839290902757, "max_dd_r": 12.413480565057636, "max_losing_streak": 9, "pf": 1.441515338347957, "sum_r": 67.03104655620783, "trades": 246, "win_rate": 0.4186991869918699}}

### INSUFFICIENT

{"by_year": {"2023": {"avg_r": -0.11558691466909636, "max_dd_r": 4.226887372914087, "max_losing_streak": 4, "pf": 0.8359261965533628, "sum_r": -0.6935214880145784, "trades": 6, "win_rate": 0.3333333333333333}, "2024": {"avg_r": -0.34496260874445767, "max_dd_r": 3.2481712701193373, "max_losing_streak": 3, "pf": 0.6162206727913544, "sum_r": -2.069775652466746, "trades": 6, "win_rate": 0.16666666666666666}, "2025": {"avg_r": -1.0883285348734981, "max_dd_r": 1.0883285348734981, "max_losing_streak": 1, "pf": 0.0, "sum_r": -1.0883285348734981, "trades": 1, "win_rate": 0.0}, "2026": {"trades": 0}}, "full": {"avg_r": -0.2962788981042171, "max_dd_r": 5.727443585840668, "max_losing_streak": 4, "pf": 0.6403158713126853, "sum_r": -3.851625675354822, "trades": 13, "win_rate": 0.23076923076923078}, "older_history": {"avg_r": -0.2962788981042171, "max_dd_r": 5.727443585840668, "max_losing_streak": 4, "pf": 0.6403158713126853, "sum_r": -3.851625675354822, "trades": 13, "win_rate": 0.23076923076923078}, "recent_365d": {"trades": 0}}

## Bootstrap

{"non_momentum_minus_momentum": {"iterations": 5000, "n_a": 82, "n_b": 416, "observed_diff": 0.24466974607728656, "p2_5": -0.11999299802358082, "p50": 0.23885681868533012, "p97_5": 0.607304303286541}, "strong_minus_non_strong": {"iterations": 5000, "n_a": 4, "n_b": 494, "observed_diff": 1.1231474073264314, "p2_5": -0.396418228817743, "p50": 1.1646474911886562, "p97_5": 2.1356563840192275}}

## Pre-specified allocation v1

{"avg_r": 0.031472929117732334, "max_dd_r": 3.565782059598538, "max_losing_streak": 97, "pf": 1.7941422581601825, "sum_r": 15.673518700630696, "trades": 498, "win_rate": 0.06626506024096386}

## Caveats

1. Exploratory multiple-hypothesis regime research; do not promote a best-looking result directly.
2. Current-universe survivorship bias remains.
3. 1h OHLC cannot resolve intrabar ordering; same-bar reversal+continuation is classified continuation.
4. Next step, if a stable pattern appears, is to freeze one regime definition and validate it separately.
