"""multi_agent_decision configuration. Mirrors scanner/config.py's exact
pattern: load_dotenv() once at import, plain module-level constants via
os.getenv immediately cast to the target type. All "MAD_" prefixed to
avoid collision with any other package's env vars.

OPENAI_API_KEY is read from the environment only - never given a string
default, never logged, never written to any artifact or the audit log
(enforced by audit.py's own guard before every write).
"""

import os
from dotenv import load_dotenv

load_dotenv()

PROPOSER_PROVIDER = os.getenv("MAD_PROPOSER_PROVIDER", "MOCK")  # MOCK | ANTHROPIC | REPLAY
CRITIC_PROVIDER = os.getenv("MAD_CRITIC_PROVIDER", "OPENAI")    # OPENAI | REPLAY

OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")  # no default - absence is a real, checkable state
OPENAI_MODEL = os.getenv("MAD_OPENAI_MODEL", "gpt-4o-mini")
OPENAI_TIMEOUT_SECONDS = float(os.getenv("MAD_OPENAI_TIMEOUT_SECONDS", "30"))
OPENAI_MAX_RETRIES = int(os.getenv("MAD_OPENAI_MAX_RETRIES", "2"))
# Fixed, not caller-adjustable per call (Part G: "temperature/response mode
# 明確固定") - a stable, low-temperature setting for a structured
# risk-review task, not tuned per request.
OPENAI_TEMPERATURE = float(os.getenv("MAD_OPENAI_TEMPERATURE", "0"))

# Conservative research-safety defaults, not capacity requirements -
# env-overridable. Chosen to bound real API spend for a research project,
# not calibrated to any usage forecast.
MAX_CRITIC_CALLS_PER_HOUR = int(os.getenv("MAD_MAX_CRITIC_CALLS_PER_HOUR", "20"))
MAX_CRITIC_CALLS_PER_DAY = int(os.getenv("MAD_MAX_CRITIC_CALLS_PER_DAY", "100"))
DAILY_OPENAI_BUDGET_USD = float(os.getenv("MAD_DAILY_OPENAI_BUDGET_USD", "5.00"))

from scanner import config as _scanner_config

AUDIT_LOG_PATH = os.path.join(_scanner_config.ARTIFACTS_DIR, "multi_agent_decisions.jsonl")
