#!/usr/bin/env python3
"""Strategy 2 BTC/ETH temporal frozen validation v1.

Research only. No order placement. No parameter tuning after results.

Correct intended domain
-----------------------
Strategy 2 is specifically a BTC/ETH key-structure strategy:
- completed-daily HTF support/resistance
- nearby 1h liquidity pool
- liquidity sweep + reclaim
- Fibonacci 0.50-0.786 confluence
- causal BOS confirmation
- original midpoint LIMIT entry
- 8h pending-order TTL with stale fills forbidden
- structural stop around the sweep extreme
- fixed 2R target

The previous 20-altcoin symbol-disjoint test is therefore off-domain and is not used
as the Strategy-2 verdict.

Validation design
-----------------
Two variants are pre-registered before this run:
1) CORE_FIB: all 2C_SR_LIQ_FIB signals.
2) FIB_NEAR_0618: the already-defined 0.618-near refinement from v2.2.

LONG and SHORT are reported separately; neither direction may be deleted after seeing
results. The primary evidence is the temporally earlier 2020-01-01..2021-12-31 window,
which predates the 2022+ Strategy-2 research window. 2022-01-01..2026-09-01 is reported
only as REUSED_CONTEXT and is not treated as untouched validation.

Because BTC/ETH-only samples can be sparse, each sleeve returns PASS / FAIL /
INSUFFICIENT under a pre-written rule instead of forcing a conclusion from tiny N.
"""
from __future__ import annotations

import json
import statistics
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List

import scripts.research_strategy2_htf_fib_v1 as base
import scripts.research_strategy2_liq_fib_sr_v2 as s2
import scripts.research_strategy2_setup_quality_v22 as q22

OUTDIR = Path("backtest_results/strategy2_btceth_temporal_frozen_v1")
SYMBOLS = ("BTCUSDT", "ETHUSDT")
SIDES = ("LONG", "SHORT")
VARIANTS = ("CORE_FIB", "FIB_NEAR_0618")
SETUP = "2C_SR_LIQ_FIB"
TTL_H = 8
RR = 2.0

# Warm-up/data-load start precedes the actual untouched evaluation start.
LOAD_START = datetime(2019, 9, 1, tzinfo=timezone.utc)
UNTOUCHED_START = datetime(2020, 1, 1, tzinfo=timezone.utc)
UNTOUCHED_END = datetime(2022, 1, 1, tzinfo=timezone.utc)
REUSED_START = datetime(2022, 1, 1, tzinfo=timezone.utc)
REUSED_END = datetime(2026, 9, 1, tzinfo=timezone.utc)
LOAD_END = REUSED_END


def ms(dt: datetime) -> int:
    return int(dt.timestamp() * 1000)


def in_window(t: int, start: datetime, end: datetime) -> bool:
    return ms(start) <= t < ms(end)


def passes_variant(name: str, sig, bars, atrh, btc_close_by_t: Dict[int, float]) -> bool:
    if name == "CORE_FIB":
        return True
    if name == "FIB_NEAR_0618":
        f = q22.feature_row(sig, bars, atrh, btc_close_by_t)
        return q22.passes("FIB_NEAR_0618", f)
    raise KeyError(name)


def metrics(rows: List[dict]) -> dict:
    signals = len(rows)
    filled_rows = [r for r in rows if r["filled"]]
    vals = [float(r["net_r"]) for r in filled_rows]
    gp = sum(x for x in vals if x > 0)
    gl = -sum(x for x in vals if x < 0)
    eq = peak = dd = 0.0
    streak = best_streak = 0
    for r in sorted(filled_rows, key=lambda x: x["signal_t"]):
        x = float(r["net_r"])
        eq += x
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
        if x <= 0:
            streak += 1
            best_streak = max(best_streak, streak)
        else:
            streak = 0
    return {
        "signals": signals,
        "filled": len(filled_rows),
        "fill_rate": (len(filled_rows) / signals) if signals else None,
        "win_rate_filled": (sum(x > 0 for x in vals) / len(vals)) if vals else None,
        "avg_r_filled": statistics.mean(vals) if vals else None,
        "median_r_filled": statistics.median(vals) if vals else None,
        "avg_r_per_signal": (sum(vals) / signals) if signals else None,
        "pf": (gp / gl) if gl > 0 else None,
        "sum_r": sum(vals),
        "max_dd_r": dd,
        "max_losing_streak": best_streak,
        "stale_touch_rate": (sum(bool(r.get("stale_touch_next24h")) for r in rows) / signals) if signals else None,
        "moved_without_fill_rate": (sum(r.get("status") == "MOVED_WITHOUT_FILL" for r in rows) / signals) if signals else None,
    }


def sleeve_status(full: dict, by_symbol: Dict[str, dict], by_year: Dict[str, dict]) -> dict:
    # Pre-written gate. Sparse evidence is INSUFFICIENT rather than an artificial FAIL.
    enough = (
        full["signals"] >= 20
        and full["filled"] >= 8
        and all(by_symbol[s]["signals"] >= 5 for s in SYMBOLS)
        and all(by_symbol[s]["filled"] >= 2 for s in SYMBOLS)
    )
    if not enough:
        return {
            "status": "INSUFFICIENT",
            "reason": "requires >=20 signals, >=8 fills pooled, and each of BTC/ETH >=5 signals and >=2 fills",
        }
    sampled_years = [v for v in by_year.values() if v["filled"] >= 3]
    passed = (
        (full.get("avg_r_per_signal") or -999) > 0
        and (full.get("pf") or 0) > 1.10
        and all((by_symbol[s].get("avg_r_per_signal") or -999) >= 0 for s in SYMBOLS)
        and all((y.get("avg_r_per_signal") or -999) >= 0 for y in sampled_years)
    )
    return {
        "status": "PASS" if passed else "FAIL",
        "sampled_years_with_3plus_fills": len(sampled_years),
        "rule": "pooled AvgR/signal >0, pooled PF >1.10, BTC and ETH each non-negative AvgR/signal, and every year with >=3 fills non-negative AvgR/signal",
    }


def summarize(rows: List[dict], start: datetime, end: datetime) -> dict:
    xs = [r for r in rows if in_window(r["signal_t"], start, end)]
    by_symbol = {s: metrics([r for r in xs if r["symbol"] == s]) for s in SYMBOLS}
    years = range(start.year, end.year + 1)
    by_year = {}
    for y in years:
        ys = datetime(y, 1, 1, tzinfo=timezone.utc)
        ye = datetime(y + 1, 1, 1, tzinfo=timezone.utc)
        left = max(start, ys)
        right = min(end, ye)
        if left < right:
            by_year[str(y)] = metrics([r for r in xs if in_window(r["signal_t"], left, right)])
    full = metrics(xs)
    return {"full": full, "by_symbol": by_symbol, "by_year": by_year}


def main() -> int:
    OUTDIR.mkdir(parents=True, exist_ok=True)

    # Repoint the inherited Binance-Vision loader to the full BTC/ETH history needed here.
    base.START = LOAD_START
    base.END = LOAD_END
    base.CACHE = Path(".research_cache/strategy2_btceth_temporal_frozen_v1")

    bars_by_symbol = {}
    coverage = {}
    errors = []
    for n, sym in enumerate(SYMBOLS, 1):
        try:
            bars = base.load_1h(sym)
            bars_by_symbol[sym] = bars
            coverage[sym] = {
                "bars": len(bars),
                "first_t": bars[0].t if bars else None,
                "last_t": bars[-1].t if bars else None,
            }
            print(f"[{n}/{len(SYMBOLS)}] {sym}: bars={len(bars)}", flush=True)
        except Exception as exc:
            errors.append({"symbol": sym, "stage": "load", "error": repr(exc)})
            print(f"ERROR load {sym}: {exc!r}", flush=True)

    if "BTCUSDT" not in bars_by_symbol:
        errors.append({"symbol": "BTCUSDT", "stage": "dependency", "error": "BTC bars unavailable"})

    btc_close_by_t = {b.t: b.c for b in bars_by_symbol.get("BTCUSDT", [])}
    all_rows = []
    signal_counts = {}

    for sym in SYMBOLS:
        bars = bars_by_symbol.get(sym)
        if not bars:
            continue
        try:
            atrh = base.atr_hours(bars)
            sigs = [x for x in s2.detect_signals(sym, bars) if x.setup == SETUP]
            signal_counts[sym] = {
                side: sum(x.side == side for x in sigs) for side in SIDES
            }
            print(f"{sym}: raw Fib signals={len(sigs)}", flush=True)
            for sig in sigs:
                # Only actual evaluation/context windows; warm-up-only signals are discarded.
                if not in_window(sig.signal_t, UNTOUCHED_START, REUSED_END):
                    continue
                fs = s2.fill_status(sig, bars, TTL_H)
                for variant in VARIANTS:
                    if not passes_variant(variant, sig, bars, atrh, btc_close_by_t):
                        continue
                    row = {
                        "symbol": sym,
                        "side": sig.side,
                        "variant": variant,
                        "signal_t": sig.signal_t,
                        "entry": sig.entry,
                        "stop": sig.stop,
                        "status": fs["status"],
                        "filled": fs["status"] == "FILLED",
                        "fill_delay_h": fs.get("fill_delay_h"),
                        "stale_touch_next24h": fs.get("stale_touch_next24h", False),
                    }
                    if row["filled"]:
                        sim = s2.simulate_filled(sig, bars, int(fs["fill_i"]), RR)
                        row.update(sim)
                    else:
                        row.update({"gross_r": 0.0, "net_r": 0.0, "outcome": "NO_FILL", "target": None})
                    all_rows.append(row)
        except Exception as exc:
            errors.append({"symbol": sym, "stage": "signals", "error": repr(exc)})
            print(f"ERROR signals {sym}: {exc!r}", flush=True)

    results = {}
    for variant in VARIANTS:
        results[variant] = {}
        for side in SIDES:
            sleeve = [r for r in all_rows if r["variant"] == variant and r["side"] == side]
            untouched = summarize(sleeve, UNTOUCHED_START, UNTOUCHED_END)
            reused = summarize(sleeve, REUSED_START, REUSED_END)
            status = sleeve_status(untouched["full"], untouched["by_symbol"], untouched["by_year"])
            results[variant][side] = {
                "untouched_pre2022": untouched,
                "reused_2022plus_context": reused,
                "untouched_status": status,
            }

    report = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "strategy": "Strategy 2 BTC/ETH HTF S/R + Liquidity + Fibonacci",
        "research_only": True,
        "order_placement": False,
        "frozen": True,
        "domain": ["BTCUSDT", "ETHUSDT"],
        "setup": SETUP,
        "execution": {
            "entry": "original overlap midpoint LIMIT after causal BOS confirmation",
            "ttl_h": TTL_H,
            "stale_fills_forbidden": True,
            "rr": RR,
            "max_hold_after_fill_h": 72,
            "cost_rate": base.COST_RATE,
        },
        "variants": {
            "CORE_FIB": "S/R + liquidity + Fib 0.50-0.786 overlap",
            "FIB_NEAR_0618": "same core plus pre-existing near-0.618 location filter",
        },
        "windows": {
            "load_start": LOAD_START.isoformat(),
            "untouched_pre2022": [UNTOUCHED_START.isoformat(), UNTOUCHED_END.isoformat()],
            "reused_context": [REUSED_START.isoformat(), REUSED_END.isoformat()],
        },
        "coverage": coverage,
        "raw_signal_counts": signal_counts,
        "errors": errors,
        "results": results,
        "notes": [
            "The prior 20-altcoin symbol-disjoint failure is off-domain and is not the Strategy-2 verdict.",
            "2020-2021 predates the 2022+ Strategy-2 research window and is the primary temporal replication evidence.",
            "2022+ metrics reuse previously inspected dates and are context only, not untouched validation.",
            "LONG and SHORT are both reported and neither may be deleted after results.",
            "FIB_NEAR_0618 is pre-registered here; it is not allowed to rescue CORE_FIB retrospectively.",
            "Even a PASS still requires genuinely new post-2026-09-12 forward paper evidence before exchange execution.",
        ],
    }
    (OUTDIR / "summary.json").write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    print(json.dumps({"errors": errors, "results": {v: {s: results[v][s]["untouched_status"] for s in SIDES} for v in VARIANTS}}, indent=2), flush=True)
    return 0 if not errors else 2


if __name__ == "__main__":
    raise SystemExit(main())
