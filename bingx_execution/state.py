"""SQLite intent ledger for BingX order attempts.

Same discipline as the Binance draft's TESTNET_EXECUTION_GUIDE: a stable
local identity and full intended parameters are persisted BEFORE the
network call, in the same transaction model. For BingX specifically
(see client.py/adapter.py docstrings) this local record is MORE
important than for Binance, because BingX does not accept a
caller-supplied order ID - if create_order() times out with no orderId
captured, this local row plus a later account reconciliation pass is the
ONLY way to figure out what was attempted.
"""
import json
import os
import sqlite3
import time


SCHEMA_VERSION = "bingx_execution_state_v1"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS order_intents (
    local_id TEXT PRIMARY KEY,
    symbol TEXT NOT NULL,
    side TEXT NOT NULL,
    position_side TEXT,
    order_type TEXT NOT NULL,
    quantity TEXT NOT NULL,
    price TEXT,
    stop_price TEXT,
    reduce_only INTEGER NOT NULL,
    created_ms INTEGER NOT NULL,
    -- lifecycle: INTENDED -> SENT -> (UNKNOWN | ACKED | REJECTED) -> RECONCILED
    lifecycle TEXT NOT NULL,
    order_id TEXT,
    last_status TEXT,
    last_updated_ms INTEGER NOT NULL,
    note TEXT
);

CREATE TABLE IF NOT EXISTS alerts (
    alert_id TEXT PRIMARY KEY,
    created_ms INTEGER NOT NULL,
    severity TEXT NOT NULL,
    reason_code TEXT NOT NULL,
    detail TEXT,
    requires_human INTEGER NOT NULL
);
"""

LIFECYCLE_INTENDED = "INTENDED"
LIFECYCLE_SENT = "SENT"
LIFECYCLE_UNKNOWN = "UNKNOWN"
LIFECYCLE_ACKED = "ACKED"
LIFECYCLE_REJECTED = "REJECTED"
LIFECYCLE_RECONCILED = "RECONCILED"


class VersionMismatch(RuntimeError):
    pass


class Ledger:
    def __init__(self, db_path: str, *, code_fingerprint: str):
        is_new = not os.path.exists(db_path)
        self._conn = sqlite3.connect(db_path, isolation_level=None)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(_SCHEMA)
        if is_new:
            self._conn.execute(
                "INSERT INTO meta(key, value) VALUES (?, ?), (?, ?)",
                ("schema_version", SCHEMA_VERSION, "code_fingerprint", code_fingerprint),
            )
        else:
            row = self._conn.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
            if row is None or row[0] != SCHEMA_VERSION:
                raise VersionMismatch(f"ledger schema_version mismatch: expected {SCHEMA_VERSION!r}, found {row}")
            row = self._conn.execute("SELECT value FROM meta WHERE key='code_fingerprint'").fetchone()
            if row is None or row[0] != code_fingerprint:
                raise VersionMismatch(
                    "ledger code_fingerprint mismatch - refusing to silently reopen a ledger written by "
                    "different adapter/config code; open a new ledger or review the change explicitly"
                )

    def close(self):
        self._conn.close()

    def record_intent(self, local_id, *, symbol, side, position_side, order_type,
                       quantity, price=None, stop_price=None, reduce_only=False, note=None):
        """Must be called and committed BEFORE the network call. Raises on
        a duplicate local_id rather than silently overwriting - a caller
        reusing a local_id is a bug, not something to paper over."""
        now = int(time.time() * 1000)
        self._conn.execute(
            "INSERT INTO order_intents(local_id, symbol, side, position_side, order_type, quantity, price, "
            "stop_price, reduce_only, created_ms, lifecycle, order_id, last_status, last_updated_ms, note) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (local_id, symbol, side, position_side, order_type, str(quantity),
             None if price is None else str(price), None if stop_price is None else str(stop_price),
             1 if reduce_only else 0, now, LIFECYCLE_INTENDED, None, None, now, note),
        )

    def mark_sent(self, local_id):
        self._transition(local_id, LIFECYCLE_SENT)

    def mark_unknown(self, local_id, *, note=None):
        """The network call's outcome could not be determined (timeout,
        5xx, disconnect). This row now REQUIRES a reconciliation pass
        before the caller is allowed to send anything else for this
        symbol - enforced by the caller layer checking has_unresolved(),
        not by this ledger refusing writes (the ledger's job is to record
        truth, not to embed policy)."""
        self._transition(local_id, LIFECYCLE_UNKNOWN, note=note)

    def mark_acked(self, local_id, *, order_id, status):
        self._transition(local_id, LIFECYCLE_ACKED, order_id=order_id, status=status)

    def mark_rejected(self, local_id, *, note=None):
        self._transition(local_id, LIFECYCLE_REJECTED, note=note)

    def mark_reconciled(self, local_id, *, order_id=None, status=None, note=None):
        self._transition(local_id, LIFECYCLE_RECONCILED, order_id=order_id, status=status, note=note)

    def _transition(self, local_id, lifecycle, *, order_id=None, status=None, note=None):
        now = int(time.time() * 1000)
        existing = self.get(local_id)
        if existing is None:
            raise KeyError(f"no such local_id: {local_id!r} - intent must be recorded before any transition")
        self._conn.execute(
            "UPDATE order_intents SET lifecycle=?, order_id=COALESCE(?, order_id), "
            "last_status=COALESCE(?, last_status), last_updated_ms=?, "
            "note=COALESCE(?, note) WHERE local_id=?",
            (lifecycle, order_id, status, now, note, local_id),
        )

    def get(self, local_id):
        row = self._conn.execute("SELECT * FROM order_intents WHERE local_id=?", (local_id,)).fetchone()
        if row is None:
            return None
        cols = [d[0] for d in self._conn.execute("SELECT * FROM order_intents LIMIT 0").description]
        return dict(zip(cols, row))

    def unresolved(self, symbol=None):
        """Rows in UNKNOWN or SENT-without-a-terminal-transition - these
        block new order intents for the affected symbol until a
        reconciliation pass explicitly resolves them."""
        query = "SELECT local_id FROM order_intents WHERE lifecycle IN (?, ?)"
        params = [LIFECYCLE_SENT, LIFECYCLE_UNKNOWN]
        if symbol is not None:
            query += " AND symbol=?"
            params.append(symbol)
        return [r[0] for r in self._conn.execute(query, params).fetchall()]

    def record_alert(self, alert_id, *, severity, reason_code, detail=None, requires_human=True):
        """Idempotent by alert_id - a duplicate alert_id is silently
        deduplicated (INSERT OR IGNORE), matching the Binance draft's
        own documented dedup-by-reason behavior."""
        now = int(time.time() * 1000)
        self._conn.execute(
            "INSERT OR IGNORE INTO alerts(alert_id, created_ms, severity, reason_code, detail, requires_human) "
            "VALUES (?,?,?,?,?,?)",
            (alert_id, now, severity, reason_code, json.dumps(detail) if detail is not None else None, 1 if requires_human else 0),
        )
