"""Candidate identity (Part C/L). Explicitly distinguishes candidate_timestamp
(when the upstream system flagged this candidate) from snapshot_timestamp
(when THIS context snapshot began being built) from generated_at (when the
snapshot object was finalized) - never conflated.

Supports two, explicitly-tagged origins (Part L - never ambiguous):
  - STAGE1_V2_SHADOW: from scanner_v2/calibration's candidate event log
  - STAGE1_V1: from an existing decision_snapshot (read-only reference only
    - this module never imports or modifies decision_snapshot code; the
    caller passes in the already-loaded dict).
"""

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Dict, Optional

SOURCE_V2_SHADOW = "STAGE1_V2_SHADOW"
SOURCE_V1 = "STAGE1_V1"


@dataclass(frozen=True)
class CandidateIdentity:
    source_system: str
    candidate_event_id: str          # V2 event_id, or V1 candidate_id
    scan_id: str                     # V2 scan_id, or V1 scan_run_id
    symbol: str
    contract_type: str
    quote_asset: str
    direction: str                   # "LONG" | "SHORT"
    candidate_timestamp: str         # when upstream flagged this candidate - immutable, never recomputed
    source_decision_snapshot_id: Optional[str] = None
    source_decision_snapshot_hash: Optional[str] = None

    def as_dict(self) -> Dict:
        return {
            "source_system": self.source_system,
            "candidate_event_id": self.candidate_event_id,
            "scan_id": self.scan_id,
            "symbol": self.symbol,
            "contract_type": self.contract_type,
            "quote_asset": self.quote_asset,
            "direction": self.direction,
            "candidate_timestamp": self.candidate_timestamp,
            "source_decision_snapshot_id": self.source_decision_snapshot_id,
            "source_decision_snapshot_hash": self.source_decision_snapshot_hash,
        }


def _quote_asset_from_symbol(symbol: str) -> str:
    """USDⓈ-M perpetuals on this exchange are USDT- or USDC-margined.
    Deterministic suffix check - both quote assets already appear in the
    live universe (e.g. BTCUSDT, BTCUSDC)."""
    if symbol.endswith("USDC"):
        return "USDC"
    if symbol.endswith("USDT"):
        return "USDT"
    return "UNKNOWN"


def from_v2_event(event: Dict) -> CandidateIdentity:
    """event: one record from stage1_v2_candidate_events.jsonl (already
    read from disk by the caller) with candidate_status=='CANDIDATE'."""
    if event.get("candidate_status") != "CANDIDATE" or not event.get("v2_direction"):
        raise ValueError(f"event {event.get('event_id')} is not an eligible directional candidate")

    symbol = event["symbol"]
    return CandidateIdentity(
        source_system=SOURCE_V2_SHADOW,
        candidate_event_id=event["event_id"],
        scan_id=event["scan_id"],
        symbol=symbol,
        contract_type="PERPETUAL",
        quote_asset=_quote_asset_from_symbol(symbol),
        direction=event["v2_direction"],
        candidate_timestamp=event["candidate_timestamp"],
    )


def from_v1_decision_snapshot(snapshot: Dict) -> CandidateIdentity:
    """snapshot: an already-loaded FrozenDecisionSnapshotV1 dict (read-only
    - this function never imports decision_snapshot code, just reads the
    plain dict shape the caller already has)."""
    symbol = snapshot["symbol"]
    return CandidateIdentity(
        source_system=SOURCE_V1,
        candidate_event_id=snapshot["candidate_id"],
        scan_id=snapshot["scan_run_id"],
        symbol=symbol,
        contract_type=snapshot.get("contract_type", "PERPETUAL"),
        quote_asset=_quote_asset_from_symbol(symbol),
        direction=snapshot["scanner"]["direction"],
        candidate_timestamp=snapshot.get("generated_at") or snapshot.get("provenance", {}).get("scan_id", ""),
        source_decision_snapshot_id=snapshot["snapshot_id"],
        source_decision_snapshot_hash=snapshot["snapshot_sha256"],
    )


def extract_v2_trace(event: Dict) -> Dict:
    """The 'stage1'/'deep_scan' trace block for a V2-origin candidate
    (Part L) - never merged with a V1 trace under the same field."""
    return {
        "version": "scanner_v2",
        "long_score": event.get("v2_long_score"),
        "short_score": event.get("v2_short_score"),
        "direction": event.get("v2_direction"),
        "feature_components": event.get("feature_components"),
        "execution_gate": event.get("execution_gate"),
        "setup_family": event.get("setup_family"),
        "old_trigger": event.get("old_trigger"),
        "old_trigger_reason": event.get("old_trigger_reason"),
        "reason_codes": [],
    }


def extract_v1_trace(snapshot: Dict) -> Dict:
    """The 'stage1'/'deep_scan' trace block for a V1-origin candidate
    (Part L) - never merged with a V2 trace under the same field."""
    scanner_block = snapshot.get("scanner", {})
    return {
        "version": "scanner_v1",
        "score": scanner_block.get("score"),
        "direction": scanner_block.get("direction"),
        "setup_type": scanner_block.get("setup_type"),
        "reason_codes": scanner_block.get("reason_codes"),
        "trade_plan": snapshot.get("trade_plan"),
        "indicators_1h": (snapshot.get("indicators") or {}).get("1h"),
    }


def make_deterministic_fixture_identity(symbol: str, direction: str, candidate_timestamp: str, event_id: str) -> CandidateIdentity:
    """For golden fixtures / test-time fallback when no live directional
    candidate is available (Part X explicitly permits this - never change
    a threshold to manufacture one)."""
    return CandidateIdentity(
        source_system=SOURCE_V2_SHADOW,
        candidate_event_id=event_id,
        scan_id="fixture-scan",
        symbol=symbol,
        contract_type="PERPETUAL",
        quote_asset=_quote_asset_from_symbol(symbol),
        direction=direction,
        candidate_timestamp=candidate_timestamp,
    )


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()
