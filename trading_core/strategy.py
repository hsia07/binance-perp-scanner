"""Causal setup state machine. Parameters are hypotheses, not proven edge."""
from dataclasses import asdict
from .models import digest


def atr(candles, period):
    if len(candles) < period + 1:
        return None
    ranges = [max(c.high - c.low, abs(c.high - p.close), abs(c.low - p.close))
              for p, c in zip(candles[:-1], candles[1:])]
    return sum(ranges[-period:]) / period


def evaluate(market, state, cfg):
    """At most one transition per newly closed bar; thresholds frozen at breakout."""
    closed = market.closed()
    if len(closed) < max(cfg.lookback + 1, cfg.atr_period + 2):
        return state, None, "INSUFFICIENT_CLOSED_BARS"
    last = closed[-1]
    if market.asof_ms - last.close_ms > market.interval_ms:
        return state, None, "STALE_CANDLES"
    if state and last.close_ms <= state["bar_ms"]:
        return state, None, "WAIT_NEW_BAR"
    prior = closed[-cfg.lookback - 1:-1]
    volatility = atr(closed[:-1], cfg.atr_period)
    if not volatility or volatility <= 0:
        return state, None, "INVALID_ATR"
    if state and state.get("phase") == "WAIT_RETEST":
        out = dict(state, bar_ms=last.close_ms, waited=state["waited"] + 1)
        side, level, a = state["side"], state["level"], state["atr"]
        invalid = last.close < level - a if side == "LONG" else last.close > level + a
        expired = last.close_ms > state["expires_bar_ms"]
        if invalid or expired:
            out["phase"] = "INVALIDATED"
            return out, None, "SETUP_INVALIDATED" if invalid else "SETUP_EXPIRED"
        retest = (last.low <= level + cfg.retest_tolerance_atr * a and last.close > level
                  and last.close > last.open) if side == "LONG" else (
                  last.high >= level - cfg.retest_tolerance_atr * a and last.close < level
                  and last.close < last.open)
        if not retest:
            return out, None, "WAIT_RETEST"
        sign = 1 if side == "LONG" else -1
        entry = last.close
        stop = (min(last.low, level) - cfg.stop_buffer_atr * a) if sign == 1 else (
                max(last.high, level) + cfg.stop_buffer_atr * a)
        risk = abs(entry - stop)
        target = entry + sign * risk * cfg.target_r
        out["phase"] = "TRIGGERED"
        plan = {"setup_id": state["setup_id"], "symbol": market.symbol, "side": side,
                "entry": entry, "stop": stop, "target": target,
                "created_ms": market.asof_ms, "signal_bar_ms": last.close_ms,
                "expires_ms": market.asof_ms + cfg.order_ttl_ms,
                "strategy_version": cfg.strategy_version, "atr": a,
                "reason": "BREAKOUT_RETEST_CONFIRMED"}
        if min(entry, stop, target) <= 0:
            return out, None, "INVALID_GEOMETRY"
        return out, plan, "SIGNAL"
    upper, lower = max(c.high for c in prior), min(c.low for c in prior)
    side = "LONG" if last.close > upper + cfg.breakout_buffer_atr * volatility else (
        "SHORT" if last.close < lower - cfg.breakout_buffer_atr * volatility else None)
    out = {"phase": "OBSERVING", "bar_ms": last.close_ms}
    if side:
        out.update(phase="WAIT_RETEST", side=side, level=upper if side == "LONG" else lower,
                   atr=volatility, waited=0, expires_bar_ms=last.close_ms + cfg.setup_ttl_bars * market.interval_ms,
                   setup_id=digest([cfg.strategy_version, market.symbol, side, last.close_ms]))
        return out, None, "BREAKOUT_CONFIRMED"
    return out, None, "NO_BREAKOUT"
