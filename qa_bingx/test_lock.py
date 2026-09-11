"""Offline tests for bingx_execution/lock.py - cross-process execution
mutual exclusion. Two-connection tests use TWO SEPARATE sqlite3.connect()
calls against the SAME file (never the same Python connection object) -
SQLite's file-level locking is what actually makes this a genuine
cross-process test, not just a same-process convenience.
"""
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest

from bingx_execution.lock import ExecutionLock, LockHeld, LockLost

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class TempDb:
    """Tracks every connection opened against the temp file and closes
    them all on exit BEFORE deleting the file - Windows refuses to delete
    a file that's still open under any handle."""

    def __enter__(self):
        fd, self.path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        os.remove(self.path)
        self._conns = []
        return self

    def connect(self):
        conn = sqlite3.connect(self.path, isolation_level=None)
        conn.execute("PRAGMA journal_mode=WAL")
        self._conns.append(conn)
        return conn

    def __exit__(self, *exc):
        for conn in self._conns:
            try:
                conn.close()
            except Exception:
                pass
        for suffix in ("", "-wal", "-shm"):
            p = self.path + suffix
            if os.path.exists(p):
                os.remove(p)


class TestSingleHolder(unittest.TestCase):
    def test_acquire_then_release_allows_reacquire(self):
        with TempDb() as db:
            lock = ExecutionLock(db.connect(), clock=lambda: 1000)
            lock.acquire()
            self.assertTrue(lock.held_by_this_instance)
            lock.release()
            self.assertFalse(lock.held_by_this_instance)
            lock.acquire()  # must not raise
            lock.release()

    def test_reentrant_acquire_increments_depth_only_outermost_release_drops_row(self):
        """Third-round review, point 4: a Controller method holding the
        lock must be able to call into Coordinator.submit(), which also
        acquires the SAME instance - this must compose, not deadlock or
        raise, and the DB row must only be released once every nested
        acquire has a matching release."""
        with TempDb() as db:
            other_conn = db.connect()
            other = ExecutionLock(other_conn, clock=lambda: 1000)

            lock = ExecutionLock(db.connect(), clock=lambda: 1000)
            lock.acquire()   # depth 1
            lock.acquire()   # depth 2 - reentrant, must not raise
            self.assertTrue(lock.held_by_this_instance)
            with self.assertRaises(LockHeld):
                other.acquire()  # still held from outside - inner acquire didn't leak a release
            lock.release()   # depth 1 - row still held
            with self.assertRaises(LockHeld):
                other.acquire()
            lock.release()   # depth 0 - NOW actually released
            other.acquire()  # must not raise
            other.release()

    def test_release_when_not_held_is_a_no_op(self):
        with TempDb() as db:
            lock = ExecutionLock(db.connect(), clock=lambda: 1000)
            lock.release()  # must not raise

    def test_context_manager_releases_on_exception(self):
        with TempDb() as db:
            lock = ExecutionLock(db.connect(), clock=lambda: 1000)
            with self.assertRaises(ValueError):
                with lock.held():
                    self.assertTrue(lock.held_by_this_instance)
                    raise ValueError("boom")
            self.assertFalse(lock.held_by_this_instance)


class TestTwoLiveProcesses(unittest.TestCase):
    """Two genuinely separate connections (simulating two processes)
    racing for the SAME lock row."""

    def test_second_connection_refused_while_first_holds_it(self):
        with TempDb() as db:
            lock_a = ExecutionLock(db.connect(), clock=lambda: 1000)
            lock_b = ExecutionLock(db.connect(), clock=lambda: 1000)
            lock_a.acquire()
            with self.assertRaises(LockHeld):
                lock_b.acquire()
            lock_a.release()
            lock_b.acquire()  # now free - must not raise
            lock_b.release()

    def test_stale_lock_reclaimed_by_a_new_holder(self):
        """Simulates the original holder's process having crashed: its
        heartbeat is old enough to exceed stale_after_ms, so a second
        connection may reclaim the lock rather than being blocked
        forever by a holder that no longer exists."""
        with TempDb() as db:
            lock_a = ExecutionLock(db.connect(), stale_after_ms=5_000, clock=lambda: 1_000)
            lock_a.acquire()  # heartbeat_ms = 1000, never updated again (simulated crash)

            lock_b = ExecutionLock(db.connect(), stale_after_ms=5_000, clock=lambda: 1_000 + 5_001)
            lock_b.acquire()  # must not raise - the first holder's heartbeat is stale
            lock_b.release()

    def test_fresh_heartbeat_is_not_reclaimable(self):
        with TempDb() as db:
            lock_a = ExecutionLock(db.connect(), stale_after_ms=5_000, clock=lambda: 1_000)
            lock_a.acquire()

            lock_b = ExecutionLock(db.connect(), stale_after_ms=5_000, clock=lambda: 1_000 + 4_999)
            with self.assertRaises(LockHeld):
                lock_b.acquire()


class TestFencingAfterTakeover(unittest.TestCase):
    """Third-round review, point 5's exact repro: connection A acquires at
    clock=1000 and never releases (simulating a slow/paused process, not
    necessarily a dead one); connection B takes over at clock=32000 (past
    stale_after_ms=30000). Both `held_by_this_instance` reporting True
    afterward - and A's heartbeat not detecting the loss - would let a
    slow-but-alive A keep submitting orders as if still exclusive, which
    is exactly the "not a reliable single-executor guarantee" gap. A must
    detect the takeover the moment it re-checks (heartbeat or a
    reentrant acquire), never treat >30s alone as proof of A's death
    without A itself also being able to observe having lost ownership."""

    def test_held_by_this_instance_reflects_takeover_not_stale_memory(self):
        with TempDb() as db:
            lock_a = ExecutionLock(db.connect(), stale_after_ms=30_000, clock=lambda: 1_000)
            lock_a.acquire()
            self.assertTrue(lock_a.held_by_this_instance)

            lock_b = ExecutionLock(db.connect(), stale_after_ms=30_000, clock=lambda: 32_000)
            lock_b.acquire()  # stale - reclaims

            # The exact repro: A must NOT still report holding it.
            self.assertFalse(lock_a.held_by_this_instance)
            self.assertTrue(lock_b.held_by_this_instance)
            lock_b.release()

    def test_superseded_holders_heartbeat_raises_lock_lost(self):
        with TempDb() as db:
            lock_a = ExecutionLock(db.connect(), stale_after_ms=30_000, clock=lambda: 1_000)
            lock_a.acquire()

            lock_b = ExecutionLock(db.connect(), stale_after_ms=30_000, clock=lambda: 32_000)
            lock_b.acquire()

            with self.assertRaises(LockLost):
                lock_a.heartbeat()
            self.assertFalse(lock_a.held_by_this_instance)  # cleared, not left dangling
            lock_b.release()

    def test_superseded_holders_reentrant_acquire_raises_lock_lost(self):
        """A slow holder that calls acquire() again (e.g. a Controller
        method nesting a Coordinator.submit() call) after being
        superseded must be told immediately - not silently allowed to
        proceed as if nothing happened."""
        with TempDb() as db:
            lock_a = ExecutionLock(db.connect(), stale_after_ms=30_000, clock=lambda: 1_000)
            lock_a.acquire()

            lock_b = ExecutionLock(db.connect(), stale_after_ms=30_000, clock=lambda: 32_000)
            lock_b.acquire()

            with self.assertRaises(LockLost):
                lock_a.acquire()  # reentrant re-acquire, but the DB no longer agrees
            self.assertFalse(lock_a.held_by_this_instance)
            lock_b.release()

    def test_superseded_holder_release_is_a_safe_no_op(self):
        """After LockLost has already cleared local state, a subsequent
        release() (e.g. from a `finally` block or context manager exit)
        must not raise or attempt to delete a row it no longer owns."""
        with TempDb() as db:
            lock_a = ExecutionLock(db.connect(), stale_after_ms=30_000, clock=lambda: 1_000)
            lock_a.acquire()
            lock_b = ExecutionLock(db.connect(), stale_after_ms=30_000, clock=lambda: 32_000)
            lock_b.acquire()

            with self.assertRaises(LockLost):
                lock_a.heartbeat()
            lock_a.release()  # must not raise, must not touch B's row
            self.assertTrue(lock_b.held_by_this_instance)
            lock_b.release()


def _try_acquire_in_subprocess(db_path: str, *, clock_ms: int, stale_after_ms: int = 30_000, timeout: float = 30.0) -> str:
    """Spawns a genuinely SEPARATE OS process (not just another
    connection/thread within this test process) that tries to acquire
    the lock at `db_path` once and reports the outcome - a real
    cross-process contention test, per the third-round review's explicit
    "加入真正多程序測試" requirement."""
    script = (
        "import sqlite3\n"
        "from bingx_execution.lock import ExecutionLock, LockHeld\n"
        f"conn = sqlite3.connect({db_path!r}, isolation_level=None)\n"
        "conn.execute('PRAGMA journal_mode=WAL')\n"
        f"lock = ExecutionLock(conn, stale_after_ms={stale_after_ms!r}, clock=lambda: {clock_ms!r})\n"
        "try:\n"
        "    lock.acquire()\n"
        "    print('ACQUIRED')\n"
        "    lock.release()\n"
        "except LockHeld:\n"
        "    print('BLOCKED')\n"
        "conn.close()\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, timeout=timeout, cwd=_REPO_ROOT,
    )
    if result.returncode != 0:
        raise AssertionError(f"subprocess failed: stdout={result.stdout!r} stderr={result.stderr!r}")
    return result.stdout.strip()


class TestRealMultiProcess(unittest.TestCase):
    """Genuinely separate OS processes (via subprocess.run, not multiple
    connections/threads inside this one test process) racing for the
    same lock row on a real, on-disk database file."""

    def test_real_second_process_blocked_while_this_process_holds_lock(self):
        with TempDb() as db:
            lock = ExecutionLock(db.connect(), clock=lambda: 1000)
            lock.acquire()
            try:
                outcome = _try_acquire_in_subprocess(db.path, clock_ms=1000)
                self.assertEqual(outcome, "BLOCKED")
            finally:
                lock.release()

    def test_real_second_process_succeeds_after_this_process_releases(self):
        with TempDb() as db:
            lock = ExecutionLock(db.connect(), clock=lambda: 1000)
            lock.acquire()
            lock.release()
            outcome = _try_acquire_in_subprocess(db.path, clock_ms=1000)
            self.assertEqual(outcome, "ACQUIRED")

    def test_real_second_process_reclaims_a_stale_lock(self):
        with TempDb() as db:
            lock = ExecutionLock(db.connect(), stale_after_ms=5_000, clock=lambda: 1_000)
            lock.acquire()  # never released - simulates this process being gone
            outcome = _try_acquire_in_subprocess(db.path, clock_ms=1_000 + 5_001, stale_after_ms=5_000)
            self.assertEqual(outcome, "ACQUIRED")


class TestRealCloseAndReopen(unittest.TestCase):
    """Point 6's explicit requirement: a restart test must ACTUALLY close
    and reopen the database connection, not just reuse the same Python
    object under a different name."""

    def test_lock_state_survives_a_real_close_and_reopen(self):
        with TempDb() as db:
            conn = db.connect()
            lock = ExecutionLock(conn, clock=lambda: 1000)
            lock.acquire()
            conn.close()  # genuine close - simulates the process exiting mid-hold
            db._conns.remove(conn)

            conn2 = db.connect()  # genuine reopen - a NEW connection object
            lock2 = ExecutionLock(conn2, stale_after_ms=5_000, clock=lambda: 1_000 + 10_000)
            lock2.acquire()  # the old holder's heartbeat is now stale - reclaimable
            lock2.release()


if __name__ == "__main__":
    unittest.main()
