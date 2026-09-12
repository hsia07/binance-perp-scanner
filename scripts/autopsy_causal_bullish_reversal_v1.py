#!/usr/bin/env python3
"""Exploratory loser autopsy for fully-causal Candidate A v1.

Research only. No order placement and no strategy mutation.

The feature definitions below are frozen in code before this autopsy sees outcomes.
All features use candles COMPLETED strictly before the trade entry timestamp.
The source trades are the exact artifact from GitHub Actions run 34689815157.

Questions:
- Are losing SHORT trades disproportionately entered against an already-forming
  15m / 1h bullish reversal?
- In particular, do W/double-bottom structure, higher lows, bullish BOS, and
  W-neckline breakout/hold occur more often before losers than winners?

This is exploratory evidence only. Any promising veto must be separately frozen
and tested in a later untouched backtest; this script must not promote a veto.
"""
from __future__ import annotations

import json
import math
import random
import statistics
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import requests

from scripts.backtest_structure_confluence_v2 import (
    BASE, DAY_MS, INTERVAL_MS, Bar, atr14, get_json, pivots,
)
from scripts.backtest_structure_confluence_v3_2 import metric_rows

SOURCE_DIR = Path("source_artifact")
OUTDIR = Path("backtest_results/causal_bullish_reversal_autopsy_v1")
VARIANTS = ("STRICT_ORIGINAL_WINDOW", "REARM_6H")
SOURCE_FILES = {
    "STRICT_ORIGINAL_WINDOW": "strict_original_window_trades.json",
    "REARM_6H": "rearm_6h_trades.json",
}
LOOKBACK_MS = 7 * DAY_MS
BOOTSTRAP_N = 10000
SEED = 39121

FEATURES = (
    "w_15m",
    "w_15m_neckline_test",
    "w_15m_breakout_hold",
    "higher_low_15m",
    "bullish_bos_15m",
    "bullish_structure_15m",
    "w_1h",
    "w_1h_neckline_test",
    "w_1h_breakout_hold",
    "higher_low_1h",
    "bullish_bos_1h",
    "bullish_structure_1h",
    "mtf_bullish_reversal",
)


def finite(x) -> Optional[float]:
    try:
        v = float(x)
        return v if math.isfinite(v) else None
    except (TypeError, ValueError):
        return None


def fetch_window(session: requests.Session, symbol: str, start_ms: int, end_ms: int) -> List[Bar]:
    out = []
    cur = start_ms
    while cur < end_ms:
        data = get_json(session, "/fapi/v1/klines", {
            "symbol": symbol,
            "interval": "15m",
            "startTime": cur,
            "endTime": end_ms - 1,
            "limit": 1500,
        })
        if not data:
            break
        for x in data:
            t = int(x[0])
            if start_ms <= t < end_ms:
                out.append(Bar(t, float(x[1]), float(x[2]), float(x[3]), float(x[4]), float(x[5]), float(x[7])))
        nxt = int(data[-1][0]) + INTERVAL_MS
        if nxt <= cur:
            break
        cur = nxt
        if len(data) < 1500:
            break
        time.sleep(.05)
    dedup = {b.t: b for b in out}
    return [dedup[t] for t in sorted(dedup)]


def aggregate_completed_1h(bars15: List[Bar], entry_t: int) -> List[Bar]:
    groups: Dict[int, List[Bar]] = defaultdict(list)
    for b in bars15:
        if b.t >= entry_t:
            continue
        hour = (b.t // (60*60*1000)) * (60*60*1000)
        groups[hour].append(b)
    out = []
    for hour in sorted(groups):
        xs = sorted(groups[hour], key=lambda b: b.t)
        expected = [hour + k*INTERVAL_MS for k in range(4)]
        if [b.t for b in xs] != expected:
            continue
        # The 00/15/30/45 bars are all strictly before entry, therefore this 1h bar is complete.
        out.append(Bar(hour, xs[0].o, max(b.h for b in xs), min(b.l for b in xs), xs[-1].c,
                       sum(b.v for b in xs), sum(b.qv for b in xs)))
    return out


def last_two_confirmed_lows(bars: List[Bar], left=2, right=2) -> Tuple[Optional[int], Optional[int], List[bool], List[bool]]:
    if len(bars) < left + right + 8:
        return None, None, [], []
    ph, pl = pivots(bars, left, right)
    lows = [i for i, v in enumerate(pl) if v]
    if len(lows) < 2:
        return None, None, ph, pl
    return lows[-2], lows[-1], ph, pl


def detect_structure(bars: List[Bar], timeframe: str) -> dict:
    """Pre-specified causal bullish-structure descriptors.

    W definition:
    - two most recent confirmed pivot lows;
    - troughs within 3% of one another;
    - 15m separation 4..96 bars; 1h separation 2..72 bars;
    - neckline = highest high strictly between the two lows.

    Neckline test:
    - latest completed candle traded to within 0.25 ATR below the neckline, and
      closes no more than 0.50 ATR below it.

    Breakout/hold:
    - at least one completed close after the second trough is above neckline; and
    - latest completed close remains above neckline.

    Higher-low and bullish-BOS are also measured independently.
    """
    blank = {
        "w": False, "w_neckline_test": False, "w_breakout_hold": False,
        "higher_low": False, "bullish_bos": False, "bullish_structure": False,
        "w_neckline": None, "w_low1": None, "w_low2": None,
    }
    if len(bars) < 20:
        return blank
    a = atr14(bars)
    last_atr = next((x for x in reversed(a) if x is not None and x > 0), None)
    l1, l2, ph, pl = last_two_confirmed_lows(bars, 2, 2)
    if l1 is None or l2 is None:
        return blank

    low1, low2 = bars[l1].l, bars[l2].l
    higher_low = low2 > low1

    # Bullish BOS: after the most recent confirmed pivot low, current completed close
    # is above the most recent confirmed pivot high that preceded that low.
    prior_highs = [i for i, v in enumerate(ph) if v and i < l2]
    bullish_bos = bool(prior_highs and bars[-1].c > bars[prior_highs[-1]].h)

    min_sep, max_sep = ((4, 96) if timeframe == "15m" else (2, 72))
    sep = l2 - l1
    similar = min(low1, low2) > 0 and abs(low2-low1) / min(low1, low2) <= .03
    w = bool(min_sep <= sep <= max_sep and similar and l2-l1 >= 2)
    neckline = None
    w_test = False
    w_hold = False
    if w:
        middle = bars[l1+1:l2]
        if middle:
            neckline = max(b.h for b in middle)
            if last_atr and neckline > 0:
                w_test = bars[-1].h >= neckline - .25*last_atr and bars[-1].c >= neckline - .50*last_atr
            after = bars[l2+1:]
            crossed = any(b.c > neckline for b in after)
            w_hold = bool(crossed and bars[-1].c > neckline)

    bullish_structure = bool(w_hold or (higher_low and bullish_bos))
    return {
        "w": w,
        "w_neckline_test": w_test,
        "w_breakout_hold": w_hold,
        "higher_low": higher_low,
        "bullish_bos": bullish_bos,
        "bullish_structure": bullish_structure,
        "w_neckline": neckline,
        "w_low1": low1,
        "w_low2": low2,
    }


def features_before_entry(bars15: List[Bar], entry_t: int) -> dict:
    completed15 = [b for b in bars15 if b.t < entry_t]
    # Bound feature horizons exactly as pre-specified: 48h for 15m, 7d for 1h.
    s15 = detect_structure(completed15[-192:], "15m")
    bars1h = aggregate_completed_1h(completed15, entry_t)
    s1 = detect_structure(bars1h[-168:], "1h")
    out = {
        "w_15m": s15["w"],
        "w_15m_neckline_test": s15["w_neckline_test"],
        "w_15m_breakout_hold": s15["w_breakout_hold"],
        "higher_low_15m": s15["higher_low"],
        "bullish_bos_15m": s15["bullish_bos"],
        "bullish_structure_15m": s15["bullish_structure"],
        "w_1h": s1["w"],
        "w_1h_neckline_test": s1["w_neckline_test"],
        "w_1h_breakout_hold": s1["w_breakout_hold"],
        "higher_low_1h": s1["higher_low"],
        "bullish_bos_1h": s1["bullish_bos"],
        "bullish_structure_1h": s1["bullish_structure"],
    }
    out["mtf_bullish_reversal"] = bool(out["bullish_structure_15m"] and out["bullish_structure_1h"])
    out["detail_15m"] = s15
    out["detail_1h"] = s1
    return out


def prevalence(rows: List[dict], feature: str, winner: Optional[bool] = None) -> Tuple[int, int, Optional[float]]:
    xs = rows if winner is None else [r for r in rows if (r["net_r"] > 0) == winner]
    if not xs:
        return 0, 0, None
    n = len(xs)
    k = sum(bool(r[feature]) for r in xs)
    return k, n, k/n


def bootstrap_prevalence_diff(rows: List[dict], feature: str, n_iter=BOOTSTRAP_N, seed=SEED) -> dict:
    wins = [r for r in rows if r["net_r"] > 0]
    losses = [r for r in rows if r["net_r"] <= 0]
    if not wins or not losses:
        return {"iterations": 0}
    rng = random.Random(seed)
    diffs = []
    for _ in range(n_iter):
        pw = sum(bool(wins[rng.randrange(len(wins))][feature]) for _ in range(len(wins))) / len(wins)
        pl = sum(bool(losses[rng.randrange(len(losses))][feature]) for _ in range(len(losses))) / len(losses)
        diffs.append(pl-pw)
    diffs.sort()
    def q(p):
        idx = min(len(diffs)-1, max(0, int(round((len(diffs)-1)*p))))
        return diffs[idx]
    return {"iterations": n_iter, "p2_5": q(.025), "p50": q(.50), "p97_5": q(.975)}


def analyze_feature(rows: List[dict], feature: str, seed_offset: int) -> dict:
    kw, nw, pw = prevalence(rows, feature, True)
    kl, nl, pl = prevalence(rows, feature, False)
    ka, na, pa = prevalence(rows, feature, None)
    true_rows = [r for r in rows if r[feature]]
    false_rows = [r for r in rows if not r[feature]]
    return {
        "overall": {"true_n": ka, "n": na, "prevalence": pa},
        "winners": {"true_n": kw, "n": nw, "prevalence": pw},
        "losers": {"true_n": kl, "n": nl, "prevalence": pl},
        "loser_minus_winner_prevalence": (pl-pw) if pl is not None and pw is not None else None,
        "bootstrap_ci": bootstrap_prevalence_diff(rows, feature, BOOTSTRAP_N, SEED+seed_offset),
        "feature_true_metrics": metric_rows(true_rows),
        "feature_false_metrics": metric_rows(false_rows),
        "exploratory_veto_metrics": metric_rows(false_rows),
    }


def by_year(rows: List[dict]) -> dict:
    years = sorted({int(r.get("year") or datetime.fromtimestamp(r["entry_t"]/1000, tz=timezone.utc).year) for r in rows})
    out = {}
    for y in years:
        xs = [r for r in rows if int(r.get("year") or datetime.fromtimestamp(r["entry_t"]/1000, tz=timezone.utc).year) == y]
        out[str(y)] = metric_rows(xs)
    return out


def main():
    loaded = {}
    for variant, filename in SOURCE_FILES.items():
        path = SOURCE_DIR / filename
        if not path.exists():
            raise SystemExit(f"missing exact source artifact: {path}")
        loaded[variant] = json.loads(path.read_text(encoding="utf-8"))

    sess = requests.Session()
    sess.headers.update({"User-Agent": "causal-bullish-reversal-autopsy-v1"})

    # Union exact source trades so a shared trade is fetched/analyzed only once.
    unique = {}
    for variant, rows in loaded.items():
        for r in rows:
            key = (str(r["symbol"]), int(r["entry_t"]))
            unique[key] = r

    feature_cache = {}
    errors = []
    items = sorted(unique.items(), key=lambda kv: kv[0])
    for n, ((symbol, entry_t), _) in enumerate(items, 1):
        try:
            bars = fetch_window(sess, symbol, entry_t-LOOKBACK_MS, entry_t)
            if len(bars) < 40:
                raise RuntimeError(f"insufficient pre-entry 15m bars: {len(bars)}")
            feature_cache[(symbol, entry_t)] = features_before_entry(bars, entry_t)
        except Exception as exc:
            errors.append({"symbol": symbol, "entry_t": entry_t, "error": repr(exc)})
        if n % 50 == 0 or n == len(items):
            print(f"feature_audit {n}/{len(items)} errors={len(errors)}", flush=True)
        time.sleep(.035)

    report = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "research_only": True,
        "order_placement": False,
        "source_run_id": 34689815157,
        "source_artifact": "candidate-a-causal-v1",
        "definitions_frozen_before_outcome_comparison": True,
        "causal_feature_rule": "only completed candles strictly before entry_t",
        "feature_horizons": {"15m": "48h", "1h": "7d"},
        "w_definition": {
            "two_most_recent_confirmed_pivot_lows": True,
            "pivot_left_right": 2,
            "trough_similarity_max_fraction": .03,
            "15m_separation_bars": [4, 96],
            "1h_separation_bars": [2, 72],
            "neckline": "max high strictly between troughs",
        },
        "errors": errors,
        "variants": {},
        "interpretation": "Exploratory autopsy only. A promising feature/veto requires a separately frozen untouched validation run.",
    }
    enriched_all = {}
    for variant in VARIANTS:
        enriched = []
        missing = 0
        for r in loaded[variant]:
            key = (str(r["symbol"]), int(r["entry_t"]))
            feat = feature_cache.get(key)
            if feat is None:
                missing += 1
                continue
            y = dict(r)
            for f in FEATURES:
                y[f] = bool(feat[f])
            y["feature_detail_15m"] = feat["detail_15m"]
            y["feature_detail_1h"] = feat["detail_1h"]
            enriched.append(y)
        enriched_all[variant] = enriched
        feature_results = {f: analyze_feature(enriched, f, idx*97) for idx, f in enumerate(FEATURES)}
        mtf_kept = [r for r in enriched if not r["mtf_bullish_reversal"]]
        report["variants"][variant] = {
            "source_trade_n": len(loaded[variant]),
            "analyzed_trade_n": len(enriched),
            "missing_feature_rows": missing,
            "base_metrics": metric_rows(enriched),
            "features": feature_results,
            "pre_specified_composite_mtf_veto": {
                "definition": "bullish_structure_15m AND bullish_structure_1h",
                "vetoed_n": sum(r["mtf_bullish_reversal"] for r in enriched),
                "kept_n": len(mtf_kept),
                "kept_metrics_exploratory": metric_rows(mtf_kept),
                "kept_by_year_exploratory": by_year(mtf_kept),
            },
        }

    OUTDIR.mkdir(parents=True, exist_ok=True)
    (OUTDIR/"summary.json").write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    for variant, rows in enriched_all.items():
        (OUTDIR/f"{variant.lower()}_annotated.json").write_text(json.dumps(rows, indent=2, sort_keys=True), encoding="utf-8")

    # Compact console output: exact evidence needed to judge whether a later frozen veto test is warranted.
    compact = {"errors": errors, "variants": {}}
    for variant in VARIANTS:
        vr = report["variants"][variant]
        compact["variants"][variant] = {
            "source_trade_n": vr["source_trade_n"],
            "analyzed_trade_n": vr["analyzed_trade_n"],
            "base_metrics": vr["base_metrics"],
            "features": {
                f: {
                    "winner_prevalence": vr["features"][f]["winners"]["prevalence"],
                    "loser_prevalence": vr["features"][f]["losers"]["prevalence"],
                    "loser_minus_winner": vr["features"][f]["loser_minus_winner_prevalence"],
                    "bootstrap_ci": vr["features"][f]["bootstrap_ci"],
                    "veto_metrics": vr["features"][f]["exploratory_veto_metrics"],
                } for f in FEATURES
            },
            "mtf_composite": vr["pre_specified_composite_mtf_veto"],
        }
    print(json.dumps(compact, indent=2, sort_keys=True), flush=True)
    return 0 if not errors else 2


if __name__ == "__main__":
    raise SystemExit(main())
