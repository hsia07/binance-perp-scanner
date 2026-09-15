# v18 factor inventory and expansion screen (2026-09-15)

This is adaptive research evidence. It is not a certification result or a locked v18 factor registry.

## Current search space

- 54 enabled primitive factors: price/volatility 18, market context 11, funding/basis 10, OI/positioning 8, liquidity 7.
- 540 unary templates, 378 threshold templates, 4,293 pair templates, and 8 synthetic-noise templates: 5,219 condition templates total.
- 300 side/stop/take-profit/holding combinations; genomes contain 2-6 AND clauses.
- Each world evaluates only 3,840 genomes, so adding primitives without controlling interactions increases multiple-search freedom faster than compute.

## Redundancy screen

Spearman correlation was measured on a deterministic 75,119-row stride sample of the corrected eligible Development universe. Minimum sampled coverage was 99.72%; no primitive had zero variance. Eleven pairs had absolute correlation at least 0.90. Strongest pairs were:

- breadth_24h_positive vs median_ret_24h: +0.9818
- breadth_7d_positive vs median_ret_7d: +0.9794
- median_daily_quotevol_7d vs quotevol_7d: +0.9729
- breadth_24h_positive vs breadth_24h_gt3pct: +0.9600
- quotevol_6h vs quotevol_24h: +0.9567
- open_interest_change_24h vs oi_change_24h_percentile: +0.9541
- realized_vol_24h vs atr14_1h_pct: +0.9056

Correlation alone does not authorize deletion. Each proposed removal must preserve a causal representative and pass deterministic registry tests.

## Proposed additions

Add at most eight primitives that create missing economic families instead of more return lookbacks:

1. rolling BTC beta (7d)
2. rolling BTC correlation (7d)
3. BTC-beta residual return (24h)
4. causal trend slope (72h)
5. realized-volatility term structure (6h / 7d)
6. volatility-of-volatility (7d)
7. price/OI divergence (24h)
8. funding-change or funding-volatility (7d)

Prune or disable approximately five redundant representatives after an audit, giving about 57 primitives net. With unrestricted pairs that is 5,765 templates, only 10.5% above the current 5,219. Prefer an economic interaction whitelist (price x OI, price x funding, regime x asset) so the template count does not grow quadratically.

## Admission gates

Every added primitive must have input timestamps no later than the anchor, at least 99% finite Development coverage, no outcome-derived fields, deterministic calculation tests, identical Real/Null/Fake treatment, a declared family and complexity cost, and a point-in-time reconstruction path. Listing age and coverage flags remain forbidden as alpha.
