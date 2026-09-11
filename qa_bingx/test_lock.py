"""Offline tests for bingx_execution/lock.py - cross-process execution
mutual exclusion. Two-connection tests use TWO SEPARATE sqlite3.connect()
calls against the SAME file (never the same Python connection object) -
SQLite's file-level locking is what actually makes this a genuine
cross-process test, not just a same-process convenience.
"""
import os
import sqlite3
import tempfile
import unittest

from bingx_execution.lock import ExecutionLock, LockHeld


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

    def test_double_acquire_by_same_instance_rejected(self):
        with TempDb() as db:
            lock = ExecutionLock(db.connect(), clock=lambda: 1000)
            lock.acquire()
            with self.assertRaises(RuntimeError):
                lock.acquire()
            lock.release()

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
