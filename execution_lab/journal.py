"""Durable write-ahead intents; one controller per API key on this host.

No network operation is inside a database transaction. A crash after intent
commit is intentionally indistinguishable from an accepted but unacknowledged
request: the next controller must query, never blindly submit it again.
"""
from contextlib import contextmanager
import fcntl
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile


class Journal:
    def __init__(self, path, fingerprint):
        path = Path(path).resolve()
        if path.suffix not in {".db", ".sqlite"}:
            raise ValueError("execution journal requires .db or .sqlite suffix")
        if any(p in {"artifacts", "persistent-artifacts"} for p in path.parts):
            raise ValueError("research artifact directory is forbidden")
        if len(fingerprint) != 64 or any(c not in "0123456789abcdef" for c in fingerprint):
            raise ValueError("invalid account fingerprint")
        path.parent.mkdir(parents=True, exist_ok=True)
        self.lock_path = Path(tempfile.gettempdir()) / ("codex-demo-" + fingerprint + ".lock")
        self.db = sqlite3.connect(str(path), timeout=5, isolation_level=None)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.execute("CREATE TABLE IF NOT EXISTS journal (id INTEGER PRIMARY KEY CHECK(id=1), body TEXT NOT NULL)")
        self.db.execute("CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY, body TEXT NOT NULL)")
        source = b"".join(p.name.encode() + p.read_bytes() for p in sorted(Path(__file__).parent.glob("*.py")))
        self.manifest = {"account": fingerprint, "source": hashlib.sha256(source).hexdigest(), "environment": "BINANCE_DEMO"}
        with self.lock():
            row = self.db.execute("SELECT body FROM journal WHERE id=1").fetchone()
            if row is None:
                self.save({"manifest": self.manifest, "phase": "EMPTY", "actions": {}}, "INITIALIZED")
            elif json.loads(row[0])["manifest"] != self.manifest:
                raise ValueError("journal account, environment or source mismatch; explicit migration required")

    @contextmanager
    def lock(self):
        with self.lock_path.open("a") as stream:
            try:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise RuntimeError("another controller holds this API-key lock") from None
            try:
                yield
            finally:
                fcntl.flock(stream, fcntl.LOCK_UN)

    def read(self):
        return json.loads(self.db.execute("SELECT body FROM journal WHERE id=1").fetchone()[0])

    def save(self, state, event):
        body = json.dumps(state, sort_keys=True, separators=(",", ":"), allow_nan=False)
        self.db.execute("BEGIN IMMEDIATE")
        try:
            self.db.execute("INSERT OR REPLACE INTO journal VALUES (1, ?)", (body,))
            self.db.execute("INSERT INTO events(body) VALUES (?)", (json.dumps({"event": event, "state": state}, allow_nan=False),))
            self.db.execute("COMMIT")
        except BaseException:
            self.db.execute("ROLLBACK")
            raise

    def close(self):
        self.db.close()
