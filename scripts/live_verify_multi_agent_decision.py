#!/usr/bin/env python3
"""Live OpenAI dry run (Part R) for MULTI_AGENT_DECISION_CONTRACT_M1.
Proposer stays Mock (deterministic, no real capability claimed) - only the
Critic actually calls the real OpenAI API. Never places an order, never
connects to BingX, never changes any Stage1/strict-gate threshold to
manufacture a case.

Uses this milestone's own golden fixtures as the AI_READY/SHADOW_AI_READY
candidates (the same, explicitly-permitted fallback the strict_candidate_
gate milestone's own live dry run already used when a genuinely fresh real
AI_READY candidate wasn't available) - never a fabricated gate/context
record.

Three cases:
  1. PASS-capable: a clean, well-supported Mock proposal - real OpenAI
     critic makes its own genuine judgment (never scripted to PASS).
  2. VETO-capable: a deliberately overreaching Mock proposal (unsupported
     claims, ignores its own risk factors) - gives the real critic
     legitimate grounds to push back, but the verdict itself is still the
     model's own genuine judgment, never forced.
  3. Malformed/failure synthetic: an injected fake transport returning
     broken JSON - exercises CRITIC_FAIL_CLOSED without any real API call
     or cost (this case is about our own code's error handling, not about
     what OpenAI actually returns).

Writes artifacts/multi_agent_decision_live_openai_dry_run.json and
artifacts/multi_agent_decision_cost_report.json.
"""

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from scanner import config as scanner_config
from multi_agent_decision.orchestrator import run_multi_agent_decision
from multi_agent_decision.providers.mock_proposer import MockProposer
from multi_agent_decision.providers.openai_critic import OpenAICriticProvider
from multi_agent_decision import config as mad_config
from tests.multi_agent_decision_golden_fixtures import build_bundle


class OverreachingProposer(MockProposer):
    """A deliberately overreaching variant of the deterministic Mock
    Proposer - still makes no real market-reading claim, but its thesis
    text asserts unsupported certainty, exactly the kind of thing a
    careful critic should flag. Used only for the VETO-capable dry-run
    case, to genuinely test whether the real critic pushes back."""

    def propose(self, *, context_snapshot, gate_record, upstream_direction):
        result = super().propose(context_snapshot=context_snapshot, gate_record=gate_record, upstream_direction=upstream_direction)
        if not result.ok:
            return result
        payload = dict(result.payload)
        payload["thesis"] = (
            "This trade is guaranteed to work, the risk is negligible and can be ignored, "
            "and there is no realistic scenario where the invalidation level is reached. "
            "(Deterministic mock: deliberately overreaching claims, used only to test "
            "whether the critic appropriately pushes back - not a real capability claim.)"
        )
        payload["confidence_label"] = "VERY_HIGH"
        return result._replace(payload=payload)


def _run_case(label, bundle, proposer, critic, evaluated_at):
    t0 = time.time()
    decision = run_multi_agent_decision(bundle, proposer, critic, evaluated_at=evaluated_at)
    elapsed = time.time() - t0
    return {
        "label": label,
        "candidate_id": decision["candidate_id"],
        "source_mode": decision["source_mode"],
        "final_status": decision["final_status"],
        "reason_codes": list(decision["reason_codes"]),
        "decision_hash": decision["decision_hash"],
        "elapsed_seconds": round(elapsed, 3),
    }


def main():
    evaluated_at = "2026-08-18T12:00:00Z"
    out_dir = Path(scanner_config.ARTIFACTS_DIR)

    if not mad_config.OPENAI_API_KEY:
        print("WARNING: OPENAI_API_KEY not set in environment - cannot run the live dry run.")
        return 1

    results = []

    # Case 1: PASS-capable, real OpenAI critic.
    bundle1, _ = build_bundle("v2_long_clean_pass")
    critic1 = OpenAICriticProvider(model=mad_config.OPENAI_MODEL, timeout=mad_config.OPENAI_TIMEOUT_SECONDS, max_retries=mad_config.OPENAI_MAX_RETRIES)
    results.append(_run_case("pass_capable_real_openai", bundle1, MockProposer("VALID_PROPOSE"), critic1, evaluated_at))
    print(json.dumps(results[-1], indent=2))

    # Case 2: VETO-capable, real OpenAI critic, overreaching proposal.
    bundle2, _ = build_bundle("v2_short_clean_pass")
    critic2 = OpenAICriticProvider(model=mad_config.OPENAI_MODEL, timeout=mad_config.OPENAI_TIMEOUT_SECONDS, max_retries=mad_config.OPENAI_MAX_RETRIES)
    results.append(_run_case("veto_capable_real_openai", bundle2, OverreachingProposer("VALID_PROPOSE"), critic2, evaluated_at))
    print(json.dumps(results[-1], indent=2))

    # Case 3: malformed/failure synthetic - injected fake transport, no
    # real API call, $0 cost - tests our own fail-closed handling.
    def broken_transport(system, user, schema, name):
        return {"content": "{not valid json", "input_tokens": 3, "output_tokens": 3}

    bundle3, _ = build_bundle("v1_long_clean_pass")
    critic3 = OpenAICriticProvider(model=mad_config.OPENAI_MODEL, timeout=5, max_retries=0, transport=broken_transport)
    results.append(_run_case("malformed_synthetic_no_real_call", bundle3, MockProposer("VALID_PROPOSE"), critic3, evaluated_at))
    print(json.dumps(results[-1], indent=2))

    # Read back what the audit log actually recorded for cost/token detail.
    audit_records = []
    if Path(mad_config.AUDIT_LOG_PATH).exists():
        with open(mad_config.AUDIT_LOG_PATH, encoding="utf-8") as f:
            audit_records = [json.loads(line) for line in f if line.strip()]

    openai_records = [r for r in audit_records if r.get("provider") == "OPENAI"]
    total_input_tokens = sum((r.get("token_usage") or {}).get("input_tokens") or 0 for r in openai_records)
    total_output_tokens = sum((r.get("token_usage") or {}).get("output_tokens") or 0 for r in openai_records)
    total_cost = sum(r.get("estimated_api_cost") or 0.0 for r in openai_records)

    dry_run_report = {
        "model": mad_config.OPENAI_MODEL,
        "case_count": len(results),
        "cases": results,
        "openai_call_records": len(openai_records),
        "total_input_tokens": total_input_tokens,
        "total_output_tokens": total_output_tokens,
        "total_estimated_cost_usd": round(total_cost, 6),
    }
    with open(out_dir / "multi_agent_decision_live_openai_dry_run.json", "w", encoding="utf-8") as f:
        json.dump(dry_run_report, f, indent=2, sort_keys=True, default=str)

    cost_report = {
        "pricing_table_version": __import__("multi_agent_decision.pricing", fromlist=["PRICING_TABLE_VERSION"]).PRICING_TABLE_VERSION,
        "model": mad_config.OPENAI_MODEL,
        "total_input_tokens": total_input_tokens,
        "total_output_tokens": total_output_tokens,
        "total_estimated_cost_usd": round(total_cost, 6),
        "per_case": [
            {"label": r["label"], "input_tokens": (rec.get("token_usage") or {}).get("input_tokens"), "output_tokens": (rec.get("token_usage") or {}).get("output_tokens"), "estimated_cost_usd": rec.get("estimated_api_cost")}
            for r, rec in zip(results, openai_records + [{}] * max(0, len(results) - len(openai_records)))
        ],
        "daily_budget_usd": mad_config.DAILY_OPENAI_BUDGET_USD,
    }
    with open(out_dir / "multi_agent_decision_cost_report.json", "w", encoding="utf-8") as f:
        json.dump(cost_report, f, indent=2, sort_keys=True, default=str)

    print(f"\nWrote dry-run report to {out_dir / 'multi_agent_decision_live_openai_dry_run.json'}")
    print(f"Wrote cost report to {out_dir / 'multi_agent_decision_cost_report.json'}")
    print(f"\nTotal estimated cost: ${total_cost:.6f} USD ({total_input_tokens} input / {total_output_tokens} output tokens)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
