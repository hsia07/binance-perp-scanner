"""V2 configuration. Deliberately separate from scanner/config.py - V2 must
never share mutable config state with production Stage1/Decision Gate.

IMPORTANT: none of these values are calibrated against historical forward
returns (no such data exists yet - see schema.py). They are chosen so each
feature family's plausible contribution is the same order of magnitude as
the others, and so funding/regime alone structurally cannot reach candidate
threshold (see the invariant asserted in tests/test_stage1_v2.py). They are
NOT tuned to produce any particular candidate count.
"""

import os

# --- Execution gate thresholds (spread, in basis points) ---
SPREAD_PENALTY_BPS = float(os.getenv("V2_SPREAD_PENALTY_BPS", "15"))
SPREAD_VETO_BPS = float(os.getenv("V2_SPREAD_VETO_BPS", "50"))
EXECUTION_PENALTY_DAMPENING = float(os.getenv("V2_EXECUTION_PENALTY_DAMPENING", "0.7"))

# --- PRICE family: each sub-feature normalized to roughly [-10, 10]
# before summing, then the sum is capped - this is the redundancy
# mitigation for 3 correlated sub-features (see REDUNDANCY_AUDIT.md) ---
CAP_MOMENTUM = float(os.getenv("V2_CAP_MOMENTUM", "10"))
CAP_RS_RANK = float(os.getenv("V2_CAP_RS_RANK", "10"))
CAP_BREAKOUT = float(os.getenv("V2_CAP_BREAKOUT", "10"))
FAMILY_CAP_PRICE = float(os.getenv("V2_FAMILY_CAP_PRICE", "20"))

# --- VOLUME / VOLATILITY: confirmation multipliers only, never
# independently directional. Bounded [0, cap] fractional bonuses. ---
CAP_VOLUME_MULT = float(os.getenv("V2_CAP_VOLUME_MULT", "0.30"))
CAP_VOLATILITY_MULT = float(os.getenv("V2_CAP_VOLATILITY_MULT", "0.20"))
# range_pct (24h high-low / open) that maxes out the volatility bonus.
# Chosen as a round, documented assumption about "high" 24h range for a
# perpetual - not fit to any outcome data.
VOLATILITY_SATURATION_RANGE_PCT = float(os.getenv("V2_VOLATILITY_SATURATION_RANGE_PCT", "0.05"))

# --- POSITIONING (funding) / REGIME: small contrarian/context tilts,
# applied only on top of an already-nonzero PRICE-driven core. ---
CAP_FUNDING_TILT = float(os.getenv("V2_CAP_FUNDING_TILT", "3"))
CAP_REGIME_TILT = float(os.getenv("V2_CAP_REGIME_TILT", "3"))
# Scale factor mapping raw funding_rate (decimal fraction, e.g. 0.006 =
# 0.6%) to the tilt's ±CAP_FUNDING_TILT range. Chosen so the real
# market-wide max observed funding (~0.006 as of 2026-08-18, see M1A_1/V2
# audit) maps close to the full cap - grounded in a measured real value,
# not guessed.
FUNDING_TILT_SCALE = float(os.getenv("V2_FUNDING_TILT_SCALE", "500"))
# BTC 24h priceChangePercent magnitude (in percentage points) that maxes
# out the regime tilt.
REGIME_SATURATION_PCT = float(os.getenv("V2_REGIME_SATURATION_PCT", "5"))

# --- Candidate threshold. Deliberately set above CAP_FUNDING_TILT +
# CAP_REGIME_TILT so those two families can never alone produce a
# candidate - this is a structural invariant, tested directly. ---
V2_CANDIDATE_THRESHOLD = float(os.getenv("V2_CANDIDATE_THRESHOLD", "12"))

assert V2_CANDIDATE_THRESHOLD > CAP_FUNDING_TILT + CAP_REGIME_TILT, (
    "V2_CANDIDATE_THRESHOLD must exceed CAP_FUNDING_TILT + CAP_REGIME_TILT, "
    "otherwise funding+regime alone could reach candidate status"
)
