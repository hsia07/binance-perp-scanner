# Structure Confluence v3.3 Regime Research

Frozen v3.2 trades only. No entry/SL/TP retuning. Regime features are causal and use completed BTC/ETH bars strictly before entry.

## Baseline

{
  "by_year": {
    "2023": {
      "avg_r": -0.13292575067073256,
      "max_dd_r": 5.610577666353139,
      "max_losing_streak": 4,
      "median_r": -1.052053696541674,
      "pf": 0.8125182731420145,
      "sum_r": -2.7914407640853836,
      "trades": 21,
      "win_rate": 0.3333333333333333
    },
    "2024": {
      "avg_r": -0.19750274729593525,
      "max_dd_r": 30.590898986647474,
      "max_losing_streak": 9,
      "median_r": -1.0543950888978977,
      "pf": 0.7425287400573783,
      "sum_r": -23.897832422808147,
      "trades": 121,
      "win_rate": 0.2809917355371901
    },
    "2025": {
      "avg_r": 0.069956575503548,
      "max_dd_r": 18.263650460099125,
      "max_losing_streak": 8,
      "median_r": -1.0502561538222692,
      "pf": 1.1025947617223044,
      "sum_r": 10.21366002351801,
      "trades": 146,
      "win_rate": 0.363013698630137
    },
    "2026": {
      "avg_r": 0.2516115236149693,
      "max_dd_r": 10.28113267411953,
      "max_losing_streak": 9,
      "median_r": -1.0407515553006625,
      "pf": 1.4083019773568302,
      "sum_r": 52.83841995914354,
      "trades": 210,
      "win_rate": 0.41904761904761906
    }
  },
  "full": {
    "avg_r": 0.07301768432885143,
    "max_dd_r": 47.0955190645111,
    "max_losing_streak": 9,
    "median_r": -1.0469633511559646,
    "pf": 1.108007207816251,
    "sum_r": 36.362806795768066,
    "trades": 498,
    "win_rate": 0.3654618473895582
  },
  "older_history": {
    "avg_r": -0.20914218606759852,
    "max_dd_r": 47.0955190645111,
    "max_losing_streak": 9,
    "median_r": -1.059367615024094,
    "pf": 0.7280639372334069,
    "sum_r": -42.455863771722484,
    "trades": 203,
    "win_rate": 0.28078817733990147
  },
  "recent_365d": {
    "avg_r": 0.2671819341270865,
    "max_dd_r": 10.281132674119533,
    "max_losing_streak": 9,
    "median_r": -1.0416320863518795,
    "pf": 1.4365578769307976,
    "sum_r": 78.81867056749054,
    "trades": 295,
    "win_rate": 0.423728813559322
  }
}

## Pre-specified exploratory gates

### avoid_strong_btc_momentum
- kept: N=413, AvgR=0.07824935240862893, PF=1.1158157413139151, DD=43.032826405650866
- excluded: N=85, AvgR=0.04759793236475609, PF=1.070200668542736, DD=16.55730409914608
- bootstrap kept-excluded mean-R diff 95% CI: -0.3307354420097347 .. 0.3802037762885013

### avoid_alt_hot
- kept: N=456, AvgR=0.050940098748684076, PF=1.0744609068856694, DD=53.21464421940971
- excluded: N=42, AvgR=0.3127171849135256, PF=1.5314863238117724, DD=6.480231146263817
- bootstrap kept-excluded mean-R diff 95% CI: -0.7897412830847386 .. 0.21881332365920206

### avoid_strong_or_alt_hot
- kept: N=408, AvgR=0.08540890263196067, PF=1.1268416504161134, DD=40.502976676574654
- excluded: N=90, AvgR=0.01684416135475624, PF=1.0244736475581273, DD=16.55730409914608
- bootstrap kept-excluded mean-R diff 95% CI: -0.27646788487745777 .. 0.41267692656634

### risk_off_only
- kept: N=140, AvgR=0.16587017742121318, PF=1.2622236832405558, DD=12.447820126839847
- excluded: N=358, AvgR=0.036706653510609415, PF=1.0529637248654955, DD=39.50387103055634
- bootstrap kept-excluded mean-R diff 95% CI: -0.16646407857367077 .. 0.4427360010262025

### not_high_vol
- kept: N=411, AvgR=0.11391925366831988, PF=1.1723749911542882, DD=39.10634649471758
- excluded: N=87, AvgR=-0.12020697082656848, PF=0.8392271602138958, DD=19.692407041464
- bootstrap kept-excluded mean-R diff 95% CI: -0.11929979978013713 .. 0.5805175841899124

### not_deep_drawdown
- kept: N=395, AvgR=0.05542146480793156, PF=1.0808731889326006, DD=48.16261593438785
- excluded: N=103, AvgR=0.14049833200616552, PF=1.219324901757858, DD=9.489331488555607
- bootstrap kept-excluded mean-R diff 95% CI: -0.4189378443574601 .. 0.24082814114355325

## Guardrails

- This is exploratory multiple-hypothesis research. Do not promote the best-looking gate from this same run.
- A useful gate should show the same directional effect across multiple calendar-year slices, not only improve the total sample.
- Any candidate gate must be frozen and validated separately before forward paper trading uses it.
- Survivorship bias from the underlying v3.2 universe remains.
- Historical broad alt breadth/funding/OI are intentionally not fabricated where full-horizon data are unavailable.
