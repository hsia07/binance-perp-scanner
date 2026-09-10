"""Single-plan testnet execution experiment. Not a production trading engine.

Requires an initially empty, exclusive, one-way, single-asset demo account.
Stops and targets are exchange-side closePosition algos, with polled exits as fallback.
One journal accepts exactly one plan. There is no reset/resume-risk override.
"""
from dataclasses import asdict, dataclass
from decimal import Decimal
import math
import uuid

from .client import ExchangeError, OrdersLocked, identity, number

TERMINAL = {"FILLED", "CANCELED", "EXPIRED", "EXPIRED_IN_MATCH", "REJECTED"}
ALGO_TERMINAL = {"FINISHED", "CANCELED", "EXPIRED", "REJECTED"}


def positive(value):
    n = float(value)
    if not math.isfinite(n) or n <= 0:
        raise ValueError("expected finite positive number")
    return n


@dataclass(frozen=True)
class Plan:
    symbol: str
    side: str
    quantity: str
    entry: str
    stop: str
    target: str
    expires_ms: int

    def validate(self):
        identity(self.symbol, "ct_validation")
        if self.side not in {"BUY", "SELL"}:
            raise ValueError("side must be BUY or SELL")
        q, e, s, t = map(positive, (self.quantity, self.entry, self.stop, self.target))
        if not (s < e < t if self.side == "BUY" else t < e < s):
            raise ValueError("stop/entry/target ordering is invalid")
        if type(self.expires_ms) is not int:
            raise ValueError("expiry must be integer UTC milliseconds")
        return q, e, s, t


class Controller:
    def __init__(self, client, journal):
        if client.environment != "BINANCE_DEMO" or journal.manifest["account"] != client.account_fingerprint:
            raise ValueError("demo environment/account mismatch")
        self.client, self.journal = client, journal

    def _save(self, state, event):
        self.journal.save(state, event)

    def _halt(self, state, reason):
        state["phase"], state["reason"] = "HALTED", reason
        self._save(state, reason)
        return state

    def _snapshot(self):
        snap = self.client.snapshot()
        if snap["can_trade"] is not True or snap["hedge"] is not False or snap["multi_asset"] is not False:
            raise ValueError("requires trade-enabled one-way single-asset demo account")
        positive(snap["equity"])
        if not math.isfinite(float(snap["available"])) or float(snap["available"]) < 0:
            raise ValueError("invalid available balance")
        if not 0 <= self.client.clock() - snap["observed_ms"] <= 5000:
            raise ValueError("stale account snapshot")
        if not all(isinstance(snap[k], list) for k in ("positions", "orders", "algos")):
            raise ValueError("invalid account response schema")
        for row in snap["positions"]:
            if not math.isfinite(float(row["positionAmt"])):
                raise ValueError("invalid position amount")
        return snap

    @staticmethod
    def _positions(snap):
        return [p for p in snap["positions"] if Decimal(str(p["positionAmt"])) != 0]

    def start(self, plan, *, signal_id=None):
        if not self.client.orders_enabled:
            raise OrdersLocked("testnet orders are locked")
        q, entry, stop, target = plan.validate()
        with self.journal.lock():
            state = self.journal.read()
            if state["phase"] != "EMPTY":
                raise ValueError("journal already has a plan; cannot submit another")
            self._check_stream(state)
            reserved = state.get("signal")
            if reserved and (signal_id != reserved["id"] or asdict(plan) != reserved["plan"]):
                raise ValueError("saved strategy signal cannot be replaced by another plan")
            if signal_id and (not reserved or signal_id != reserved["id"]):
                raise ValueError("strategy signal must be durably reserved first")
            if reserved and self.client.clock() >= reserved["expires_ms"]:
                raise ValueError("strategy signal expired before submission")
            snap = self._snapshot()
            if self._positions(snap) or snap["orders"] or snap["algos"]:
                raise ValueError("account must be empty; manual/foreign state is never adopted")
            if not 0 < plan.expires_ms - self.client.clock() <= 900000:
                raise ValueError("entry expiry must be within the next 15 minutes")
            filters = self.client.filters(plan.symbol)
            # Exact exchange increments: never silently round a submitted plan.
            for value, spec, step, lo, hi in [
                    (plan.quantity, filters["LOT_SIZE"], "stepSize", "minQty", "maxQty"),
                    (plan.quantity, filters["MARKET_LOT_SIZE"], "stepSize", "minQty", "maxQty"),
                    *[(v, filters["PRICE_FILTER"], "tickSize", "minPrice", "maxPrice") for v in (plan.entry, plan.stop, plan.target)]]:
                n, increment = Decimal(str(value)), Decimal(spec[step])
                if increment <= 0 or n % increment or not Decimal(spec[lo]) <= n <= Decimal(spec[hi]):
                    raise ValueError("plan violates exchange increments or limits")
            if q * min(entry, stop) < float(filters["MIN_NOTIONAL"]["notional"]):
                raise ValueError("plan violates minimum notional")
            # Conservative *budget*, not a guarantee of loss during gaps.
            estimated_risk = q * (abs(entry - stop) + .002 * entry)
            if estimated_risk > .005 * float(snap["equity"]):
                raise ValueError("plan exceeds 0.5% estimated stop-loss budget")
            if q * entry > min(.2 * float(snap["equity"]), .8 * float(snap["available"])):
                raise ValueError("plan exceeds notional/available-balance cap")
            mark = positive(self.client.mark(plan.symbol))
            if not (stop < mark < target if plan.side == "BUY" else target < mark < stop):
                raise ValueError("mark already crossed stop or target")
            # Filter/mark requests may have taken time; recheck before the first write.
            snap = self._snapshot()
            if self._positions(snap) or snap["orders"] or snap["algos"]:
                raise ValueError("account changed during preflight")
            if self.client.clock() >= plan.expires_ms:
                raise ValueError("plan expired during preflight")
            self._check_stream(state)
            if estimated_risk > .005 * float(snap["equity"]) or q * entry > min(.2 * float(snap["equity"]), .8 * float(snap["available"])):
                raise ValueError("account budget changed during preflight")
            state.update(plan=asdict(plan), token=uuid.uuid4().hex[:20], phase="ENTERING", initial_equity=snap["equity"])
            self._save(state, "PLAN_ACCEPTED")
            self._order(state, "entry", {"side": plan.side, "positionSide": "BOTH", "type": "LIMIT",
                        "timeInForce": "GTC", "quantity": number(plan.quantity), "price": number(plan.entry)})
            return state

    def _check_stream(self, state):
        stream = state.get("stream", {})
        if stream.get("required") and (not stream.get("ready") or stream.get("needs_reconcile") or
                not 0 <= self.client.clock() - stream.get("heartbeat_ms", 0) <= 15000):
            raise OrdersLocked("user stream must be healthy and REST-reconciled before entry")

    def _id(self, state, role):
        return "ct_" + state["token"] + "_" + role

    def _order(self, state, role, payload, algo=False):
        action = state["actions"].get(role)
        cid = self._id(state, role)
        if action is None:
            action = {"status": "SENDING", "payload": payload, "algo": algo, "id": cid}
            state["actions"][role] = action
            self._save(state, "INTENT_" + role)  # Must commit before network side effect.
            try:
                self.client.create(state["plan"]["symbol"], cid, payload, algo=algo)
            except ExchangeError as exc:
                action["status"] = "UNKNOWN" if exc.unknown else "REJECTED"
                action["code"] = str(exc.code)
                self._save(state, "RESULT_" + role)
                if not exc.unknown:
                    return None
            # ACK is not protection evidence. Query authoritative order details.
        if action["status"] == "REJECTED":
            return None
        try:
            row = self.client.query(state["plan"]["symbol"], cid, algo=algo)
        except ExchangeError:
            row = None
        action["status"] = "OBSERVED" if row else "UNKNOWN"
        if row:
            expected = action["payload"]
            actual_id = row.get("clientAlgoId" if algo else "clientOrderId")
            fields = ("side", "positionSide")
            if actual_id != cid or row.get("symbol") != state["plan"]["symbol"] or any(row.get(f) != expected[f] for f in fields):
                raise ValueError("order identity mismatch")
            if row.get("orderType" if algo else "type") != expected["type"]:
                raise ValueError("order type mismatch")
            for key, actual_key in (("quantity", "origQty"), ("price", "price"), ("triggerPrice", "triggerPrice")):
                if key in expected and Decimal(str(row.get(actual_key))) != Decimal(expected[key]):
                    raise ValueError("order quantity/price mismatch")
            if algo and (row.get("closePosition") not in (True, "true") or row.get("workingType") != "MARK_PRICE"):
                raise ValueError("stop is not verified close-position mark protection")
            if role == "exit" and row.get("reduceOnly") not in (True, "true"):
                raise ValueError("exit is not reduce-only")
            if not algo:
                quantity = Decimal(str(row["executedQty"]))
                prior = Decimal(state.setdefault("cumulative_fills", {}).get(role, "0"))
                if not quantity.is_finite() or not prior <= quantity <= Decimal(expected["quantity"]):
                    raise ValueError("invalid or regressing cumulative fill")
                if quantity > prior:
                    state["cumulative_fills"][role] = number(quantity)
                    state.setdefault("fill_observations", []).append({"role": role, "id": cid,
                        "observed_ms": self.client.clock(), "delta_qty": number(quantity - prior),
                        "cumulative_qty": number(quantity), "source": "REST_CUMULATIVE_OBSERVATION"})
            action["observation"] = row
        self._save(state, "QUERY_" + role)
        return row

    def _cancel(self, state, role, row, algo=False):
        status_key = "algoStatus" if algo else "status"
        terminal = ALGO_TERMINAL if algo else TERMINAL
        if row and row.get(status_key) in terminal:
            return True
        key = "cancel_" + role
        if key not in state["actions"]:
            state["actions"][key] = {"status": "SENDING"}
            self._save(state, "INTENT_" + key)
            try:
                self.client.cancel(state["plan"]["symbol"], self._id(state, role), algo=algo)
            except ExchangeError:
                pass
        try:
            result = self.client.query(state["plan"]["symbol"], self._id(state, role), algo=algo)
        except ExchangeError:
            result = None
        state["actions"][key]["status"] = "CONFIRMED" if result and result.get(status_key) in terminal else "UNKNOWN"
        if result:
            state["actions"][role]["observation"] = result
        self._save(state, "QUERY_" + key)
        return state["actions"][key]["status"] == "CONFIRMED"

    def tick(self):
        with self.journal.lock():
            state = self.journal.read()
            if state["phase"] in {"EMPTY", "DONE"}:
                return state
            try:
                return self._tick(state)
            except (ExchangeError, ValueError, KeyError, TypeError, ArithmeticError) as exc:
                # Persist only a category, never transport text or credentials.
                return self._halt(state, "RECONCILE_ERROR_" + type(exc).__name__)

    def _tick(self, state):
        plan = state["plan"]
        if "entry" not in state["actions"]:
            # A preflight could now be stale. No entry intent means no request
            # was sent, but recovery must not invent a newly authorized entry.
            return self._halt(state, "ENTRY_INTENT_MISSING")
        snap = self._snapshot()
        owned = {a["id"] for a in state["actions"].values() if "id" in a}
        if any(o.get("clientOrderId") not in owned for o in snap["orders"]) or any(o.get("clientAlgoId") not in owned for o in snap["algos"]):
            return self._halt(state, "FOREIGN_ORDERS")
        positions = self._positions(snap)
        if len(positions) > 1 or any(p["symbol"] != plan["symbol"] or p.get("positionSide") != "BOTH" for p in positions):
            return self._halt(state, "FOREIGN_POSITIONS")
        entry = self._order(state, "entry", {"side": plan["side"], "positionSide": "BOTH", "type": "LIMIT",
                            "timeInForce": "GTC", "quantity": number(plan["quantity"]), "price": number(plan["entry"])})
        if entry is None:
            return self._halt(state, "ENTRY_UNRESOLVED")
        filled = Decimal(str(entry["executedQty"]))
        if not filled.is_finite() or not 0 <= filled <= Decimal(str(plan["quantity"])):
            raise ValueError("invalid entry fill quantity")
        amount = Decimal(str(positions[0]["positionAmt"])) if positions else Decimal(0)
        if (amount < 0 and plan["side"] == "BUY") or (amount > 0 and plan["side"] == "SELL") or abs(amount) > filled:
            return self._halt(state, "POSITION_OWNERSHIP_MISMATCH")
        entry_terminal = entry["status"] in TERMINAL
        if filled == 0:
            if not entry_terminal and (self.client.clock() >= plan["expires_ms"] or state["phase"] == "HALTED"):
                entry_terminal = self._cancel(state, "entry", entry)
            if entry_terminal:
                # Cancellation can race a fill: finish only after another snapshot/query.
                latest = state["actions"]["entry"].get("observation", entry)
                if Decimal(str(latest["executedQty"])) != 0:
                    return self._halt(state, "CANCEL_RACED_FILL_RECONCILE_AGAIN")
                state["phase"] = "DONE"
                self._save(state, "NO_FILL_DONE")
            return state
        exit_row = None
        if "exit" in state["actions"]:
            exit_row = self._order(state, "exit", state["actions"]["exit"]["payload"])
            if exit_row is None:
                return self._halt(state, "EXIT_UNRESOLVED")
        if not amount:
            if not entry_terminal and not self._cancel(state, "entry", entry):
                return self._halt(state, "ENTRY_CANCEL_UNRESOLVED")
            # Re-observe flatness after cancelling an entry that could still fill.
            if self._positions(self._snapshot()):
                return self._halt(state, "POSITION_CHANGED_RECONCILE_AGAIN")
            for role in ("stop", "target"):
                if role in state["actions"] and state["actions"][role]["status"] != "REJECTED":
                    protection = self._order(state, role, state["actions"][role]["payload"], True)
                    if not protection or not self._cancel(state, role, protection, True):
                        return self._halt(state, role.upper() + "_CLEANUP_UNRESOLVED")
            if exit_row and exit_row["status"] not in TERMINAL:
                return self._halt(state, "EXIT_STILL_OPEN")
            final = self._snapshot()
            if self._positions(final) or final["orders"] or final["algos"]:
                return self._halt(state, "ACCOUNT_NOT_FLAT")
            state["phase"] = "DONE"
            self._save(state, "FLAT_CONFIRMED")
            return state
        exited = Decimal(str(exit_row["executedQty"])) if exit_row else Decimal(0)
        if abs(amount) != filled - exited:
            return self._halt(state, "POSITION_CHANGED_OR_STOP_EXECUTING")
        close_side = "SELL" if plan["side"] == "BUY" else "BUY"
        stop = self._order(state, "stop", {"algoType": "CONDITIONAL", "side": close_side, "positionSide": "BOTH",
                    "type": "STOP_MARKET", "triggerPrice": number(plan["stop"]), "workingType": "MARK_PRICE",
                    "closePosition": "true", "priceProtect": "false"}, True)
        protected = stop is not None and stop.get("algoStatus") == "NEW"
        # Freeze entry quantity after first observed fill; closePosition covers a cancel/fill race.
        if not entry_terminal and not self._cancel(state, "entry", entry):
            return self._halt(state, "ENTRY_CANCEL_UNRESOLVED")
        mark = positive(self.client.mark(plan["symbol"]))
        target_hit = mark >= float(plan["target"]) if plan["side"] == "BUY" else mark <= float(plan["target"])
        stop_hit = mark <= float(plan["stop"]) if plan["side"] == "BUY" else mark >= float(plan["stop"])
        target_ready = False
        if protected and not target_hit and not stop_hit and state["phase"] != "HALTED" and "exit" not in state["actions"]:
            target = self._order(state, "target", {"algoType": "CONDITIONAL", "side": close_side, "positionSide": "BOTH",
                        "type": "TAKE_PROFIT_MARKET", "triggerPrice": number(plan["target"]), "workingType": "MARK_PRICE",
                        "closePosition": "true", "priceProtect": "false"}, True)
            target_ready = target is not None and target.get("algoStatus") == "NEW"
        must_exit = not protected or not target_ready or target_hit or stop_hit or state["phase"] == "HALTED" or "exit" in state["actions"]
        if must_exit:
            state["phase"] = "HALTED"  # Sticky; never add new exposure after an exit decision.
            state["reason"] = "EXIT_REQUIRED"
            self._save(state, "EXIT_REQUIRED")
            # Quantity must come from the post-cancel account observation.
            fresh = self._snapshot()
            rows = self._positions(fresh)
            latest_entry = self.client.query(plan["symbol"], self._id(state, "entry"))
            if not latest_entry or latest_entry["status"] not in TERMINAL:
                return self._halt(state, "ENTRY_NOT_TERMINAL")
            if not rows:
                return state  # Next tick cleans up protection and confirms flat.
            if len(rows) != 1 or rows[0]["symbol"] != plan["symbol"] or rows[0].get("positionSide") != "BOTH":
                return self._halt(state, "FOREIGN_POSITIONS")
            qty = Decimal(str(rows[0]["positionAmt"]))
            if qty * amount <= 0 or abs(qty) != Decimal(str(latest_entry["executedQty"])) - exited:
                return self._halt(state, "POSITION_CHANGED_BEFORE_EXIT")
            self._order(state, "exit", {"side": close_side, "positionSide": "BOTH", "type": "MARKET",
                        "quantity": number(abs(qty)), "reduceOnly": "true"})
            return state
        state["phase"] = "PROTECTED"
        self._save(state, "PROTECTION_VERIFIED")
        return state
