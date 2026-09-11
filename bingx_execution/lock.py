"""Cross-process execution mutual exclusion for one (account, environment).

Independent review (first round) found that a single SQLite write
succeeding is NOT the same as "no other process/instance is mid-flight
through submit()": Coordinator.submit()'s own unresolved() check and its
later record_intent() are two SEPARATE statements, not one atomic unit.
This module closes that gap with an explicit, held-for-the-duration
advisory lock: a dedicated table plus a `BEGIN IMMEDIATE` transaction,
relying on SQLite's own single-writer guarantee to make the
"check-if-held, then claim" sequence atomic ACROSS connections/processes
sharing the same database file.

A SECOND round of review found two further gaps, both fixed here:

  - The lock only ever wrapped Coordinator.submit() itself, not the
    controller-level sequence around it (existing-order/position checks,
    preflight, journal writes) - two Controller.start() calls could
    interleave in that window and both end up ACKED with only one
    tracked in the (single-row) journal. This lock is now REENTRANT: the
    SAME ExecutionLock instance can acquire() while already holding it
    (nested `with lock.held():` blocks, e.g. Controller.start() holding
    it around a Coordinator.submit() call that reentrantly holds the
    same instance) without deadlocking or needing every caller to know
    whether an outer caller already holds it. Controller now shares its
    Coordinator's exact ExecutionLock instance (see coordinator.py's
    `lock` property) specifically so this reentrancy applies across both
    layers, not just within Coordinator itself.
  - A stale-timeout takeover let a slow-but-still-alive holder keep
    believing (`held_by_this_instance`) it still owned the lock after a
    second holder had already reclaimed it - a classic missing "fencing
    token" problem: `stale_after_ms` timing out a holder can never
    distinguish "truly dead" from "just slow", so a takeover must be
    detectable by the ORIGINAL holder, not just permitted for the new
    one. `held_by_this_instance` now always re-checks the DB row's
    current holder_token (never trusts stale in-memory state), and both
    a reentrant acquire() and heartbeat() now raise LockLost if the DB
    shows a DIFFERENT current holder - the original holder must treat
    that as "I no longer own this" and stop, never continue submitting
    orders as if nothing happened.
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


class LockLost(RuntimeError):
    """This holder previously acquired the lock, but the database now
    shows a DIFFERENT current holder (a stale-timeout takeover happened
    while this process was slow, paused, or otherwise didn't heartbeat in
    time). The caller must treat this exactly like never having held the
    lock at all - never continue a submission or state transition as if
    still authoritative."""


class ExecutionLock:
    """One instance typically lives inside one Coordinator, shared with
    that Coordinator's Controller (see Coordinator.lock), all wrapping
    the Ledger's own sqlite3.Connection (same file - the lock's scope is
    exactly the (account_fingerprint, environment) the Ledger is already
    bound to). Reentrant: the same instance may acquire() while already
    holding, tracked by a depth counter - only the outermost release()
    actually drops the DB row. `stale_after_ms` is a dead-holder timeout:
    a lock whose heartbeat is older than this may be reclaimed by a new
    caller; see LockLost for how the ORIGINAL holder detects that."""

    def __init__(self, conn, *, stale_after_ms: int = 30_000, clock=None):
        self._conn = conn
        self._conn.executescript(_SCHEMA)
        self._stale_after_ms = stale_after_ms
        self._clock = clock or (lambda: int(time.time() * 1000))
        self._token = None
        self._depth = 0

    @property
    def held_by_this_instance(self) -> bool:
        """Always re-checks the database row's CURRENT holder_token -
        never trusts in-memory state alone, since that's exactly what let
        a superseded (stale-timeout-reclaimed) holder keep believing it
        still owned the lock."""
        if self._token is None:
            return False
        row = self._conn.execute("SELECT holder_token FROM execution_lock WHERE id=1").fetchone()
        return row is not None and row[0] == self._token

    def acquire(self) -> None:
        if self._token is not None:
            # Reentrant re-acquire by this same instance - but first
            # verify we haven't been superseded by a stale-timeout
            # takeover while we held it (the fencing-token check).
            row = self._conn.execute("SELECT holder_token FROM execution_lock WHERE id=1").fetchone()
            if row is None or row[0] != self._token:
                lost_token = self._token
                self._token = None
                self._depth = 0
                raise LockLost(
                    f"this holder's lock (token={lost_token}) has been superseded by another holder - "
                    "a stale-timeout takeover happened while this process was slow/paused; refusing to "
                    "continue as if still held"
                )
            self._depth += 1
            return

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
        self._depth = 1

    def heartbeat(self) -> None:
        """Refreshes this holder's heartbeat AND verifies it is still the
        current holder - raises LockLost (and clears local state) if a
        takeover already happened, rather than silently no-op'ing."""
        if self._token is None:
            raise RuntimeError("cannot heartbeat: lock not held by this instance")
        cur = self._conn.execute(
            "UPDATE execution_lock SET heartbeat_ms=? WHERE id=1 AND holder_token=?", (self._clock(), self._token)
        )
        if cur.rowcount == 0:
            lost_token = self._token
            self._token = None
            self._depth = 0
            raise LockLost(
                f"this holder's lock (token={lost_token}) has been superseded by another holder - "
                "heartbeat found a different current holder"
            )

    def release(self) -> None:
        if self._token is None:
            return
        self._depth -= 1
        if self._depth > 0:
            return  # still held by an outer, reentrant caller
        self._conn.execute("DELETE FROM execution_lock WHERE id=1 AND holder_token=?", (self._token,))
        self._token = None
        self._depth = 0

    def held(self):
        """Context manager: acquire on enter, release on exit (even on
        exception) - reentrant, so nested `with lock.held():` blocks
        (e.g. Controller wrapping a call that itself calls
        Coordinator.submit(), which holds the SAME instance) compose
        safely without deadlocking."""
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
