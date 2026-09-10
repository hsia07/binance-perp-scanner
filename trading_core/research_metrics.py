"""Versioned metrics, intentionally NOT rewriting legacy forward outcomes."""
import math

METRIC_VERSION = "linear-fixed-quantity-v2"


def trade_metrics(side, entry, exit, quantity, stop_at_entry, entry_fee, exit_fee, funding_cost):
    values = (entry, exit, quantity, stop_at_entry, entry_fee, exit_fee, funding_cost)
    if any(not math.isfinite(x) for x in values) or min(entry, exit, quantity, stop_at_entry) <= 0:
        raise ValueError("invalid trade data")
    if side not in ("LONG", "SHORT") or min(entry_fee, exit_fee) < 0:
        raise ValueError("invalid side/fees")
    s = 1 if side == "LONG" else -1
    if s * (entry - stop_at_entry) <= 0:
        raise ValueError("stop must define adverse entry risk")
    gross = s * (exit - entry) * quantity
    net = gross - entry_fee - exit_fee - funding_cost
    risk = abs(entry - stop_at_entry) * quantity
    return {"metric_version": METRIC_VERSION, "gross_pnl": gross, "net_pnl": net,
            "gross_return": gross / (entry * quantity), "net_return": net / (entry * quantity),
            "initial_price_risk": risk, "net_r_multiple": net / risk}
