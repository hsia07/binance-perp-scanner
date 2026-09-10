"""Paper execution only. Atomic market-step processing and persistent risk.

Fills are top-of-book participation estimates, never claimed as real fills.
Stops are market-like simulated exits; stale/gapped feeds invalidate results.
"""
from decimal import Decimal, ROUND_FLOOR, ROUND_CEILING
from . import strategy
from .models import Config, Market, digest
from .store import Store


def quantize(value, step, up=False):
    return float((Decimal(str(value)) / Decimal(str(step))).to_integral_value(
        rounding=ROUND_CEILING if up else ROUND_FLOOR) * Decimal(str(step)))


def sign(side):
    return 1 if side == "LONG" else -1


def equity(state):
    return state["balance"] + sum(
        sign(p["side"]) * (state["markets"][sym]["mark"] - p["entry"]) * p["qty"]
        for sym, p in state["positions"].items())


class Engine:
    def __init__(self, path, cfg=None):
        self.cfg = cfg or Config()
        self.store = Store(path, self.cfg)
        self.store.verify()

    def _emit(self, state, kind, payload):
        self.store.event(state["last_ms"], kind, payload)

    def _halt(self, state, reason):
        if not state["halted"]:
            state.update(halted=True, halt_reason=reason)
            self._emit(state, "HALTED", {"reason": reason})
        for order in state["orders"].values():
            if order["status"] == "OPEN":
                order["status"] = "CANCELLED"
                self._emit(state, "ORDER_CANCELLED", {"setup_id": order["setup_id"], "reason": reason})

    def _risk_checks(self, state):
        value = equity(state)
        day = state["last_ms"] // 86_400_000
        if state["day"] != day:
            state.update(day=day, day_equity=value)
        state["peak"] = max(state["peak"], value)
        if value <= 0:
            self._halt(state, "INSOLVENT_PAPER_ACCOUNT")
        elif value <= state["peak"] * (1 - self.cfg.drawdown_fraction):
            self._halt(state, "DRAWDOWN_LIMIT")
        elif value <= state["day_equity"] * (1 - self.cfg.daily_loss_fraction):
            self._halt(state, "DAILY_LOSS_LIMIT")

    def _clock(self, state, timestamp_ms):
        # UTC day baseline is last known equity BEFORE this observation/cost.
        day = timestamp_ms // 86_400_000
        if state["day"] != day:
            state.update(day=day, day_equity=equity(state))
        state["last_ms"] = timestamp_ms

    def _risk_unit(self, entry, stop):
        # Budget includes both fees plus adverse stop slippage, not just price distance.
        return abs(entry - stop) + (entry + stop) * self.cfg.fee_rate + stop * self.cfg.slippage_bps / 10000

    def _occupied(self, state):
        return set(state["positions"]) | {o["symbol"] for o in state["orders"].values() if o["status"] == "OPEN"}

    def _exposure(self, state):
        risk = margin = 0.0
        for p in state["positions"].values():
            risk += p["qty"] * self._risk_unit(p["entry"], p["stop"])
            margin += p["qty"] * p["entry"] / self.cfg.leverage
        for o in state["orders"].values():
            if o["status"] == "OPEN":
                risk += o["remaining"] * self._risk_unit(o["entry"], o["stop"])
                margin += o["remaining"] * o["entry"] / self.cfg.leverage
        return risk, margin

    def _submit(self, state, market, plan):
        reasons = []
        if plan["setup_id"] in state["orders"]:
            return "DUPLICATE_SETUP"
        if state["halted"] or state["paused"]:
            reasons.append("ACCOUNT_BLOCKED")
        if market.symbol in self._occupied(state):
            reasons.append("SYMBOL_ALREADY_OWNED")
        if len(self._occupied(state)) >= self.cfg.max_positions:
            reasons.append("POSITION_LIMIT")
        if any(market.asof_ms - state["markets"][s]["quote_ms"] > self.cfg.max_gap_ms
               for s in state["positions"]):
            reasons.append("STALE_PORTFOLIO_VALUATION")
        spread = (market.ask - market.bid) / market.mark * 10000
        if spread > self.cfg.max_spread_bps:
            reasons.append("SPREAD_LIMIT")
        plan = dict(plan)
        long = plan["side"] == "LONG"
        plan["entry"] = quantize(plan["entry"], market.tick_size, up=not long)
        plan["stop"] = quantize(plan["stop"], market.tick_size, up=not long)
        plan["target"] = quantize(plan["target"], market.tick_size, up=long)
        e, stop, target = plan["entry"], plan["stop"], plan["target"]
        valid = 0 < stop < e < target if long else 0 < target < e < stop
        if not valid:
            reasons.append("INVALID_GEOMETRY")
        risk_unit = self._risk_unit(e, stop)
        net_reward = abs(target - e) - (e + target) * self.cfg.fee_rate
        if risk_unit <= 0 or net_reward <= risk_unit:
            reasons.append("NET_REWARD_INSUFFICIENT")
        value = max(0.0, equity(state))
        used_risk, used_margin = self._exposure(state)
        budget = min(value * self.cfg.risk_fraction, max(0.0, value * self.cfg.portfolio_risk_fraction - used_risk))
        capacity = max(0.0, value * self.cfg.max_margin_fraction - used_margin)
        qty = quantize(min(budget / risk_unit if risk_unit else 0, capacity / (e / self.cfg.leverage + e * self.cfg.fee_rate)), market.step_size)
        if qty < market.min_qty or qty * e < market.min_notional:
            reasons.append("SIZE_BELOW_EXCHANGE_MINIMUM")
        if reasons:
            self._emit(state, "RISK_REJECT", {"plan": plan, "reasons": reasons, "equity": value})
            return reasons[0]
        plan.update(qty=qty, remaining=qty, status="OPEN", config_hash=state["config_hash"],
                    risk_budget=qty * risk_unit, input_hash=digest(market.to_dict()))
        state["orders"][plan["setup_id"]] = plan
        self._emit(state, "ORDER_ACCEPTED_PAPER", plan)
        return "ORDER_ACCEPTED_PAPER"

    def _entry_fill(self, state, market):
        for o in state["orders"].values():
            if o["symbol"] != market.symbol or o["status"] != "OPEN":
                continue
            long = o["side"] == "LONG"
            invalid = market.mark <= o["stop"] if long else market.mark >= o["stop"]
            if market.asof_ms >= o["expires_ms"] or invalid or state["halted"] or state["paused"]:
                o["status"] = "CANCELLED"
                self._emit(state, "ORDER_CANCELLED", {"setup_id": o["setup_id"], "reason": "EXPIRED_OR_INVALIDATED"})
                continue
            if market.quote_ms <= o["created_ms"]:
                continue  # no fill on the quote used to generate the signal
            slip = self.cfg.slippage_bps / 10000
            price = market.ask * (1 + slip) if long else market.bid * (1 - slip)
            if (long and price > o["entry"]) or (not long and price < o["entry"]):
                continue
            qty = quantize(min(o["remaining"], (market.ask_qty if long else market.bid_qty) * self.cfg.participation), market.step_size)
            if qty <= 0:
                continue
            fee = qty * price * self.cfg.fee_rate
            state["balance"] -= fee
            state["fees"] += fee
            p = state["positions"].get(market.symbol)
            if p:
                p["entry"] = (p["entry"] * p["qty"] + price * qty) / (p["qty"] + qty)
                p["qty"] += qty
            else:
                p = {"symbol": market.symbol, "side": o["side"], "qty": qty, "entry": price,
                     "stop": o["stop"], "target": o["target"], "opened_ms": market.asof_ms,
                     "setup_id": o["setup_id"], "exit_reason": None}
                state["positions"][market.symbol] = p
            o["remaining"] = max(0.0, round(o["remaining"] - qty, 12))
            if o["remaining"] < market.step_size / 2:
                o["status"] = "FILLED"
            self._emit(state, "ENTRY_FILL_PAPER", {"symbol": market.symbol, "setup_id": o["setup_id"],
                       "side": o["side"], "qty": qty, "price": price, "fee": fee, "remaining": o["remaining"]})

    def _exit_fill(self, state, market):
        p = state["positions"].get(market.symbol)
        if not p:
            return False
        long = p["side"] == "LONG"
        stop = market.mark <= p["stop"] if long else market.mark >= p["stop"]
        executable = market.bid if long else market.ask
        target = executable >= p["target"] if long else executable <= p["target"]
        timed = market.asof_ms - p["opened_ms"] >= self.cfg.holding_limit_ms
        reason = p["exit_reason"] or ("STOP" if stop else "TARGET" if target else "TIME_EXIT" if timed else None)
        if not reason:
            return False
        if reason != "TARGET":
            p["exit_reason"] = reason  # once stopped, remain in exit mode until filled
        o = state["orders"][p["setup_id"]]
        if o["status"] == "OPEN":
            o["status"] = "CANCELLED"
            self._emit(state, "ORDER_CANCELLED", {"setup_id": o["setup_id"], "reason": "EXIT_STARTED"})
        price = executable * (1 - self.cfg.slippage_bps / 10000 * sign(p["side"]))
        if reason == "TARGET" and ((long and price < p["target"]) or (not long and price > p["target"])):
            return True
        available = (market.bid_qty if long else market.ask_qty) * self.cfg.participation
        qty = min(p["qty"], quantize(available, market.step_size))
        if qty <= 0:
            self._emit(state, "EXIT_WAIT_DEPTH", {"symbol": market.symbol, "reason": reason})
            return True
        gross = sign(p["side"]) * (price - p["entry"]) * qty
        fee = qty * price * self.cfg.fee_rate
        state["balance"] += gross - fee
        state["fees"] += fee
        p["qty"] = max(0.0, round(p["qty"] - qty, 12))
        self._emit(state, "EXIT_FILL_PAPER", {"symbol": market.symbol, "setup_id": p["setup_id"],
                   "qty": qty, "price": price, "gross_pnl": gross, "fee": fee,
                   "reason": reason, "remaining": p["qty"]})
        if p["qty"] < market.step_size / 2:
            del state["positions"][market.symbol]
            state["closed_trades"] += 1
        return True

    def step(self, market):
        market.validate()
        with self.store.transaction() as state:
            old = state["markets"].get(market.symbol)
            if old and market.quote_ms <= old["quote_ms"]:
                return "DUPLICATE_OR_OLD_QUOTE"
            if market.asof_ms < state["last_ms"]:
                raise ValueError("out-of-order market clock")
            self._clock(state, market.asof_ms)
            if market.asof_ms - market.quote_ms > self.cfg.max_quote_age_ms:
                self._emit(state, "DATA_REJECT", {"reason": "STALE_QUOTE", "input": market.to_dict()})
                return "STALE_QUOTE"
            self._emit(state, "MARKET_INPUT", market.to_dict())
            state["markets"][market.symbol] = {"mark": market.mark, "quote_ms": market.quote_ms}
            if old and market.quote_ms - old["quote_ms"] > self.cfg.max_gap_ms and market.symbol in self._occupied(state):
                self._halt(state, "DATA_GAP_WITH_EXPOSURE")
                self._emit(state, "SIMULATION_GAP", {"symbol": market.symbol, "from_ms": old["quote_ms"], "to_ms": market.quote_ms})
            self._risk_checks(state)
            exiting = self._exit_fill(state, market)
            if not exiting:
                self._entry_fill(state, market)
            self._risk_checks(state)
            setup, plan, reason = strategy.evaluate(market, state["setups"].get(market.symbol), self.cfg)
            if setup:
                state["setups"][market.symbol] = setup
            self._emit(state, "STRATEGY_DECISION", {"symbol": market.symbol, "reason": reason,
                       "state": setup, "plan": plan, "config_hash": state["config_hash"]})
            if plan:
                reason = self._submit(state, market, plan)
            return reason

    def settle_funding(self, symbol, timestamp_ms, rate, mark):
        import math
        if not math.isfinite(rate) or not math.isfinite(mark) or mark <= 0:
            raise ValueError("invalid funding observation")
        key = digest([symbol, timestamp_ms])
        with self.store.transaction() as state:
            if key in state["funding_ids"]:
                return "DUPLICATE_FUNDING"
            if timestamp_ms < state["last_ms"]:
                raise ValueError("late funding: chronological replay required, never charge current holder retroactively")
            self._clock(state, timestamp_ms)
            p = state["positions"].get(symbol)
            cost = sign(p["side"]) * p["qty"] * mark * rate if p and p["opened_ms"] < timestamp_ms else 0.0
            state["balance"] -= cost
            state["funding"] += cost
            state["funding_ids"].append(key)
            state["funding_coverage"][symbol] = timestamp_ms
            self._emit(state, "FUNDING_SETTLED", {"symbol": symbol, "timestamp_ms": timestamp_ms,
                       "rate": rate, "mark": mark, "cost": cost, "id": key})
            self._risk_checks(state)
            return cost

    def control(self, action):
        with self.store.transaction() as state:
            if action == "pause":
                state["paused"] = True
                for o in state["orders"].values():
                    if o["status"] == "OPEN":
                        o["status"] = "CANCELLED"
            elif action == "resume":
                if state["halted"]:
                    raise ValueError("risk halt cannot be cleared by resume; inspect ledger and use new experiment")
                state["paused"] = False
            elif action == "flatten":
                state["paused"] = True
                for o in state["orders"].values():
                    if o["status"] == "OPEN":
                        o["status"] = "CANCELLED"
                for p in state["positions"].values():
                    p["exit_reason"] = "MANUAL_FLATTEN"
            else:
                raise ValueError("unknown control")
            self._emit(state, "CONTROL", {"action": action})

    def reconcile_funding(self, symbol, timestamp_ms, rate, mark, received_ms):
        """Actual published settlement, charged to paper inventory AT settlement.

        Publication may arrive after a position closes; never charge today's
        position for an older one. Receipt time is the ledger accounting time.
        """
        import math
        if not all(math.isfinite(x) for x in (rate, mark)) or mark <= 0 or timestamp_ms > received_ms:
            raise ValueError("invalid published settlement")
        key = digest([symbol, timestamp_ms])
        with self.store.transaction() as state:
            if key in state["funding_ids"]:
                return "DUPLICATE_FUNDING"
            if received_ms < state["last_ms"]:
                raise ValueError("out-of-order funding receipt")
            # Replay fills strictly before settlement; at identical millisecond
            # ordering is unknowable, so reject instead of inventing inventory.
            held = {}
            for event in self.store.events():
                if event["kind"] not in ("ENTRY_FILL_PAPER", "EXIT_FILL_PAPER"):
                    continue
                data = event["payload"]
                if data["symbol"] != symbol or event["timestamp_ms"] > timestamp_ms:
                    continue
                if event["timestamp_ms"] == timestamp_ms:
                    raise ValueError("ambiguous fill/settlement ordering")
                ident = data["setup_id"]
                if event["kind"] == "ENTRY_FILL_PAPER":
                    p = held.setdefault(ident, {"qty": 0, "side": data["side"]})
                    p["qty"] += data["qty"]
                else:
                    held[ident]["qty"] -= data["qty"]
            cost = sum(sign(p["side"]) * max(0, p["qty"]) * mark * rate for p in held.values())
            self._clock(state, received_ms)
            state["balance"] -= cost
            state["funding"] += cost
            state["funding_ids"].append(key)
            state["funding_coverage"][symbol] = max(timestamp_ms, state["funding_coverage"].get(symbol, 0))
            self._emit(state, "FUNDING_SETTLED", {"symbol": symbol, "timestamp_ms": timestamp_ms,
                       "received_ms": received_ms, "rate": rate, "mark": mark, "cost": cost, "id": key})
            self._risk_checks(state)
            return cost

    def status(self):
        s = self.store.read()
        return {"mode": "PAPER_ONLY", "live_locked": True, "equity": equity(s), "balance": s["balance"],
                "fees": s["fees"], "funding": s["funding"], "halted": s["halted"], "halt_reason": s["halt_reason"],
                "paused": s["paused"], "positions": s["positions"],
                "open_orders": [o for o in s["orders"].values() if o["status"] == "OPEN"],
                "closed_trades": s["closed_trades"], "config_hash": s["config_hash"], "runtime_hash": s["runtime_hash"],
                "last_market_ms": s["last_ms"], "funding_coverage": s["funding_coverage"],
                "limitations": ["paper top-of-book fill model; not exchange fills; intrapoll price path unknown",
                                "missing funding events are not zero funding",
                                "no liquidation model; not leveraged-account readiness evidence"]}
