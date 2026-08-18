"""strict_candidate_gate - a deterministic, hard-veto ELIGIBILITY/ROUTING
gate sitting between candidate generation (Stage1 V1 / Stage1 V2 shadow) and
the expensive ai_market_context builder / any future AI decision stage.

Answers exactly one question: "is this candidate worth passing to the next
(future, not-yet-built) AI decision stage?" It never answers "will it go
up?", "LONG or SHORT?", or anything an AI/human trader would call a trading
decision - no BUY/SELL/confidence/size/stop/take-profit field exists
anywhere in its output, enforced by a dedicated test.

Absolute research boundary: no threshold in this package is ever chosen or
tuned from Stage1 V2's accumulating forward-outcome data (see
scanner_v2/calibration/, which this package never reads). Every threshold
either cites an existing production constant (scanner.config,
scanner_v2.config) or is a plainly-labeled operational/hygiene constant; a
handful of checks the spec explicitly allows to be skipped rather than
faked are marked NOT_IMPLEMENTED (see config.py) instead of inventing an
unvalidated number.

Never modifies decision_snapshot/, scanner_v2/ (core or calibration/), or
ai_market_context/ - only ever reads their already-produced dicts or
imports their pure functions/utilities read-only. Never imports an LLM SDK
or a BingX client - enforced by a static AST-import test, same pattern
already used by decision_snapshot/scanner_v2/ai_market_context.
"""

from .gate import evaluate_candidate
from .hashing import SCHEMA_VERSION
from . import reason_codes

__all__ = ["evaluate_candidate", "SCHEMA_VERSION", "reason_codes"]
