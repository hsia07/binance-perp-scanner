"""Real OpenAI Critic adapter (Part G). API key from config.py (env only -
never written to repo/artifact/log). Uses OpenAI's structured JSON output
(response_format=json_schema) PLUS a mandatory contracts.py re-validation
after parsing - structured output is never trusted blindly. Any of
{timeout, HTTP error, rate limit, malformed JSON, schema-invalid} maps to
CRITIC_FAIL_CLOSED, never PASS. No tool/function-call definitions are ever
attached to a request (Part H - no browsing, no external tools this
milestone).

`transport` is an injectable callable (defaults to the real OpenAI SDK
call) - this is what makes retry/timeout/error-path tests fully
fake-network: a test-supplied closure can raise TransportTimeout/
TransportRateLimit/TransportHTTPError N times then succeed, with no real
socket and no real sleep.
"""

import time
from typing import Callable, Dict, Optional, Tuple

from .. import contracts, reason_codes as rc
from .. import config as mad_config
from .base import CriticProvider, RawProviderResult

BLIND_RESULT_JSON_SCHEMA = {
    "type": "object",
    "properties": {
        "blind_assessment": {"type": "string", "enum": ["SUPPORTS", "CONFLICTS", "UNCERTAIN"]},
        "blind_risks": {"type": "array", "items": {"type": "string"}},
        "blind_invalidation_concerns": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["blind_assessment", "blind_risks", "blind_invalidation_concerns"],
    "additionalProperties": False,
}

CRITIC_REVIEW_JSON_SCHEMA = {
    "type": "object",
    "properties": {
        "final_verdict": {"type": "string", "enum": ["PASS", "WATCH", "VETO"]},
        "strongest_counterarguments": {"type": "array", "items": {"type": "string"}},
        "structure_conflicts": {"type": "array", "items": {"type": "string"}},
        "chase_risk": {"type": "string"},
        "rr_quality": {"type": "string"},
        "invalidation_quality": {"type": "string"},
        "execution_risk": {"type": "string"},
        "data_quality_concerns": {"type": "array", "items": {"type": "string"}},
        "proposal_specific_critique": {"type": "array", "items": {"type": "string"}},
        "reason_codes": {"type": "array", "items": {"type": "string"}},
    },
    "required": [
        "final_verdict", "strongest_counterarguments", "structure_conflicts", "chase_risk",
        "rr_quality", "invalidation_quality", "execution_risk", "data_quality_concerns",
        "proposal_specific_critique", "reason_codes",
    ],
    "additionalProperties": False,
}


class TransportTimeout(Exception):
    pass


class TransportRateLimit(Exception):
    pass


class TransportHTTPError(Exception):
    pass


TransportFn = Callable[[str, str, Dict, str], Dict]


class OpenAICriticProvider(CriticProvider):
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
        """Bounded retry: only transient transport errors (timeout/rate-
        limit/HTTP error) are retried, up to max_retries additional
        attempts. A malformed/schema-invalid response is a CONTENT
        problem, never retried - retrying a bad prompt output wastes
        budget without fixing anything."""
        t0 = time.time()
        last_error_code = rc.CRITIC_FAIL_CLOSED
        attempts = self.max_retries + 1
        for attempt in range(attempts):
            try:
                raw = self.transport(system, user, json_schema, schema_name)
            except TransportTimeout:
                last_error_code = rc.CRITIC_TIMEOUT
                continue
            except TransportRateLimit:
                last_error_code = rc.CRITIC_RATE_LIMIT
                continue
            except TransportHTTPError:
                last_error_code = rc.CRITIC_HTTP_ERROR
                continue
            except Exception:
                # Unexpected provider-internal failure - not retried,
                # fails closed immediately.
                return False, None, rc.CRITIC_FAIL_CLOSED, (time.time() - t0) * 1000, None, None, None

            content = raw.get("content")
            input_tokens = raw.get("input_tokens")
            output_tokens = raw.get("output_tokens")
            import json as json_module
            try:
                payload = json_module.loads(content) if content is not None else None
            except (json_module.JSONDecodeError, TypeError):
                return False, None, rc.CRITIC_MALFORMED_JSON, (time.time() - t0) * 1000, input_tokens, output_tokens, content
            if payload is None:
                return False, None, rc.CRITIC_MALFORMED_JSON, (time.time() - t0) * 1000, input_tokens, output_tokens, content
            return True, payload, None, (time.time() - t0) * 1000, input_tokens, output_tokens, content

        return False, None, last_error_code, (time.time() - t0) * 1000, None, None, None

    def blind_review(self, *, context_snapshot: Dict, gate_record: Dict, upstream_direction: str) -> RawProviderResult:
        from .. import prompts
        system, user = prompts.build_critic_blind_prompt(context_snapshot, gate_record, upstream_direction)
        try:
            ok, payload, error_code, latency_ms, in_tok, out_tok, raw_text = self._call_with_retry(
                system, user, BLIND_RESULT_JSON_SCHEMA, "blind_review_result",
            )
        except Exception:
            return RawProviderResult(ok=False, payload=None, error_code=rc.CRITIC_FAIL_CLOSED, latency_ms=0.0, input_tokens=None, output_tokens=None, raw_text=None)
        if not ok:
            return RawProviderResult(ok=False, payload=None, error_code=error_code, latency_ms=latency_ms, input_tokens=in_tok, output_tokens=out_tok, raw_text=raw_text)
        errors = contracts.validate_blind_result(payload)
        if errors:
            return RawProviderResult(ok=False, payload=None, error_code=rc.CRITIC_SCHEMA_INVALID, latency_ms=latency_ms, input_tokens=in_tok, output_tokens=out_tok, raw_text=raw_text)
        return RawProviderResult(ok=True, payload=payload, error_code=None, latency_ms=latency_ms, input_tokens=in_tok, output_tokens=out_tok, raw_text=raw_text)

    def proposal_review(self, *, context_snapshot: Dict, gate_record: Dict, proposal: Dict, blind_result: Dict) -> RawProviderResult:
        from .. import prompts
        system, user = prompts.build_critic_review_prompt(context_snapshot, gate_record, proposal, blind_result)
        try:
            ok, payload, error_code, latency_ms, in_tok, out_tok, raw_text = self._call_with_retry(
                system, user, CRITIC_REVIEW_JSON_SCHEMA, "critic_review_result",
            )
        except Exception:
            return RawProviderResult(ok=False, payload=None, error_code=rc.CRITIC_FAIL_CLOSED, latency_ms=0.0, input_tokens=None, output_tokens=None, raw_text=None)
        if not ok:
            return RawProviderResult(ok=False, payload=None, error_code=error_code, latency_ms=latency_ms, input_tokens=in_tok, output_tokens=out_tok, raw_text=raw_text)
        # Only the Phase-2-produced fields are schema-checked here; the
        # orchestrator merges in blind_assessment (from Phase 1) plus
        # ids/hashes/provider/model/created_at before running the FULL
        # contracts.validate_critic_decision on the assembled record.
        required = CRITIC_REVIEW_JSON_SCHEMA["required"]
        missing = [k for k in required if k not in payload]
        if missing:
            return RawProviderResult(ok=False, payload=None, error_code=rc.CRITIC_SCHEMA_INVALID, latency_ms=latency_ms, input_tokens=in_tok, output_tokens=out_tok, raw_text=raw_text)
        return RawProviderResult(ok=True, payload=payload, error_code=None, latency_ms=latency_ms, input_tokens=in_tok, output_tokens=out_tok, raw_text=raw_text)
