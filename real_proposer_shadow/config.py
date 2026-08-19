"""real_proposer_shadow configuration. Mirrors scanner/config.py's exact
pattern: load_dotenv() once at import, plain module-level constants via
os.getenv immediately cast to the target type. "RPS_" prefixed to avoid
collision with any other package's env vars.
"""

import os
from dotenv import load_dotenv

from scanner import config as scanner_config

load_dotenv()

# Default OFF - ships wired-in but inert until the user deliberately opts
# in. This is the first milestone capable of automatic, unsupervised,
# real-cost OpenAI API calls on an hourly cron; a silent always-on flip
# the moment this merges would be exactly the kind of unattended real-
# money spend this project's own safety discipline forbids.
SHADOW_PIPELINE_ENABLED = os.getenv("RPS_ENABLED", "false").lower() == "true"

# Deliberately far stricter than strict_candidate_gate's own 25/run
# default - conservative research-safety defaults, not capacity
# requirements, never outcome-tuned. Env-overridable.
MAX_SHADOW_CANDIDATES_PER_RUN = int(os.getenv("RPS_MAX_CANDIDATES_PER_RUN", "2"))
MAX_SHADOW_CANDIDATES_PER_DAY = int(os.getenv("RPS_MAX_CANDIDATES_PER_DAY", "12"))
# A sub-budget: checked IN ADDITION TO, never instead of,
# multi_agent_decision.config.DAILY_OPENAI_BUDGET_USD (which already
# covers the critic's own cost independently as a second, redundant
# safety net).
SHADOW_DAILY_OPENAI_BUDGET_USD = float(os.getenv("RPS_DAILY_OPENAI_BUDGET_USD", "1.00"))

EVENT_LOG_PATH = os.path.join(scanner_config.ARTIFACTS_DIR, "ai_shadow_decision_events.jsonl")
COUNTERFACTUAL_OUTCOMES_PATH = os.path.join(scanner_config.ARTIFACTS_DIR, "stage1_v2_counterfactual_outcomes.jsonl")
MODEL_MANIFEST_PATH = os.path.join(scanner_config.ARTIFACTS_DIR, "ai_decision_experiment_manifest_v1.json")

EXPERIMENT_ID = os.getenv("RPS_EXPERIMENT_ID", "mad_shadow_openai_openai_v1")
