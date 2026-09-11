"""Durable controller-phase journal.

execution_lab/journal.py (the Binance-side equivalent) uses `fcntl` for
cross-process file locking, which does not exist on Windows (this
project's own dev machine) - reproduced and confirmed by this milestone
(`python -m unittest discover -s qa_trading` fails at import time on
Windows with `ModuleNotFoundError: No module named 'fcntl'`, unrelated
to any BingX change). Rather than port a platform-specific locking
mechanism, this journal stores its single row of phase state in the
SAME SQLite file bingx_execution.state.Ledger already opens (SQLite's
own file-level locking makes cross-process safety free), and documents
plainly what it is NOT: there is no queueing/waiting for a lock, so two
processes racing a write could get a "database is locked" sqlite3
exception - a caller running more than one controller process against
the same ledger file is unsupported and out of scope (this milestone,
like the Binance draft, is single-plan/single-process by design).
"""
import json
import time


_SCHEMA = """
CREATE TABLE IF NOT EXISTS controller_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    phase TEXT NOT NULL,
    data TEXT NOT NULL,
    updated_ms INTEGER NOT NULL
);
"""


class ControllerJournal:
    def __init__(self, conn):
        """`conn` is the SAME sqlite3.Connection a state.Ledger already
        holds open on this controller's ledger file - passed in rather
        than opened separately, so both tables share one file and one
        SQLite-level lock."""
        self._conn = conn
        self._conn.executescript(_SCHEMA)

    def read(self):
        row = self._conn.execute("SELECT phase, data FROM controller_state WHERE id=1").fetchone()
        if row is None:
            return {"phase": "EMPTY", "data": {}}
        phase, data_json = row
        return {"phase": phase, "data": json.loads(data_json)}

    def save(self, phase, data):
        now = int(time.time() * 1000)
        self._conn.execute(
            "INSERT INTO controller_state(id, phase, data, updated_ms) VALUES (1, ?, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET phase=excluded.phase, data=excluded.data, updated_ms=excluded.updated_ms",
            (phase, json.dumps(data), now),
        )
