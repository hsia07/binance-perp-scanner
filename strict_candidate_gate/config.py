"""strict_candidate_gate configuration. Every threshold here is either (a)
imported from an existing, already-production, non-outcome-tuned constant
with a citation, or (b) a new constant labeled with its operational/hygiene
justification - never chosen or tuned from Stage1 V2's accumulating
forward-outcome data (scanner_v2/calibration/ is never imported here).

Two checks the spec explicitly permits skipping rather than faking are left
NOT_IMPLEMENTED below, with the audit citation for why no defensible
non-alpha number exists in this repo today.
"""

import os

from scanner import config as scanner_config
from scanner_v2 import config as scanner_v2_config

# --- Reused from existing production config (cited, not reinvented) ---
# scanner_v2/config.py:16 - "SPREAD_VETO_BPS ... NOT tuned to produce any
# particular candidate count" (see that file's own top-of-file docstring).
SPREAD_VETO_BPS = scanner_v2_config.SPREAD_VETO_BPS

# scanner/config.py:22-23 - Decision Gate's own RR/geometry gate, already
# in production use for V1 candidates.
MIN_RR = scanner_config.MIN_RR
MAX_PRICE_DISTANCE_ATR = scanner_config.MAX_PRICE_DISTANCE_ATR

# --- New operational/hygiene constants (pipeline semantics, not alpha) ---

# runner.py runs on an hourly schedule; a candidate more than 3 cycles old
# is operationally stale for a system built around hourly refresh - this is
# a pipeline-timing fact, not a tuned trading threshold.
MAX_CANDIDATE_AGE_MS = int(os.getenv("SCG_MAX_CANDIDATE_AGE_MS", str(3 * 3_600_000)))

# Per-run routing-admission budget: how many candidates this run will pay
# the cost of building an ai_market_context snapshot for. Deliberately kept
# well under ai_market_context's own AMC_MAX_FETCHES_PER_RUN=50-per-build
# cap (see ai_market_context/rate_limit.py) purely to bound one run's total
# wall-clock/API load - an operational ceiling, not an alpha selection.
MAX_CONTEXT_BUILDS_PER_RUN = int(os.getenv("SCG_MAX_CONTEXT_BUILDS_PER_RUN", "25"))

def get_duplicate_log_path() -> str:
    """Resolved fresh on every call from scanner_config.ARTIFACTS_DIR -
    deliberately NOT a module-level constant frozen at import time.
    TEST_PRODUCTION_STORE_LEAK_FIX_M1: a frozen constant would not track a
    test's later monkeypatch.setattr(scanner_config, "ARTIFACTS_DIR",
    tmp_path) - exactly the bug that let a test-built ScannerRunner's real
    Step 8b gate write leak to the real production dedupe store even
    though its candidate-events write correctly followed the redirected
    ARTIFACTS_DIR (see BUSDT_EARLY_GATE_PATH_TRACE_M1). Resolving live
    keeps the gate store following the same artifact-root context as the
    candidate store automatically, with no per-test opt-in required."""
    return os.path.join(scanner_config.ARTIFACTS_DIR, "strict_candidate_gate_seen_ids.jsonl")

# --- Explicitly NOT_IMPLEMENTED (per spec Part H/L's own "if no defensible
# non-alpha threshold exists, do not invent one" allowance) ---
#
# Symbol/direction cooldown: the only existing cross-time dedupe window in
# this repo is scanner_v2/calibration/dedupe.py's DEDUPE_WINDOW_HOURS=4,
# which is explicitly an OFFLINE calibration-analysis artifact (grouping
# historical events for outcome measurement), never wired into any live
# candidate path. Reusing it here for a live cooldown would be inventing a
# new live-path meaning for a number that was never chosen for that
# purpose - so this is left NOT_IMPLEMENTED rather than repurposed.
SYMBOL_DIRECTION_COOLDOWN_MS = None

# Market activity / dead-market threshold: audited scanner/config.py and
# scanner_v2/config.py in full - no existing non-alpha volume/activity
# constant exists anywhere in this repo (the two volume literals that do
# exist, stage1.py's 1_000_000_000 trigger and decision_gate.py's
# 500_000_000 scoring bonus, are both alpha-flavored trigger/scoring logic,
# not defensible liquidity-hygiene thresholds). Left NOT_IMPLEMENTED.
MARKET_ACTIVITY_MIN_QUOTE_VOLUME = None
