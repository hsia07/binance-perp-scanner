#!/usr/bin/env python3
"""Loopback live observer that tails v17 engine JSONL without an AI relay."""
from __future__ import annotations

import argparse
from collections import deque
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


class EventHub:
    def __init__(self, directory: Path, retained_events: int = 50_000):
        self.directory = directory
        self.events = deque(maxlen=retained_events)
        self.offsets = {}
        self.closed_paths = set()
        self.next_id = 0
        self.completed_worlds = set()
        manifest = directory.parent / "locked_run_manifest.json"
        self.total_worlds = 1124
        if manifest.is_file():
            self.total_worlds = int(json.loads(manifest.read_text(encoding="utf-8"))["world_count"])
        self.condition = threading.Condition()

    def scan(self):
        found = []
        for path in sorted(self.directory.glob("*.jsonl")):
            if path in self.closed_paths:
                continue
            offset = self.offsets.get(path, 0)
            size = path.stat().st_size
            if size < offset:
                raise RuntimeError("event file truncated: " + str(path))
            if size == offset:
                continue
            with path.open("r", encoding="utf-8") as stream:
                stream.seek(offset)
                for line in stream:
                    if line.strip():
                        event = json.loads(line)
                        event["event_file"] = path.name
                        found.append(event)
                self.offsets[path] = stream.tell()
        found.sort(key=lambda x: (x.get("emitted_at_ns", 0), x["event_file"],
                                  x.get("telemetry_sequence", 0)))
        if found:
            with self.condition:
                for event in found:
                    self.next_id += 1
                    self.events.append((self.next_id, event))
                    if event.get("event") == "world_end":
                        self.completed_worlds.add(event.get("world_id") or event["event_file"])
                        self.closed_paths.add(self.directory / event["event_file"])
                self.condition.notify_all()

    def follow(self):
        while True:
            self.scan(); time.sleep(.15)

    def batch(self, cursor, timeout=2):
        with self.condition:
            if cursor == self.next_id:
                self.condition.wait(timeout)
            return [(identifier, event) for identifier, event in self.events
                    if identifier > cursor][:200]

    def progress(self):
        with self.condition:
            return len(self.completed_worlds), self.total_worlds


def handler(hub):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        def do_GET(self):
            if self.headers.get("Host", "").split(":")[0] not in ("127.0.0.1", "localhost"):
                self.send_error(403); return
            if self.path == "/":
                body = (Path(__file__).parents[1] / "observer/v17_live.html").read_bytes()
                self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body))); self.send_header("Cache-Control", "no-store")
                self.end_headers(); self.wfile.write(body); return
            if self.path != "/events":
                self.send_error(404); return
            try: cursor = int(self.headers.get("Last-Event-ID", "0"))
            except ValueError: self.send_error(409); return
            if cursor < 0 or cursor > hub.next_id: self.send_error(409); return
            self.send_response(200); self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-store"); self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            try:
                last_progress = None
                while True:
                    batch = hub.batch(cursor)
                    if not batch: self.wfile.write(b": heartbeat\n\n")
                    for identifier, event in batch:
                        payload = json.dumps(event, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
                        self.wfile.write(f"id: {identifier}\ndata: {payload}\n\n".encode()); cursor = identifier
                    progress = hub.progress()
                    if progress != last_progress:
                        payload = json.dumps({"event": "observer_progress",
                                              "completed_worlds": progress[0],
                                              "total_worlds": progress[1]}, separators=(",", ":"))
                        self.wfile.write(f"data: {payload}\n\n".encode())
                        last_progress = progress
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError): pass
        def log_message(self, *_): pass
    return Handler


def main():
    parser = argparse.ArgumentParser(); parser.add_argument("event_dir", type=Path)
    parser.add_argument("--port", type=int, default=8765); args = parser.parse_args()
    args.event_dir.mkdir(parents=True, exist_ok=True)
    hub = EventHub(args.event_dir); hub.scan()
    threading.Thread(target=hub.follow, daemon=True).start()
    server = ThreadingHTTPServer(("127.0.0.1", args.port), handler(hub))
    print(f"LIVE http://127.0.0.1:{args.port} events={args.event_dir}", flush=True)
    server.serve_forever()


if __name__ == "__main__": main()
