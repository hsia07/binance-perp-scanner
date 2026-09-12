#!/usr/bin/env python3
"""Strategy 4 BTC Z-score Regime Lab v2.

Research only. No order placement.

Goal
----
Test whether the weak v1 BTC Z-score mean-reversion idea becomes useful when trades
are allowed only in range / low-trend regimes. This is a bounded, pre-specified
exploratory family, not a free parameter search.

Key design choices
------------------
- BTCUSDT only, 4h bars.
- Completed-bar regime state; entry is next bar open.
- REENTER trigger only: Z-score first exceeds +/-threshold, then re-enters.
- One position at a time; no overlapping trades.
- 1 ATR14 stop, adverse-first, round-trip cost model identical to v1.
- Target is Z05 (long exits when z >= -0.5, short exits when z <= +0.5).
- Z thresholds: 2.0, 2.5, 3.0.
- Max hold: 12h or 24h.
- Regime filters: CONTROL, ADX<20, ADX<25, EMA20/50 gap<0.75 ATR,
  and ADX<25 + gap<0.75 ATR.
- Segments use strict half-open windows.

IMPORTANT
---------
The 2022+ periods were already inspected in Strategy 4 v1, so VAL/FINAL here are
confirmatory context, not pristine untouched validation. Any apparent winner must be
frozen and tested on genuinely new forward data before execution.
"""
from __future__ import annotations

import json
import math
import time
import urllib.request
from pathlib import Path

import numpy as np
import pandas as pd

OUT = Path("backtest_results/strategy4_regime_zscore_v2")
OUT.mkdir(parents=True, exist_ok=True)
BASE = "https://fapi.binance.com/fapi/v1/klines"
START = pd.Timestamp("2020-01-01", tz="UTC")
END = pd.Timestamp("2026-09-12", tz="UTC")
COST = 0.001
TF = "4h"
LOOKBACK = 72
Z_THRESHOLDS = (2.0, 2.5, 3.0)
HOLD_HOURS = (12, 24)
REGIMES = ("CONTROL", "ADX_LT20", "ADX_LT25", "GAP_LT075", "ADX25_GAP075")
SEGMENTS = {
    "DISC": (pd.Timestamp("2020-01-01", tz="UTC"), pd.Timestamp("2022-07-01", tz="UTC")),
    "VAL": (pd.Timestamp("2022-07-01", tz="UTC"), pd.Timestamp("2024-07-01", tz="UTC")),
    "FINAL": (pd.Timestamp("2024-07-01", tz="UTC"), END),
}


def fetch() -> pd.DataFrame:
    step = 14_400_000
    cur = int(START.timestamp() * 1000)
    end = int(END.timestamp() * 1000)
    rows = []
    while cur < end:
        url = f"{BASE}?symbol=BTCUSDT&interval={TF}&startTime={cur}&endTime={end-1}&limit=1500"
        with urllib.request.urlopen(url, timeout=30) as r:
            x = json.load(r)
        if not x:
            break
        rows += x
        nxt = int(x[-1][0]) + step
        if nxt <= cur:
            break
        cur = nxt
        time.sleep(0.03)
    d = pd.DataFrame(rows, columns=["ot", "o", "h", "l", "c", "v", "ct", "q", "n", "tb", "tq", "ig"])
    for c in ("o", "h", "l", "c", "v"):
        d[c] = pd.to_numeric(d[c])
    d["t"] = pd.to_datetime(d.ot, unit="ms", utc=True)
    return d.drop_duplicates("t").sort_values("t").reset_index(drop=True)


def add_indicators(d: pd.DataFrame) -> pd.DataFrame:
    d = d.copy()
    c = d.c
    d["mu"] = c.rolling(LOOKBACK).mean()
    d["sd"] = c.rolling(LOOKBACK).std(ddof=0)
    d["z"] = (c - d.mu) / d.sd
    d["ema20"] = c.ewm(span=20, adjust=False).mean()
    d["ema50"] = c.ewm(span=50, adjust=False).mean()

    prev_c = c.shift(1)
    tr = pd.concat([(d.h - d.l), (d.h - prev_c).abs(), (d.l - prev_c).abs()], axis=1).max(axis=1)
    d["atr"] = tr.rolling(14).mean()

    up = d.h.diff()
    down = -d.l.diff()
    plus_dm = pd.Series(np.where((up > down) & (up > 0), up, 0.0), index=d.index)
    minus_dm = pd.Series(np.where((down > up) & (down > 0), down, 0.0), index=d.index)
    atr_w = tr.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    plus_sm = plus_dm.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    minus_sm = minus_dm.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    plus_di = 100.0 * plus_sm / atr_w
    minus_di = 100.0 * minus_sm / atr_w
    denom = (plus_di + minus_di).replace(0, np.nan)
    dx = 100.0 * (plus_di - minus_di).abs() / denom
    d["adx"] = dx.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    d["ema_gap_atr"] = (d.ema20 - d.ema50).abs() / d.atr
    d["ema20_slope5_atr"] = (d.ema20 - d.ema20.shift(5)).abs() / d.atr
    return d


def regime_ok(row: pd.Series, regime: str) -> bool:
    adx = float(row.adx) if pd.notna(row.adx) else math.nan
    gap = float(row.ema_gap_atr) if pd.notna(row.ema_gap_atr) else math.nan
    if regime == "CONTROL":
        return True
    if not math.isfinite(adx) or not math.isfinite(gap):
        return False
    if regime == "ADX_LT20":
        return adx < 20.0
    if regime == "ADX_LT25":
        return adx < 25.0
    if regime == "GAP_LT075":
        return gap < 0.75
    if regime == "ADX25_GAP075":
        return adx < 25.0 and gap < 0.75
    raise KeyError(regime)


def simulate(d: pd.DataFrame, zthr: float, regime: str, hold_hours: int) -> list[dict]:
    horizon = max(1, hold_hours // 4)
    rows = []
    i = max(LOOKBACK, 60) + 2
    while i < len(d) - horizon - 2:
        prev = float(d.z.iloc[i - 1])
        now = float(d.z.iloc[i])
        if not (math.isfinite(prev) and math.isfinite(now)):
            i += 1
            continue
        side = 0
        if prev >= zthr and now < zthr:
            side = -1
        elif prev <= -zthr and now > -zthr:
            side = 1
        if not side or not regime_ok(d.iloc[i], regime):
            i += 1
            continue

        entry_i = i + 1
        entry = float(d.o.iloc[entry_i])
        risk = float(d.atr.iloc[i])
        if not math.isfinite(risk) or risk <= 0 or entry <= 0:
            i += 1
            continue
        stop = entry - side * risk
        exit_price = float(d.c.iloc[min(entry_i + horizon - 1, len(d) - 1)])
        exit_i = min(entry_i + horizon - 1, len(d) - 1)
        outcome = "TIME"

        for j in range(entry_i, min(entry_i + horizon, len(d))):
            b = d.iloc[j]
            hit_stop = (side == 1 and float(b.l) <= stop) or (side == -1 and float(b.h) >= stop)
            if hit_stop:
                exit_price = stop
                exit_i = j
                outcome = "SL"
                break
            zj = float(d.z.iloc[j])
            target_hit = (side == 1 and math.isfinite(zj) and zj >= -0.5) or (side == -1 and math.isfinite(zj) and zj <= 0.5)
            if target_hit:
                exit_price = float(b.c)
                exit_i = j
                outcome = "Z05"
                break

        net_r = side * (exit_price - entry) / risk - COST * entry / risk
        rows.append({
            "signal_t": d.t.iloc[i],
            "entry_t": d.t.iloc[entry_i],
            "exit_t": d.t.iloc[exit_i],
            "side": "LONG" if side == 1 else "SHORT",
            "zthr": zthr,
            "regime": regime,
            "hold_hours": hold_hours,
            "signal_z": now,
            "signal_adx": float(d.adx.iloc[i]) if pd.notna(d.adx.iloc[i]) else None,
            "signal_ema_gap_atr": float(d.ema_gap_atr.iloc[i]) if pd.notna(d.ema_gap_atr.iloc[i]) else None,
            "entry": entry,
            "stop": stop,
            "net_r": float(net_r),
            "outcome": outcome,
        })
        # One position at a time. Resume only after the completed exit bar.
        i = max(i + 1, exit_i + 1)
    return rows


def metrics(rows: list[dict]) -> dict:
    vals = np.asarray([float(r["net_r"]) for r in rows], dtype=float)
    n = len(vals)
    if n == 0:
        return {"n": 0, "avg_r": None, "pf": None, "sum_r": 0.0, "win_rate": None, "max_dd": 0.0}
    gp = vals[vals > 0].sum()
    gl = -vals[vals < 0].sum()
    eq = np.cumsum(vals)
    peak = np.maximum.accumulate(np.r_[0.0, eq])
    dd = peak[1:] - eq
    return {
        "n": int(n),
        "avg_r": float(vals.mean()),
        "pf": float(gp / gl) if gl > 0 else None,
        "sum_r": float(vals.sum()),
        "win_rate": float((vals > 0).mean()),
        "max_dd": float(dd.max()) if n else 0.0,
    }


def in_segment(row: dict, name: str) -> bool:
    start, end = SEGMENTS[name]
    t = row["entry_t"]
    return start <= t < end


def side_consistent(rows: list[dict]) -> bool:
    for side in ("LONG", "SHORT"):
        xs = [r for r in rows if r["side"] == side]
        m = metrics(xs)
        if m["n"] >= 8 and (m["avg_r"] is None or m["avg_r"] < 0):
            return False
    return True


def main() -> int:
    d = add_indicators(fetch())
    all_trades = []
    summary_rows = []
    configs = []

    for zthr in Z_THRESHOLDS:
        for regime in REGIMES:
            for hold_hours in HOLD_HOURS:
                trades = simulate(d, zthr, regime, hold_hours)
                cfg = {"zthr": zthr, "regime": regime, "hold_hours": hold_hours}
                configs.append(cfg)
                all_trades.extend(trades)
                for seg in SEGMENTS:
                    seg_rows = [r for r in trades if in_segment(r, seg)]
                    for side in ("ALL", "LONG", "SHORT"):
                        xs = seg_rows if side == "ALL" else [r for r in seg_rows if r["side"] == side]
                        summary_rows.append({**cfg, "segment": seg, "side": side, **metrics(xs)})

    summary = pd.DataFrame(summary_rows)
    summary.to_csv(OUT / "summary.csv", index=False)
    pd.DataFrame(all_trades).to_csv(OUT / "trades.csv", index=False)

    # Candidate selection uses DISC only. VAL/FINAL are viewed only after ranking.
    disc = summary[(summary.segment == "DISC") & (summary.side == "ALL")].copy()
    disc["score"] = disc.avg_r.fillna(-999) * np.sqrt(disc.n.clip(lower=0))
    eligible = disc[(disc.n >= 30) & (disc.avg_r > 0.03) & (disc.pf.fillna(0) > 1.08)].sort_values("score", ascending=False)
    selected = eligible.head(5)

    candidate_reports = []
    for _, row in selected.iterrows():
        zthr = float(row.zthr)
        regime = str(row.regime)
        hold_hours = int(row.hold_hours)
        cfg_trades = [r for r in all_trades if float(r["zthr"]) == zthr and r["regime"] == regime and int(r["hold_hours"]) == hold_hours]
        report = {"config": {"zthr": zthr, "regime": regime, "hold_hours": hold_hours}, "segments": {}}
        contextual_pass = True
        for seg in SEGMENTS:
            xs = [r for r in cfg_trades if in_segment(r, seg)]
            m = metrics(xs)
            report["segments"][seg] = {
                "all": m,
                "long": metrics([r for r in xs if r["side"] == "LONG"]),
                "short": metrics([r for r in xs if r["side"] == "SHORT"]),
                "side_consistent": side_consistent(xs),
            }
            if seg in ("VAL", "FINAL"):
                contextual_pass = contextual_pass and (
                    m["n"] >= 20
                    and m["avg_r"] is not None and m["avg_r"] > 0
                    and (m["pf"] or 0) > 1.05
                    and side_consistent(xs)
                )
        report["replication_worthy"] = bool(contextual_pass)
        candidate_reports.append(report)

    meta = {
        "strategy": "Strategy 4 BTC Z-score Regime Lab v2",
        "research_only": True,
        "order_placement": False,
        "exploratory": True,
        "symbol": "BTCUSDT",
        "timeframe": TF,
        "lookback": LOOKBACK,
        "z_thresholds": list(Z_THRESHOLDS),
        "hold_hours": list(HOLD_HOURS),
        "regimes": list(REGIMES),
        "trigger": "REENTER only; completed signal bar; next-bar-open entry",
        "target": "Z05",
        "stop": "1 ATR14 from entry using completed signal bar ATR",
        "cost_rate": COST,
        "position_overlap": "forbidden; one position at a time",
        "segments": {k: [str(v[0]), str(v[1])] for k, v in SEGMENTS.items()},
        "selection": {
            "discovery_only": True,
            "eligible": "DISC n>=30, AvgR>0.03, PF>1.08",
            "rank": "AvgR * sqrt(N)",
            "top_k": 5,
            "replication_worthy_context_rule": "VAL and FINAL each n>=20, AvgR>0, PF>1.05, and any side with >=8 trades must have non-negative AvgR",
        },
        "warning": "VAL/FINAL dates were already inspected in Strategy 4 v1, so they are confirmatory context rather than pristine untouched validation. A winner must be frozen and tested on new forward data.",
        "candidate_reports": candidate_reports,
        "replication_worthy": [x for x in candidate_reports if x["replication_worthy"]],
    }
    (OUT / "meta.json").write_text(json.dumps(meta, indent=2, default=str), encoding="utf-8")
    print(json.dumps({
        "bars": len(d),
        "configs": len(configs),
        "eligible_discovery": len(eligible),
        "selected": len(candidate_reports),
        "replication_worthy": len(meta["replication_worthy"]),
        "research_only": True,
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
