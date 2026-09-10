"""Atomic paper ledger + complete audit events. Checksums detect corruption,
not malicious replacement of an entire database. Explicit path; no env reads.
"""
from contextlib import contextmanager
from dataclasses import asdict
import json
from pathlib import Path
import sqlite3

from .models import canonical, digest


class Store:
    def __init__(self, path, cfg):
        self.path = Path(path).expanduser().resolve()
        if self.path.suffix not in (".db", ".sqlite", ".sqlite3"):
            raise ValueError("paper ledger requires a dedicated .db/.sqlite/.sqlite3 file")
        if "persistent-artifacts" in self.path.parts:
            raise ValueError("paper ledger cannot use the research persistent-artifacts store")
        repo = Path(__file__).resolve().parents[1]
        if self.path == repo / "artifacts" or repo / "artifacts" in self.path.parents:
            raise ValueError("paper ledger must not use production artifacts")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        runtime_hash = digest([(p.name, p.read_text(encoding="utf-8"))
                               for p in sorted(Path(__file__).parent.glob("*.py"))])
        self.db = sqlite3.connect(str(self.path), timeout=10, isolation_level=None)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS state (id INTEGER PRIMARY KEY CHECK(id=1), payload TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS events (
                seq INTEGER PRIMARY KEY, timestamp_ms INTEGER NOT NULL,
                kind TEXT NOT NULL, payload TEXT NOT NULL, prev_hash TEXT NOT NULL,
                event_hash TEXT NOT NULL);
        """)
        with self.transaction() as state:
            if not state:
                state.update(config=asdict(cfg), config_hash=digest(asdict(cfg)), runtime_hash=runtime_hash, schema=1,
                             balance=cfg.initial_balance, peak=cfg.initial_balance,
                             day=None, day_equity=cfg.initial_balance, halted=False,
                             halt_reason=None, paused=False, orders={}, positions={},
                             setups={}, markets={}, funding_ids=[], funding_coverage={},
                             last_ms=0, closed_trades=0, fees=0.0, funding=0.0)
                self.event(0, "INITIALIZED", {"config": asdict(cfg), "runtime_hash": runtime_hash, "mode": "paper"})
            elif state.get("schema") != 1 or state["config_hash"] != digest(asdict(cfg)) or state.get("runtime_hash") != runtime_hash:
                raise ValueError("ledger schema/config mismatch: use original config or a new ledger")

    @contextmanager
    def transaction(self):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            row = self.db.execute("SELECT payload FROM state WHERE id=1").fetchone()
            state = json.loads(row[0]) if row else {}
            yield state
            self.db.execute("INSERT OR REPLACE INTO state VALUES(1,?)", (canonical(state),))
            self.db.execute("COMMIT")
        except BaseException:
            self.db.execute("ROLLBACK")
            raise

    def event(self, timestamp_ms, kind, payload):
        if not self.db.in_transaction:
            raise RuntimeError("audit writes require ledger transaction")
        row = self.db.execute("SELECT event_hash FROM events ORDER BY seq DESC LIMIT 1").fetchone()
        previous = row[0] if row else "GENESIS"
        event_hash = digest([timestamp_ms, kind, payload, previous])
        self.db.execute("INSERT INTO events(timestamp_ms,kind,payload,prev_hash,event_hash) VALUES(?,?,?,?,?)",
                        (timestamp_ms, kind, canonical(payload), previous, event_hash))

    def read(self):
        return json.loads(self.db.execute("SELECT payload FROM state WHERE id=1").fetchone()[0])

    def events(self):
        return [{"seq": r[0], "timestamp_ms": r[1], "kind": r[2], "payload": json.loads(r[3]),
                 "prev_hash": r[4], "event_hash": r[5]}
                for r in self.db.execute("SELECT * FROM events ORDER BY seq")]

    def verify(self):
        previous = "GENESIS"
        for e in self.events():
            if e["prev_hash"] != previous or e["event_hash"] != digest([
                    e["timestamp_ms"], e["kind"], e["payload"], previous]):
                raise ValueError("audit checksum mismatch at " + str(e["seq"]))
            previous = e["event_hash"]
        return previous

    def close(self):
        self.db.close()
