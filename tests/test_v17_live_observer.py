import json
from pathlib import Path

from scripts.v17_live_observer import EventHub


def test_completed_world_progress_survives_event_ring_eviction(tmp_path: Path):
    (tmp_path / "locked_run_manifest.json").write_text(json.dumps({"world_count": 7}))
    events = tmp_path / "events"
    events.mkdir()
    stream = events / "real-0000.jsonl"
    payloads = [
        {"event": "world_end", "world_id": f"real:{index:04d}",
         "emitted_at_ns": index, "telemetry_sequence": index + 1}
        for index in range(3)
    ]
    stream.write_text("".join(json.dumps(item) + "\n" for item in payloads))

    hub = EventHub(events, retained_events=2)
    hub.scan()

    assert len(hub.events) == 2
    assert hub.progress() == (3, 7)
    assert stream in hub.closed_paths
