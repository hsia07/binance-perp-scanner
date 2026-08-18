"""Part A - freeze manifest. Hashes the exact V2 scoring-path source files
so later tests can assert they were never touched by this milestone
("先測現在這個 V2 到底有沒有資訊含量,不能一邊看 outcome 一邊改模型").
"""

import hashlib
import subprocess
from pathlib import Path
from typing import Dict

SCANNER_V2_DIR = Path(__file__).parent.parent
REPO_ROOT = SCANNER_V2_DIR.parent

# Only the files that determine V2's score/threshold/candidate decision.
# calibration/ itself is deliberately excluded - it's allowed to grow.
FROZEN_FILES = [
    "config.py",
    "gates.py",
    "features.py",
    "scoring.py",
    "setup_family.py",
    "schema.py",
    "shadow.py",
]

SCHEMA_VERSION = "StageV2ShadowRecordV1"


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _git_commit_hash() -> str:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=str(REPO_ROOT),
            capture_output=True, text=True, timeout=10,
        )
        return out.stdout.strip() if out.returncode == 0 else "UNKNOWN"
    except Exception:
        return "UNKNOWN"


def build_freeze_manifest() -> Dict:
    from . import dedupe
    from .. import config as v2_config

    source_hashes = {
        name: _file_sha256(SCANNER_V2_DIR / name)
        for name in FROZEN_FILES
    }

    config_values = {
        k: getattr(v2_config, k)
        for k in dir(v2_config)
        if k.isupper()
    }

    return {
        "commit_hash": _git_commit_hash(),
        "artifact_schema_version": SCHEMA_VERSION,
        "source_hashes": source_hashes,
        "config_values": config_values,
        "formulas": {
            "price_component": "clip(momentum,-10,10)+clip(rs_rank_signed,-10,10)+clip(breakout_signed,-10,10), then clip(sum, -FAMILY_CAP_PRICE, FAMILY_CAP_PRICE)",
            "confirmation_multiplier": "1 + volume_bonus[0..0.30] + volatility_bonus[0..0.20], bonus*=0.7 if EXECUTION_PENALTY",
            "core": "price_component * confirmation_multiplier",
            "long_score": "max(0,core) + funding_tilt_long[0..3] + regime_tilt_long[0..3]",
            "short_score": "max(0,-core) + funding_tilt_short[0..3] + regime_tilt_short[0..3]",
            "candidate_rule": "max(long_score,short_score) >= V2_CANDIDATE_THRESHOLD and execution_gate != EXECUTION_VETO",
        },
        "dedupe_window_hours": dedupe.DEDUPE_WINDOW_HOURS,
    }


def manifest_hash(manifest: Dict) -> str:
    import json
    return hashlib.sha256(
        json.dumps(manifest, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()
