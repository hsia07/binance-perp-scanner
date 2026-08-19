"""Real OpenAI Proposer adapter (REAL_PROPOSER_SHADOW_M1, Part B) - the
same provider abstraction as OpenAICriticProvider, structurally mirrored.
API key from config.py (env only). Structured JSON output PLUS mandatory
contracts-shape re-validation - never trusted blindly. Any of {timeout,
HTTP error, rate limit, malformed JSON, schema-invalid} maps to a
PROPOSER_* fail-closed code, never a silent fallback to PROPOSE.

`transport` is injectable exactly like OpenAICriticProvider's, for the
identical fake-network testing reason. TransportTimeout/RateLimit/
HTTPError are imported from .openai_critic (not redefined) so the two
providers' retry semantics can never drift apart.
"""

import json as json_module
import time
from typing import Callable, Dict, Optional, Tuple

from .. import config as mad_config
from .. import reason_codes as rc
from .base import ProposerProvider, RawProviderResult
from .openai_critic import TransportHTTPError, TransportRateLimit, TransportTimeout

PROPOSER_JSON_SCHEMA = {
    "type": "object",
    "properties": {
        "verdict": {"type": "string", "enum": ["PROPOSE", "ABSTAIN"]},
        "direction": {"type": "string", "enum": ["LONG", "SHORT", "NONE"]},
        "thesis": {"type": "string"},
        "supporting_evidence": {"type": "array", "items": {"type": "string"}},
        "opposing_evidence": {"type": "array", "items": {"type": "string"}},
        "entry_reference": {"type": ["number", "null"]},
        "invalidation_reference": {"type": ["number", "null"]},
        "target_references": {"type": "array", "items": {"type": "number"}},
        "expected_rr": {"type": ["number", "null"]},
        "confidence_label": {"type": "string"},
        "missing_data_flags": {"type": "array", "items": {"type": "string"}},
        "reason_codes": {"type": "array", "items": {"type": "string"}},
    },
    "required": [
        "verdict", "direction", "thesis", "supporting_evidence", "opposing_evidence",
        "entry_reference", "invalidation_reference", "target_references", "expected_rr",
        "confidence_label", "missing_data_flags", "reason_codes",
    ],
    "additionalProperties": False,
}
# snapshot_id/snapshot_hash are deliberately NOT part of this schema - the
# model is never asked to transcribe a 64-char hash by hand (LLMs garble
# long random-looking strings unreliably). The provider injects the real
# values from context_snapshot itself after validation, in code, below -
# the code already knows which snapshot built this prompt; the model
# doesn't need to prove it.

TransportFn = Callable[[str, str, Dict, str], Dict]


class OpenAIProposerProvider(ProposerProvider):
    def __init__(
        self,
        model: Optional[str] = None,
        timeout: Optional[float] = None,
        max_retries: Optional[int] = None,
        temperature: Optional[float] = None,
        transport: Optional[TransportFn] = None,
    ):
        self.provider_name = "OPENAI"
        self.model_name = model or mad_config.OPENAI_MODEL
        self.timeout = timeout if timeout is not None else mad_config.OPENAI_TIMEOUT_SECONDS
        self.max_retries = max_retries if max_retries is not None else mad_config.OPENAI_MAX_RETRIES
        self.temperature = temperature if temperature is not None else mad_config.OPENAI_TEMPERATURE
        self.transport = transport or self._real_transport

    def _real_transport(self, system: str, user: str, json_schema: Dict, schema_name: str) -> Dict:
        import openai as openai_sdk
        from openai import OpenAI

        client = OpenAI(api_key=mad_config.OPENAI_API_KEY, timeout=self.timeout)
        try:
            response = client.chat.completions.create(
                model=self.model_name,
                messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
                temperature=self.temperature,
                response_format={"type": "json_schema", "json_schema": {"name": schema_name, "schema": json_schema, "strict": True}},
            )
        except openai_sdk.APITimeoutError as exc:
            raise TransportTimeout(str(exc)) from exc
        except openai_sdk.RateLimitError as exc:
            raise TransportRateLimit(str(exc)) from exc
        except openai_sdk.APIStatusError as exc:
            raise TransportHTTPError(str(exc)) from exc

        usage = getattr(response, "usage", None)
        content = response.choices[0].message.content
        return {
            "content": content,
            "input_tokens": getattr(usage, "prompt_tokens", None) if usage else None,
            "output_tokens": getattr(usage, "completion_tokens", None) if usage else None,
        }

    def _call_with_retry(self, system: str, user: str, json_schema: Dict, schema_name: str) -> Tuple[bool, Optional[Dict], Optional[str], float, Optional[int], Optional[int], Optional[str]]:
        """Bounded retry: only transient transport errors are retried,
        never a malformed/schema-invalid response (a content problem,
        not a network problem)."""
        t0 = time.time()
        last_error_code = rc.PROPOSER_EXCEPTION
        attempts = self.max_retries + 1
        for attempt in range(attempts):
            try:
                raw = self.transport(system, user, json_schema, schema_name)
            except TransportTimeout:
                last_error_code = rc.PROPOSER_TIMEOUT
                continue
            except TransportRateLimit:
                last_error_code = rc.PROPOSER_RATE_LIMIT
                continue
            except TransportHTTPError:
                last_error_code = rc.PROPOSER_HTTP_ERROR
                continue
            except Exception:
                return False, None, rc.PROPOSER_EXCEPTION, (time.time() - t0) * 1000, None, None, None

            content = raw.get("content")
            input_tokens = raw.get("input_tokens")
            output_tokens = raw.get("output_tokens")
            try:
                payload = json_module.loads(content) if content is not None else None
            except (json_module.JSONDecodeError, TypeError):
                return False, None, rc.PROPOSER_MALFORMED, (time.time() - t0) * 1000, input_tokens, output_tokens, content
            if payload is None:
                return False, None, rc.PROPOSER_MALFORMED, (time.time() - t0) * 1000, input_tokens, output_tokens, content
            return True, payload, None, (time.time() - t0) * 1000, input_tokens, output_tokens, content

        return False, None, last_error_code, (time.time() - t0) * 1000, None, None, None

    def propose(self, *, context_snapshot: Dict, gate_record: Dict, upstream_direction: str) -> RawProviderResult:
        from .. import prompts
        system, user = prompts.build_proposer_prompt(context_snapshot, gate_record, upstream_direction)
        try:
            ok, payload, error_code, latency_ms, in_tok, out_tok, raw_text = self._call_with_retry(
                system, user, PROPOSER_JSON_SCHEMA, "proposer_result",
            )
        except Exception:
            return RawProviderResult(ok=False, payload=None, error_code=rc.PROPOSER_EXCEPTION, latency_ms=0.0, input_tokens=None, output_tokens=None, raw_text=None)
        if not ok:
            return RawProviderResult(ok=False, payload=None, error_code=error_code, latency_ms=latency_ms, input_tokens=in_tok, output_tokens=out_tok, raw_text=raw_text)

        missing = [k for k in PROPOSER_JSON_SCHEMA["required"] if k not in payload]
        if missing:
            return RawProviderResult(ok=False, payload=None, error_code=rc.PROPOSER_MALFORMED, latency_ms=latency_ms, input_tokens=in_tok, output_tokens=out_tok, raw_text=raw_text)

        # Snapshot binding is asserted by the CODE, never trusted from
        # LLM-generated text - copied verbatim from the actual
        # context_snapshot this prompt was built from, so it is always
        # byte-correct (never a transcription error).
        payload = dict(payload)
        payload["snapshot_id"] = context_snapshot.get("snapshot_id")
        payload["snapshot_hash"] = context_snapshot.get("snapshot_hash")
        return RawProviderResult(ok=True, payload=payload, error_code=None, latency_ms=latency_ms, input_tokens=in_tok, output_tokens=out_tok, raw_text=raw_text)
