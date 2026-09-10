"""Optional demo user stream. Events are evidence/wakeups, never order authority.

REST reconciliation remains authoritative for this experimental controller.
No event directly changes cash, adopts positions, or resubmits an unknown order.
"""
from decimal import Decimal
import json
import logging
import re

from trading_core.models import digest
from .client import ExchangeError, OrdersLocked

DEMO_STREAM = "wss://demo-fstream.binance.com/private/ws/"


class StreamFailure(RuntimeError):
    pass


def socket_connect(url):
    # Optional dependency, imported only by explicitly selected stream mode.
    import websockets
    if websockets.__version__ != "16.0":
        raise StreamFailure("install the reviewed optional websockets==16.0 dependency")
    from websockets.sync.client import connect
    logger = logging.Logger("demo-stream-redacted")
    logger.addHandler(logging.NullHandler())
    logger.propagate = False
    # No API key headers. The URL's listenKey must never reach logs/exceptions.
    return connect(url, open_timeout=8, close_timeout=2, ping_interval=20, ping_timeout=10,
                   max_size=65536, max_queue=32, compression=None, logger=logger)


class UserStream:
    def __init__(self, controller, *, connector=None):
        self.controller, self.client, self.journal = controller, controller.client, controller.journal
        self.connector = connector or socket_connect
        self.socket = None
        self.key = None
        self.renew_at = 0
        self.opened_ms = 0

    def _listen_key(self, method):
        if not self.client.orders_enabled:
            raise OrdersLocked("explicit demo enable required for user stream")
        try:
            status, data = self.client.transport(method, "/fapi/v1/listenKey", {},
                          {"X-MBX-APIKEY": self.client.credentials.key})
            if status != 200 or not isinstance(data, dict) or not re.fullmatch(r"[A-Za-z0-9_-]{16,256}", data.get("listenKey", "")):
                raise StreamFailure("listen key response rejected")
            return data["listenKey"]
        except Exception:
            raise StreamFailure("listen key request failed") from None

    def block(self, reason):
        with self.journal.lock():
            state = self.journal.read()
            stream = state.setdefault("stream", {})
            stream.update(required=True, ready=False, needs_reconcile=True, reason=reason)
            if state["phase"] != "DONE":
                state.update(phase="HALTED", reason=reason)
            self.journal.save(state, reason)

    def open(self):
        if not self.client.orders_enabled:
            raise OrdersLocked("stream requires explicit demo enable")
        with self.journal.lock():
            state = self.journal.read()
            state.setdefault("stream", {}).update(required=True, ready=False, needs_reconcile=True)
            self.journal.save(state, "STREAM_CONNECTING")
        try:
            self.key = self._listen_key("POST")
            self.socket = self.connector(DEMO_STREAM + self.key)
            self.opened_ms = self.client.clock()
            self.renew_at = self.opened_ms + 30 * 60 * 1000
            # Verify socket liveness and drain queued events before REST reconciliation.
            self.poll()
            return self.reconcile()
        except Exception:
            self.block("STREAM_CONNECT_FAILED")
            self.close()
            raise StreamFailure("stream connection failed; inspect local alert") from None

    def ingest(self, event):
        try:
            return self._ingest(event)
        except (ValueError, KeyError, TypeError, ArithmeticError):
            self.block("STREAM_INVALID_EVENT")
            raise StreamFailure("invalid stream event") from None

    def _ingest(self, event):
        if not isinstance(event, dict) or not isinstance(event.get("e"), str):
            raise ValueError("invalid event")
        kind = event["e"]
        if kind == "listenKeyExpired":
            self.block("STREAM_KEY_EXPIRED")
            raise StreamFailure("stream expired")
        if type(event.get("E")) is not int or event["E"] < 0 or event["E"] > self.client.clock() + 2000:
            raise ValueError("invalid event time")
        # Whitelist only fields needed for evidence. Never store a listenKey.
        record = {"e": kind, "E": event["E"]}
        if kind == "ORDER_TRADE_UPDATE":
            row = event["o"]
            record["o"] = {k: row[k] for k in ("s", "c", "S", "i", "x", "X", "z")}
            qty = Decimal(str(row["z"]))
            if not qty.is_finite() or qty < 0 or type(row["i"]) is not int or row["i"] < 0:
                raise ValueError("invalid cumulative fill")
            if row["x"] == "TRADE":
                for name in ("l", "L"):
                    value = Decimal(str(row[name]))
                    if not value.is_finite() or value <= 0:
                        raise ValueError("invalid trade")
                if type(row["t"]) is not int or row["t"] < 0:
                    raise ValueError("invalid trade ID")
                record["o"].update({k: row[k] for k in ("t", "l", "L")})
        event_id = digest(record)
        with self.journal.lock():
            state = self.journal.read()
            stream = state.setdefault("stream", {})
            seen = stream.setdefault("events", {})
            if event_id in seen:
                return "DUPLICATE_EVENT"
            if len(seen) >= 10000:
                raise ValueError("single-plan event capacity exceeded")
            seen[event_id] = record
            stream.update(needs_reconcile=True, ready=False, last_event_ms=event["E"])
            if kind == "ORDER_TRADE_UPDATE":
                row = record["o"]
                owned = {a["id"]: a for a in state["actions"].values() if "id" in a}
                action = owned.get(row["c"])
                if not action or row["s"] != state.get("plan", {}).get("symbol") or row["S"] != action["payload"]["side"]:
                    state.update(phase="HALTED", reason="STREAM_ORDER_OWNERSHIP_UNRESOLVED")
                elif row["x"] == "TRADE":
                    key = digest([row["s"], row["i"], row["t"]])
                    trade = {k: row[k] for k in ("s", "i", "t", "l", "L")}
                    trades = stream.setdefault("trades", {})
                    if key in trades and trades[key] != trade:
                        raise ValueError("same trade ID has conflicting execution details")
                    trades[key] = trade
            elif kind in {"MARGIN_CALL", "CONDITIONAL_ORDER_TRIGGER_REJECT", "ACCOUNT_CONFIG_UPDATE"}:
                state.update(phase="HALTED", reason="STREAM_" + kind)
            self.journal.save(state, "STREAM_EVENT")
        return "RECONCILE_REQUIRED"

    def poll(self):
        try:
            if not self.socket or self.client.clock() - self.opened_ms >= 23 * 3600000:
                raise StreamFailure("stream rotation required")
            if self.client.clock() >= self.renew_at:
                if self._listen_key("PUT") != self.key:
                    raise StreamFailure("listen key changed")
                self.renew_at = self.client.clock() + 30 * 60 * 1000
            # Quiet accounts need a transport heartbeat, not artificial account events.
            if not self.socket.ping().wait(3):
                raise StreamFailure("stream heartbeat timed out")
            for _ in range(100):
                try:
                    raw = self.socket.recv(timeout=0)
                except TimeoutError:
                    break
                if not isinstance(raw, str) or len(raw.encode()) > 65536:
                    raise StreamFailure("invalid stream message size/type")
                self.ingest(json.loads(raw))
            else:
                raise StreamFailure("stream backlog exceeds supervised limit")
            with self.journal.lock():
                state = self.journal.read()
                state.setdefault("stream", {})["heartbeat_ms"] = self.client.clock()
                self.journal.save(state, "STREAM_HEARTBEAT")
        except Exception:
            self.block("STREAM_INTERRUPTED")
            raise StreamFailure("stream interrupted; REST recovery required") from None

    def reconcile(self):
        state = self.journal.read()
        if state["phase"] == "EMPTY":
            snap = self.controller._snapshot()
            if self.controller._positions(snap) or snap["orders"] or snap["algos"]:
                self.block("STREAM_PREFLIGHT_NOT_EMPTY")
                return self.journal.read()
        else:
            state = self.controller.tick()
        with self.journal.lock():
            state = self.journal.read()
            stream = state.setdefault("stream", {})
            stream.update(ready=state["phase"] != "HALTED", needs_reconcile=state["phase"] == "HALTED",
                          reconciled_ms=self.client.clock())
            self.journal.save(state, "STREAM_RECONCILED")
        return state

    def close(self):
        if self.socket:
            try:
                self.socket.close()
            except Exception:
                pass
        self.socket, self.key = None, None
        with self.journal.lock():
            state = self.journal.read()
            state.setdefault("stream", {}).update(ready=False, needs_reconcile=True)
            self.journal.save(state, "STREAM_CLOSED")
        # Do not DELETE a listenKey that another client on the account may share.
