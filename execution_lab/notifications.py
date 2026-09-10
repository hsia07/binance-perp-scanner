"""Separate-process HTTPS alert outbox. Never sends account or order payloads.

At-least-once delivery: a receiver must deduplicate the stable alert ID.
Network timeouts can mean delivery happened. No exchange credentials are read.
"""
import hashlib
import json
import sqlite3
import time
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request, build_opener

from .client import NoRedirect, OrdersLocked


class AlertDelivery:
    def __init__(self, path, endpoint, *, enabled=False, transport=None, clock=None):
        if enabled is not True:
            raise OrdersLocked("external alert delivery requires explicit enable")
        parts = urlsplit(endpoint)
        if parts.scheme != "https" or not parts.hostname or parts.username or parts.password or parts.fragment:
            raise ValueError("explicit HTTPS webhook required; no credentials in URL userinfo")
        self.endpoint, self.transport = endpoint, transport or self._http
        self.destination = hashlib.sha256(endpoint.encode()).hexdigest()
        self.clock = clock or (lambda: int(time.time()))
        self.db = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=rw", uri=True, isolation_level=None)
        self.db.execute("PRAGMA busy_timeout=5000")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.execute("CREATE TABLE IF NOT EXISTS deliveries (alert TEXT, destination TEXT, status TEXT, attempts INTEGER, due INTEGER, PRIMARY KEY(alert,destination))")

    @staticmethod
    def _http(endpoint, payload):
        body = json.dumps(payload, sort_keys=True).encode()
        request = Request(endpoint, body, {"Content-Type": "application/json", "Idempotency-Key": payload["id"]}, method="POST")
        try:
            with build_opener(NoRedirect()).open(request, timeout=5) as response:
                return response.status
        except Exception:
            return 0  # No URLs, response bodies or secrets in logs/database.

    def once(self):
        now = self.clock()
        self.db.execute("BEGIN IMMEDIATE")
        try:
            self.db.execute("INSERT OR IGNORE INTO deliveries SELECT id, ?, 'PENDING', 0, 0 FROM alerts", (self.destination,))
            row = self.db.execute("SELECT a.id,a.body,d.attempts FROM alerts a JOIN deliveries d ON a.id=d.alert WHERE d.destination=? AND d.status!='DELIVERED' AND d.attempts<5 AND d.due<=? ORDER BY a.rowid LIMIT 1", (self.destination, now)).fetchone()
            if row:
                self.db.execute("UPDATE deliveries SET status='IN_FLIGHT',attempts=attempts+1,due=? WHERE alert=? AND destination=?", (now + 60, row[0], self.destination))
            self.db.execute("COMMIT")
        except BaseException:
            self.db.execute("ROLLBACK")
            raise
        if row is None:
            return "NOTHING_DUE"
        original = json.loads(row[1])
        payload = {k: original[k] for k in ("id", "severity", "reason", "environment", "requires_supervision")}
        try:
            status = self.transport(self.endpoint, payload)
            delivered = type(status) is int and 200 <= status < 300
        except Exception:
            delivered = False
        # The transaction ended before HTTP; notifications cannot hold the trading lock.
        state = "DELIVERED" if delivered else ("EXHAUSTED" if row[2] >= 4 else "RETRY_PENDING")
        self.db.execute("UPDATE deliveries SET status=?,due=? WHERE alert=? AND destination=? AND attempts=? AND status='IN_FLIGHT'",
                        (state, now + min(3600, 60 * 2 ** row[2]), row[0], self.destination, row[2] + 1))
        return state

    def close(self):
        self.db.close()
