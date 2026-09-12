#!/usr/bin/env python3
"""Audit whether frozen Candidate A entries knew their 1h confirmation at entry.

Research/audit only; no rule tuning and no order placement. Rebuilds the exact
v3.2 frozen Candidate A universe and classifies each historical setup by whether a
completed 1h close below the neckline existed no later than its retest candle.
"""
from __future__ import annotations

import json
import statistics
import time
from dataclasses import asdict
from pathlib import Path

import requests

from scripts.backtest_structure_confluence_v2 import (
    DAY_MS, INTERVAL_MS, detect_setups, fetch_15m, index_by_time, iso,
)
from scripts.backtest_structure_confluence_v3_2 import (
    current_universe_meta, frozen_candidate, simulate, metric_rows,
)
from datetime import datetime, timezone

OUTDIR = Path("backtest_results/candidate_a_1h_causality_audit")


def first_1h_confirm_idx(bars, start_i, end_i, level):
    for i in range(max(0, start_i), min(len(bars), end_i + 1)):
        dt = datetime.fromtimestamp(bars[i].t / 1000, tz=timezone.utc)
        if dt.minute == 45 and bars[i].c < level:
            return i
    return None


def main():
    days = 1095
    top_symbols = 80
    min_current_qv = 10_000_000.0
    min_event_qv = 5_000_000.0
    pump_threshold = .15
    dump_threshold = .15
    cost_rate = .001

    sess = requests.Session()
    sess.headers.update({"User-Agent": "candidate-a-1h-causality-audit"})
    end_ms = int(time.time() * 1000)
    start_ms = end_ms - days * DAY_MS
    universe = current_universe_meta(sess, top_symbols, min_current_qv)

    all_rows = []
    causal_rows = []
    late_rows = []
    errors = []
    for n, meta in enumerate(universe, 1):
        sym = meta["symbol"]
        try:
            bars = fetch_15m(sess, sym, max(start_ms, meta["onboard_date"] or start_ms), end_ms)
            idx = index_by_time(bars)
            setups = [
                s for s in detect_setups(sym, bars, pump_threshold, dump_threshold, min_event_qv)
                if frozen_candidate(s)
            ]
            for s in setups:
                result = simulate(s, bars, "STATIC", cost_rate)
                if result is None:
                    continue
                row = asdict(result)
                row.update({"risk_pct": s.risk_pct, "bos_t": s.bos_t, "neckline": s.neckline})
                all_rows.append(row)
                bos_i = idx.get(s.bos_t)
                entry_i = idx.get(s.entry_t)
                if bos_i is None or entry_i is None or entry_i <= 0:
                    raise RuntimeError("cannot locate setup indices")
                retest_i = entry_i - 1
                confirm_i = first_1h_confirm_idx(bars, bos_i, min(len(bars)-1, bos_i + 24), s.neckline)
                causal_confirm_i = first_1h_confirm_idx(bars, bos_i, retest_i, s.neckline)
                audit = {
                    "symbol": s.symbol,
                    "entry_t": s.entry_t,
                    "bos_t": s.bos_t,
                    "retest_t": bars[retest_i].t,
                    "first_1h_confirm_t": bars[confirm_i].t if confirm_i is not None else None,
                    "causal_at_retest": causal_confirm_i is not None,
                    "confirm_lag_bars_after_retest": (confirm_i - retest_i) if confirm_i is not None else None,
                    "net_r": row["net_r"],
                    "outcome": row["outcome"],
                    "risk_pct": s.risk_pct,
                    "target_rr": s.target_rr,
                }
                if causal_confirm_i is not None:
                    causal_rows.append(row)
                else:
                    late_rows.append(audit)
            print(f"[{n}/{len(universe)}] {sym}: frozen={len(setups)} late_confirm_total={len(late_rows)}", flush=True)
        except Exception as exc:
            errors.append({"symbol": sym, "error": repr(exc)})
            print(f"ERROR {sym}: {exc!r}", flush=True)

    all_rows.sort(key=lambda r: r["entry_t"])
    causal_rows.sort(key=lambda r: r["entry_t"])
    late_rows.sort(key=lambda r: r["entry_t"])
    lags = [r["confirm_lag_bars_after_retest"] for r in late_rows if r["confirm_lag_bars_after_retest"] is not None]

    report = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "method": "exact frozen v3.2 Candidate A rebuilt; 1h confirmation must be closed by retest candle",
        "expected_reference_n": 498,
        "rebuilt_frozen_n": len(all_rows),
        "reference_count_matches": len(all_rows) == 498,
        "causal_at_retest_n": len(causal_rows),
        "late_confirmation_n": len(late_rows),
        "late_confirmation_fraction": len(late_rows) / len(all_rows) if all_rows else None,
        "all_frozen_metrics": metric_rows(all_rows),
        "causal_subset_metrics": metric_rows(causal_rows),
        "late_confirmation_metrics": metric_rows([{"net_r": r["net_r"]} for r in late_rows]),
        "late_confirmation_lag_bars": {
            "median": statistics.median(lags) if lags else None,
            "max": max(lags) if lags else None,
            "positive_lag_n": sum(x > 0 for x in lags),
        },
        "errors": errors,
        "interpretation_gate": {
            "historical_candidate_a_is_entry_causal_on_1h_confirmation": len(late_rows) == 0 and len(all_rows) == 498 and not errors,
            "if_false": "Do not enable VST order placement from the old frozen baseline; define and backtest the causal operational rule first.",
        },
        "late_rows": late_rows,
    }

    OUTDIR.mkdir(parents=True, exist_ok=True)
    (OUTDIR / "summary.json").write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    print(json.dumps({k: report[k] for k in ["expected_reference_n", "rebuilt_frozen_n", "reference_count_matches", "causal_at_retest_n", "late_confirmation_n", "late_confirmation_fraction", "all_frozen_metrics", "causal_subset_metrics", "late_confirmation_lag_bars", "interpretation_gate", "errors"]}, indent=2, sort_keys=True), flush=True)
    return 0 if not errors else 2


if __name__ == "__main__":
    raise SystemExit(main())
