"""Machine-readable model/prompt/experiment manifest (Part F + Part T,
combined into one object/artifact). Freeze-on-first-write to
artifacts/ai_decision_experiment_manifest_v1.json; every subsequent call
compares field-for-field against the in-code manifest - ANY mismatch is a
hard stop, so a prompt/model swap can only ever take effect via a
deliberately bumped new experiment version, never a silent edit.
"""

import json
import os
from datetime import datetime, timezone
from typing import Dict, Optional

from ai_market_context import schema as amc_schema
from multi_agent_decision import config as mad_config
from multi_agent_decision import hashing as mad_hashing
from multi_agent_decision import pricing as mad_pricing
from multi_agent_decision import prompts as mad_prompts
from strict_candidate_gate import hashing as scg_hashing

from . import config

MODEL_MANIFEST_VERSION = "v1"


def _build_manifest() -> Dict:
    manifest = {
        "manifest_version": MODEL_MANIFEST_VERSION,
        "experiment_id": config.EXPERIMENT_ID,
        # Fixed, not regenerated each call - the manifest describes when
        # THIS experiment version was frozen, not "now".
        "started_at": "2026-08-19T00:00:00Z",
        "proposer_provider": "OPENAI",
        "proposer_model": mad_config.OPENAI_MODEL,
        "proposer_temperature": mad_config.OPENAI_TEMPERATURE,
        "proposer_prompt_version": mad_prompts.PROPOSER_PROMPT_VERSION,
        "proposer_prompt_hash": mad_prompts.PROPOSER_PROMPT_HASH,
        "critic_provider": "OPENAI",
        "critic_model": mad_config.OPENAI_MODEL,
        "critic_temperature": mad_config.OPENAI_TEMPERATURE,
        "critic_blind_prompt_version": mad_prompts.CRITIC_BLIND_PROMPT_VERSION,
        "critic_blind_prompt_hash": mad_prompts.CRITIC_BLIND_PROMPT_HASH,
        "critic_review_prompt_version": mad_prompts.CRITIC_REVIEW_PROMPT_VERSION,
        "critic_review_prompt_hash": mad_prompts.CRITIC_REVIEW_PROMPT_HASH,
        # MODEL_FAMILY_DIVERSITY (Part P): proposer and critic are the
        # SAME provider this round - never to be conflated with a real
        # Claude-proposer/GPT-critic cohort. Must be explicitly relabeled
        # (and a new experiment_id minted) before that claim could ever
        # be made.
        "model_family_diversity": "SAME_PROVIDER",
        "multi_agent_decision_schema_version": mad_hashing.SCHEMA_VERSION,
        "strict_candidate_gate_schema_version": scg_hashing.SCHEMA_VERSION,
        "ai_market_context_schema_version": amc_schema.SCHEMA_VERSION,
        "real_proposer_shadow_schema_version": "real_proposer_shadow_v1",
        "pricing_config_version": mad_pricing.PRICING_TABLE_VERSION,
    }
    manifest["manifest_id"] = "rps_manifest_" + mad_hashing.sha256_hex(
        mad_hashing.canonical_json_bytes(manifest)
    )[:32]
    return manifest


MODEL_MANIFEST = _build_manifest()


def verify_manifest_unchanged(path: Optional[str] = None) -> bool:
    """Freeze-on-first-write: if the artifact doesn't exist yet, write
    MODEL_MANIFEST and return True. On every subsequent call, compare
    field-for-field (excluding nothing - the whole manifest must match)
    against the on-disk frozen copy. Any mismatch returns False - callers
    must treat that as a hard stop (zero provider calls this run)."""
    path = path or config.get_model_manifest_path()
    if not os.path.exists(path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(MODEL_MANIFEST, f, indent=2, sort_keys=True)
        return True
    with open(path, "r", encoding="utf-8") as f:
        on_disk = json.load(f)
    return on_disk == MODEL_MANIFEST
