"""CANDIDATE_LINEAGE_INTEGRITY_M1 - Phase 2 + Phase 4 (read-only).

For every real (non-fixture) gate evaluation in strict_candidate_gate_seen_ids.jsonl
whose candidate_event_id has no exact match in stage1_v2_candidate_events.jsonl,
attempt to PROVE its true (scan_id, symbol) identity by brute-forcing
make_event_id(scan_id, symbol) == target_id over every scan_id whose candidate
window overlaps evaluated_at, and every symbol ever seen in the candidate_events
file. This is exact reverse-engineering (event_id is a pure deterministic
function of scan_id+symbol), not fuzzy/probabilistic matching.

Read-only. Writes only a new diagnostic artifact
artifacts/lineage_forensic_diagnostic.jsonl - never touches the two source
files, never deletes anything, never recomputes historical event_ids in place.
"""
import hashlib
import json
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

KNOWN_TEST_IDS = {
    "ec28651ecd22898fe7d3e49e", "a318a56fb1020da4907228f3",
    "7c78059c406465c1e71c8985", "345adb194983763b226a2b58",
    "adf4a0e6819726372fc65973",
}

ARTIFACTS = Path("artifacts")


def make_event_id(scan_id, symbol):
    return hashlib.sha256(f"{scan_id}::{symbol}".encode("utf-8")).hexdigest()[:24]


def parse_ts(s):
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except Exception:
        return None


def main():
    # --- load candidate_events.jsonl ---
    events_by_id = {}
    scan_windows = defaultdict(list)  # scan_id -> list of (candidate_timestamp_dt, symbol, event_id)
    symbol_universe = set()
    with open(ARTIFACTS / "stage1_v2_candidate_events.jsonl", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            d = json.loads(line)
            eid = d.get("event_id")
            events_by_id[eid] = d
            ts = parse_ts(d.get("candidate_timestamp"))
            sym = d.get("symbol")
            symbol_universe.add(sym)
            scan_windows[d.get("scan_id")].append((ts, sym, eid))

    scan_id_time_range = {}
    for sid, rows in scan_windows.items():
        times = [t for t, _, _ in rows if t is not None]
        if times:
            scan_id_time_range[sid] = (min(times), max(times))

    print(f"candidate_events: {len(events_by_id)} rows, {len(scan_windows)} distinct scan_ids, "
          f"{len(symbol_universe)} distinct symbols", flush=True)

    # --- load gate seen_ids ---
    gate_rows = []
    with open(ARTIFACTS / "strict_candidate_gate_seen_ids.jsonl", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            d = json.loads(line)
            gate_rows.append(d)

    real_rows = [r for r in gate_rows if r.get("candidate_event_id") not in KNOWN_TEST_IDS]
    matched = [r for r in real_rows if r.get("candidate_event_id") in events_by_id]
    unmatched = [r for r in real_rows if r.get("candidate_event_id") not in events_by_id]

    print(f"gate rows: total={len(gate_rows)} fixture={len(gate_rows)-len(real_rows)} "
          f"real={len(real_rows)} matched={len(matched)} unmatched={len(unmatched)}", flush=True)

    # --- forensic reverse-engineering for each unmatched row ---
    results = []
    classification_counts = defaultdict(int)

    for row in unmatched:
        target_id = row.get("candidate_event_id")
        evaluated_at = row.get("evaluated_at")
        eval_dt = parse_ts(evaluated_at)

        candidate_scan_ids = []
        if eval_dt is not None:
            lo = eval_dt - timedelta(minutes=45)
            hi = eval_dt + timedelta(minutes=10)
            for sid, (smin, smax) in scan_id_time_range.items():
                # overlap check: scan's candidate timestamps intersect [lo, hi]
                if smax >= lo and smin <= hi:
                    candidate_scan_ids.append(sid)

        found_matches = []  # list of (scan_id, symbol)
        for sid in candidate_scan_ids:
            for sym in symbol_universe:
                if make_event_id(sid, sym) == target_id:
                    found_matches.append((sid, sym))

        if not candidate_scan_ids:
            classification = "NO_CANDIDATE_SCAN_WINDOW"
        elif len(found_matches) == 0:
            classification = "NO_CANDIDATE_SYMBOL_MATCH"
        elif len(found_matches) == 1:
            classification = "ONE_UNAMBIGUOUS_CANDIDATE"
        else:
            classification = "MULTIPLE_POSSIBLE_CANDIDATES"

        classification_counts[classification] += 1

        entry = {
            "candidate_event_id": target_id,
            "gate_id": row.get("gate_id"),
            "evaluated_at": evaluated_at,
            "candidate_scan_ids_in_window": len(candidate_scan_ids),
            "classification": classification,
            "forensic_matches": [{"scan_id": s, "symbol": sy} for s, sy in found_matches],
        }

        if classification == "ONE_UNAMBIGUOUS_CANDIDATE":
            sid, sym = found_matches[0]
            other_symbols_same_scan = sorted({sy for (_, sy, _) in scan_windows[sid]})
            other_events_same_scan = len(scan_windows[sid])
            entry["proven_scan_id"] = sid
            entry["proven_symbol"] = sym
            entry["other_symbols_present_in_candidate_events_for_same_scan_id"] = other_events_same_scan
            entry["same_scan_has_other_written_candidates"] = other_events_same_scan > 0

        results.append(entry)

    print("classification breakdown:", dict(classification_counts), flush=True)

    out_path = ARTIFACTS / "lineage_forensic_diagnostic.jsonl"
    with open(out_path, "w", encoding="utf-8") as f:
        for entry in results:
            f.write(json.dumps(entry, sort_keys=True) + "\n")
    print(f"wrote {len(results)} rows to {out_path}", flush=True)

    # print a sample of ONE_UNAMBIGUOUS_CANDIDATE cases for manual inspection
    proven = [e for e in results if e["classification"] == "ONE_UNAMBIGUOUS_CANDIDATE"]
    print(f"\n=== {len(proven)} EXACTLY-PROVEN cases (sample up to 20) ===", flush=True)
    for e in proven[:20]:
        print(json.dumps({
            "candidate_event_id": e["candidate_event_id"],
            "evaluated_at": e["evaluated_at"],
            "proven_scan_id": e["proven_scan_id"],
            "proven_symbol": e["proven_symbol"],
            "same_scan_has_other_written_candidates": e["same_scan_has_other_written_candidates"],
            "other_symbols_present_in_candidate_events_for_same_scan_id": e["other_symbols_present_in_candidate_events_for_same_scan_id"],
        }), flush=True)


if __name__ == "__main__":
    main()
