"""SQLite intent ledger for BingX order attempts.

Same discipline as the Binance draft's TESTNET_EXECUTION_GUIDE: a stable
local identity and full intended parameters are persisted BEFORE the
network call, in the same transaction model. For BingX specifically
(see client.py/adapter.py docstrings) this local record is MORE
important than for Binance, because BingX does not accept a
caller-supplied order ID - if create_order() times out with no orderId
captured, this local row plus a later account reconciliation pass is the
ONLY way to figure out what was attempted.

External review (PR #5 blocker 5) found three real gaps in the original
version of this module, all fixed here:
  1. unresolved() existed but nothing enforced it - a caller could record
     a second same-symbol intent even while an earlier one was UNKNOWN.
     Enforcement now lives in bingx_execution/coordinator.py, which is the
     only sanctioned way to submit an order through this ledger; but the
     ledger itself also gained (2) and (3) below as its own defenses.
  2. Lifecycle transitions were unconstrained - any mark_*() could be
     called from any state. _ALLOWED_TRANSITIONS + InvalidTransition now
     enforce a fixed state machine.
  3. mark_reconciled() accepted no evidence at all - a caller could mark a
     row RECONCILED with no order_id, no status, and no explanation. It
     now requires a non-empty `evidence` string on every call.
"""
import json
import os
import sqlite3
import time


SCHEMA_VERSION = "bingx_execution_state_v2"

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
    -- lifecycle: INTENDED -> SENT -> (UNKNOWN | ACKED | REJECTED); UNKNOWN -> RECONCILED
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

# A fixed state machine (PR #5 blocker 5, gap 2). Anything not listed as a
# value here is refused by _transition() via InvalidTransition, regardless
# of which mark_*() method the caller invokes.
_ALLOWED_TRANSITIONS = {
    LIFECYCLE_INTENDED: frozenset({LIFECYCLE_SENT}),
    LIFECYCLE_SENT: frozenset({LIFECYCLE_UNKNOWN, LIFECYCLE_ACKED, LIFECYCLE_REJECTED}),
    LIFECYCLE_UNKNOWN: frozenset({LIFECYCLE_RECONCILED}),
    LIFECYCLE_ACKED: frozenset(),
    LIFECYCLE_REJECTED: frozenset(),
    LIFECYCLE_RECONCILED: frozenset(),
}

# Reconciliation evidence reasons that are allowed to carry no order_id/
# status - only for the deliberate "confirmed nothing was ever created"
# case, never as a way to skip citing evidence.
NO_ORDER_EVIDENCE = "NO_MATCHING_ORDER_CONFIRMED_ABSENT"


class VersionMismatch(RuntimeError):
    pass


class InvalidTransition(RuntimeError):
    pass


class Ledger:
    def __init__(self, db_path: str, *, code_fingerprint: str, account_fingerprint: str, environment: str):
        """account_fingerprint and environment bind this ledger file to
        exactly one (account, environment) pair, in addition to
        code_fingerprint's existing binding to one adapter/config version.
        Reopening the same file with a different value for ANY of the
        three is refused - a ledger written against one BingX account or
        environment must never be silently reused for another (PR #5
        blocker 5, gap: "binding to account/environment/config")."""
        if not code_fingerprint or not account_fingerprint or not environment:
            raise ValueError("code_fingerprint, account_fingerprint and environment are all required")
        is_new = not os.path.exists(db_path)
        self._conn = sqlite3.connect(db_path, isolation_level=None)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(_SCHEMA)
        if is_new:
            self._conn.execute(
                "INSERT INTO meta(key, value) VALUES (?, ?), (?, ?), (?, ?), (?, ?)",
                (
                    "schema_version", SCHEMA_VERSION,
                    "code_fingerprint", code_fingerprint,
                    "account_fingerprint", account_fingerprint,
                    "environment", environment,
                ),
            )
        else:
            self._verify_meta("schema_version", SCHEMA_VERSION)
            self._verify_meta("code_fingerprint", code_fingerprint)
            self._verify_meta("account_fingerprint", account_fingerprint)
            self._verify_meta("environment", environment)
        self.code_fingerprint = code_fingerprint
        self.account_fingerprint = account_fingerprint
        self.environment = environment

    @property
    def connection(self):
        """The raw sqlite3.Connection, exposed for
        bingx_execution.journal.ControllerJournal to share the same file
        (and therefore the same SQLite-level lock) - never for a caller to
        write to order_intents/meta directly."""
        return self._conn

    def _verify_meta(self, key, expected):
        row = self._conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        if row is None or row[0] != expected:
            raise VersionMismatch(
                f"ledger meta mismatch for {key!r}: expected {expected!r}, found {row[0] if row else None!r} - "
                "refusing to silently reopen a ledger written by a different adapter/account/environment; "
                "open a new ledger or review the change explicitly"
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
        symbol - enforced by bingx_execution.coordinator.Coordinator,
        which checks unresolved() before every submit()."""
        self._transition(local_id, LIFECYCLE_UNKNOWN, note=note)

    def mark_acked(self, local_id, *, order_id, status):
        self._transition(local_id, LIFECYCLE_ACKED, order_id=order_id, status=status)

    def mark_rejected(self, local_id, *, note=None):
        self._transition(local_id, LIFECYCLE_REJECTED, note=note)

    def mark_reconciled(self, local_id, *, evidence, order_id=None, status=None, note=None):
        """Only reachable from UNKNOWN (see _ALLOWED_TRANSITIONS). Requires
        a non-empty `evidence` string describing HOW this was confirmed
        (e.g. "matched open_orders() by side/position_side/quantity", or
        the literal NO_MATCHING_ORDER_CONFIRMED_ABSENT sentinel for a
        deliberate, checked "nothing was ever created" conclusion).
        Calling this with no evidence at all - which the pre-review
        version allowed - is refused outright (PR #5 blocker 5, gap 3)."""
        if not evidence or not str(evidence).strip():
            raise ValueError(
                "mark_reconciled requires a non-empty `evidence` string describing how the outcome "
                "was confirmed - reconciliation must never be a bare status flip with no citation"
            )
        if order_id is None and status is None and evidence != NO_ORDER_EVIDENCE:
            raise ValueError(
                f"mark_reconciled with no order_id/status must use evidence={NO_ORDER_EVIDENCE!r} "
                "to make explicit that absence-of-order was itself confirmed, not assumed"
            )
        combined_note = f"[evidence={evidence}]" + (f" {note}" if note else "")
        self._transition(local_id, LIFECYCLE_RECONCILED, order_id=order_id, status=status, note=combined_note)

    def _transition(self, local_id, lifecycle, *, order_id=None, status=None, note=None):
        now = int(time.time() * 1000)
        existing = self.get(local_id)
        if existing is None:
            raise KeyError(f"no such local_id: {local_id!r} - intent must be recorded before any transition")
        current = existing["lifecycle"]
        allowed = _ALLOWED_TRANSITIONS.get(current, frozenset())
        if lifecycle not in allowed:
            raise InvalidTransition(
                f"local_id {local_id!r}: {current} -> {lifecycle} is not an allowed transition "
                f"(allowed from {current}: {sorted(allowed) or 'none - terminal state'})"
            )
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
        reconciliation pass explicitly resolves them. Merely calling this
        does not itself block anything - bingx_execution.coordinator.
        Coordinator.submit() is what actually enforces the lock (see that
        module's docstring for why the enforcement lives one layer up)."""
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
