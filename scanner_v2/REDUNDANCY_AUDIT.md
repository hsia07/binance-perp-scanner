# V2 Feature Redundancy Audit (Design)

This is a design document, not a computed correlation study — no historical
outcome data exists yet to compute one honestly (see `schema.py`'s
forward-validation hooks, all `None` this milestone). Fabricating a
correlation matrix from imagined numbers would violate the "don't fake
results" instruction. This documents *known-by-construction* redundancy and
the structural mitigation already in the scoring code (`scoring.py`).

## Known-correlated features

**Within PRICE family** (`momentum`, `rs_rank_signed`, `breakout_proximity_signed`):
these three are expected to be positively correlated by construction — a
symbol with a large positive 24h `priceChangePercent` (high `momentum`) is
mechanically likely to also rank high cross-sectionally (high `rs_rank`)
and to be trading near its own 24h high (high `breakout_proximity`), since
all three are different views of "this symbol went up a lot today."

**Mitigation:** `scoring.py::price_component` sums the three sub-features
(each already individually clipped to ±10) and then clips the *sum* to
`FAMILY_CAP_PRICE` (default ±20, i.e. at most 2 of the 3 features' full
individual magnitude can combine). This prevents the exact failure mode
named in the task: three correlated features triple-stacking into a fake
high-conviction score. It does not eliminate the correlation — it caps its
consequence.

## Less-correlated, but not independent

`volume_rank_bonus` and `volatility_bonus` (range_pct) are structurally
kept out of the directional sum entirely — they are confirmation
*multipliers* (`1 + bonus`, both bonuses ≥ 0) applied to `price_component`,
never summed alongside it. This is itself a redundancy mitigation: a
volume/volatility feature that happened to correlate with PRICE momentum
cannot double-count as a second directional vote, because it structurally
isn't a vote — it can only amplify a direction the PRICE family already
established, never create one on its own (tested directly: PRICE-family
`None` ⇒ multiplier is never applied, see `scoring.compute_scores`).

`funding_tilt` and `regime_tilt` are additive, but capped small
(`CAP_FUNDING_TILT`, `CAP_REGIME_TILT`, default ±3 each) and — per
`config.V2_CANDIDATE_THRESHOLD > CAP_FUNDING_TILT + CAP_REGIME_TILT` — are
structurally incapable of reaching candidate status without a nonzero
PRICE-driven `core`. Whether funding and 24h price momentum are
*themselves* correlated in real market data (e.g. strong up-moves often
coincide with rising positive funding) is a real, open empirical question
this document does not claim to answer — the structural cap bounds the
*consequence* of that correlation regardless of its magnitude.

## What this document does NOT claim

- It does not claim the caps are *correctly calibrated* — they are
  order-of-magnitude, documented assumptions (see `config.py` docstrings),
  not fit to any outcome data.
- It does not claim V2's candidates have positive expected value, before or
  after fees/slippage/funding.
- A real, computed feature-correlation study (e.g. Pearson correlation of
  each feature's daily cross-sectional values over N historical shadow
  runs) should be built once `schema.py`'s forward-validation hooks have
  accumulated enough real snapshots — explicitly out of scope this round.
