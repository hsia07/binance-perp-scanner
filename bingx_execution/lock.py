"""Cross-process execution mutual exclusion for one (account, environment).

Independent review found that a single SQLite write succeeding is NOT
the same as "no other process/instance is mid-flight through submit()":
Coordinator.submit()'s own unresolved() check and its later
record_intent() are two SEPARATE statements, not one atomic unit - two
processes can each observe unresolved()==[] before either one commits
record_intent(), and both proceed to call create_order(), producing two
real exchange orders where only one intent should ever have existed for
that symbol.

This module closes that gap with an explicit, held-for-the-duration
advisory lock: a dedicated table plus a `BEGIN IMMEDIATE` transaction,
relying on SQLite's own single-writer guarantee to make the
"check-if-held, then claim" sequence atomic ACROSS connections/processes
sharing the same database file - not just atomic within one Python
process. Coordinator.submit() acquires this lock BEFORE the
unresolved() check and holds it through the entire
record_intent -> network call -> resolve sequence, releasing it only
once that whole sequence has committed a terminal-or-UNKNOWN outcome.
"""
import os
import socket
import sqlite3
import time
import uuid


_SCHEMA = """
CREATE TABLE IF NOT EXISTS execution_lock (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    holder_token TEXT NOT NULL,
    holder_pid INTEGER NOT NULL,
    holder_host TEXT NOT NULL,
    acquired_ms INTEGER NOT NULL,
    heartbeat_ms INTEGER NOT NULL
);
"""


class LockHeld(RuntimeError):
    """Another holder currently owns the execution lock and has not gone
    stale - the caller must not proceed with anything that would mutate
    order intents for this (account, environment)."""


class ExecutionLock:
    """One instance typically lives inside one Coordinator, sharing the
    Ledger's own sqlite3.Connection (same file - the lock's scope is
    exactly the (account_fingerprint, environment) the Ledger is already
    bound to). `stale_after_ms` is a dead-holder timeout: a lock whose
    heartbeat is older than this is treated as abandoned (its holding
    process presumably crashed) and may be reclaimed by a new caller -
    never held forever by a process that no longer exists."""

    def __init__(self, conn, *, stale_after_ms: int = 30_000, clock=None):
        self._conn = conn
        self._conn.executescript(_SCHEMA)
        self._stale_after_ms = stale_after_ms
        self._clock = clock or (lambda: int(time.time() * 1000))
        self._token = None

    @property
    def held_by_this_instance(self) -> bool:
        return self._token is not None

    def acquire(self) -> None:
        if self._token is not None:
            raise RuntimeError("ExecutionLock.acquire called while already held by this instance")
        token = uuid.uuid4().hex
        now = self._clock()
        try:
            self._conn.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as exc:
            # Another connection (a different process, in the real
            # cross-process case) holds SQLite's own write lock right
            # now - this is the file-level equivalent of LockHeld, not a
            # logic-level check this class made itself, but callers
            # should only need to catch ONE exception type either way.
            raise LockHeld(f"could not begin an immediate transaction to acquire the lock: {exc}") from exc
        try:
            row = self._conn.execute("SELECT heartbeat_ms FROM execution_lock WHERE id=1").fetchone()
            if row is not None:
                (heartbeat_ms,) = row
                if now - heartbeat_ms <= self._stale_after_ms:
                    self._conn.execute("ROLLBACK")
                    raise LockHeld(
                        f"execution lock is held and not stale (heartbeat_ms={heartbeat_ms}, now={now}, "
                        f"stale_after_ms={self._stale_after_ms})"
                    )
            self._conn.execute(
                "INSERT INTO execution_lock(id, holder_token, holder_pid, holder_host, acquired_ms, heartbeat_ms) "
                "VALUES (1, ?, ?, ?, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET holder_token=excluded.holder_token, holder_pid=excluded.holder_pid, "
                "holder_host=excluded.holder_host, acquired_ms=excluded.acquired_ms, heartbeat_ms=excluded.heartbeat_ms",
                (token, os.getpid(), socket.gethostname(), now, now),
            )
            self._conn.execute("COMMIT")
        except LockHeld:
            raise
        except Exception:
            self._conn.execute("ROLLBACK")
            raise
        self._token = token

    def heartbeat(self) -> None:
        if self._token is None:
            raise RuntimeError("cannot heartbeat: lock not held by this instance")
        self._conn.execute(
            "UPDATE execution_lock SET heartbeat_ms=? WHERE id=1 AND holder_token=?", (self._clock(), self._token)
        )

    def release(self) -> None:
        if self._token is None:
            return
        self._conn.execute("DELETE FROM execution_lock WHERE id=1 AND holder_token=?", (self._token,))
        self._token = None

    def held(self):
        """Context manager: acquire on enter, release on exit (even on
        exception) - the idiomatic way Coordinator.submit() wraps its
        whole record-intent-through-resolve sequence."""
        return _LockContext(self)


class _LockContext:
    def __init__(self, lock: ExecutionLock):
        self._lock = lock

    def __enter__(self):
        self._lock.acquire()
        return self._lock

    def __exit__(self, exc_type, exc, tb):
        self._lock.release()
        return False
