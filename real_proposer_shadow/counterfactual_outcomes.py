"""Outcome linkage (Part M/N) - reuses, never reimplements, the existing
Stage1 V2 outcome engine.

Key realization from this pipeline's own actual routing: strict_candidate_
gate's PRE_CONTEXT_GATE rejects any V2 event whose candidate_status is
VETO/NO_CANDIDATE before any AI involvement at all (see pre_context_gate.py
- REJECT_UPSTREAM_INVALID). That means every candidate that ever reaches
this AI shadow pipeline already had candidate_status=="CANDIDATE"
(v2_direction + entry_price present), and is therefore ALREADY inside
outcome_filler's natural fill queue in stage1_v2_forward_outcomes.jsonl -
completely independent of whatever the AI pipeline itself later decides
(a Critic VETO or Proposer ABSTAIN never removes or filters the
underlying V2 candidate event; Step 3b already wrote it, and Step 8b never
touches stage1_v2_candidate_events.jsonl at all).

So Part N's "a VETO'd/ABSTAIN'd candidate's forward outcome must still be
tracked" requirement is satisfied BY CONSTRUCTION here - not by
synthesizing anything new. This module's actual job is just the JOIN:
read back whatever outcome_filler has (or has not yet) filled, keyed by
the same (event_id, horizon) pair outcome_filler/bucket_analysis already
use, and attach it to the AI decision event as forward_validation. No
write ever happens to stage1_v2_forward_outcomes.jsonl from this module.
"""

import json
import os
from typing import Dict, List, Optional, Tuple

HORIZONS = ("15m", "1h", "4h", "12h", "24h")


def index_forward_outcomes(outcomes_path: str) -> Dict[Tuple[str, str], Dict]:
    """Same (event_id, horizon) join key outcome_filler.py/bucket_
    analysis.index_outcomes already use - read-only, no write."""
    index: Dict[Tuple[str, str], Dict] = {}
    if not os.path.exists(outcomes_path):
        return index
    with open(outcomes_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            key = (rec.get("event_id"), rec.get("horizon"))
            index[key] = rec
    return index


def build_forward_validation(candidate_id: str, outcomes_index: Dict[Tuple[str, str], Dict]) -> Dict:
    """candidate_id is the shadow event's own candidate_id field, which
    equals the originating V2 event's event_id (identity_adapter.
    from_v2_event sets candidate_event_id=event["event_id"])."""
    result = {}
    for horizon in HORIZONS:
        rec = outcomes_index.get((candidate_id, horizon))
        if rec is None:
            result[horizon] = {"status": "PENDING"}
        else:
            result[horizon] = {
                "status": rec.get("status"),
                "gross_return": rec.get("gross_return"),
                "net_return": rec.get("net_return"),
                "r_multiple": rec.get("r_multiple"),
            }
    return result


def link_shadow_events_to_forward_outcomes(shadow_events: List[Dict], outcomes_path: str) -> List[Dict]:
    """Returns a list of {candidate_id, event_id, shadow_capped_status,
    forward_validation} - the dataset-assembly join view. Never mutates
    the shadow events themselves (those are already frozen/hashed)."""
    outcomes_index = index_forward_outcomes(outcomes_path)
    links = []
    for se in shadow_events:
        candidate_id = se.get("candidate_id")
        links.append({
            "candidate_id": candidate_id,
            "event_id": se.get("event_id"),
            "shadow_capped_status": se.get("shadow_capped_status"),
            "forward_validation": build_forward_validation(candidate_id, outcomes_index),
        })
    return links
