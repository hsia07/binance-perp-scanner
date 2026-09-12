#!/usr/bin/env python3
"""v3.6 2024 regime autopsy.

Research-only diagnostic on the exact frozen Candidate A trade rows inherited from
v3.5. This script does NOT change trade selection, entry, stop, target, fee model,
or v3.5 allocation rules.

Question: why did the same SHORT-after-pump setup perform poorly in 2024 but
materially better in 2025-2026?

All context features are causal: only fully closed 1h bars and resolved events
available before each trade entry are used.

Pre-specified exploratory feature families:
- cross-sectional breadth and median alt returns (24h / 7d)
- cross-sectional dispersion (24h / 7d)
- 7d median alt beta/correlation to BTC
- resolved 14d pump intensity/concentration/magnitude
- resolved 14d breakout success
- relative liquidity/activity: 24h quote volume vs trailing 30d daily average

No feature or threshold may be promoted directly from this run. v3.6 is an autopsy
that may motivate a separately frozen v3.7 score and then untouched/forward
validation.

Funding/OI are intentionally excluded: historical OI availability is not sufficient
for the full 2023-2026 sample, and mixing partial-history derivatives features would
make cross-year comparisons misleading.
"""
from __future__ import annotations

import argparse
import bisect
import csv
import json
import math
import random
import statistics
import time
from collections import Counter, deque
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

import requests

BASE = "https://fapi.binance.com"
HOUR_MS = 60 * 60 * 1000
DAY_MS = 24 * HOUR_MS

FEATURES = [
    "breadth_24h_pos", "breadth_24h_gt3", "breadth_7d_pos", "breadth_7d_gt10",
    "median_alt_24h_ret", "median_alt_7d_ret", "dispersion_24h", "dispersion_7d",
    "median_alt_beta_7d", "median_alt_corr_btc_7d", "pump_event_n_14d",
    "pump_active_symbols_14d", "pump_events_per_active_symbol_14d",
    "pump_symbol_hhi_14d", "pump_top10pct_symbol_share_14d",
    "median_pump_return_14d", "p90_pump_return_14d", "pump_reversal_rate_14d",
    "pump_continuation_rate_14d", "breakout_event_n_14d",
    "breakout_success_rate_14d", "median_quotevol_ratio_24h_to_30d",
]


@dataclass
class HBar:
    t: int
    o: float
    h: float
    l: float
    c: float
    qv: float


class Series:
    def __init__(self, bars: List[HBar]):
        self.bars = bars
        self.close_t = [b.t + HOUR_MS for b in bars]
        self.close = [b.c for b in bars]
        self.qv = [b.qv for b in bars]
        self.qv_prefix = [0.0]
        for x in self.qv:
            self.qv_prefix.append(self.qv_prefix[-1] + x)
        self.ret_by_t: Dict[int, float] = {}
        for a, b in zip(bars[:-1], bars[1:]):
            ta = a.t + HOUR_MS
            tb = b.t + HOUR_MS
            if tb - ta == HOUR_MS and a.c > 0 and b.c > 0:
                self.ret_by_t[tb] = math.log(b.c / a.c)

    def idx_at(self, t_ms: int) -> int:
        return bisect.bisect_right(self.close_t, t_ms) - 1

    def close_at(self, t_ms: int) -> Optional[float]:
        idx = self.idx_at(t_ms)
        return self.close[idx] if idx >= 0 else None

    def return_between(self, end_t: int, lookback_ms: int) -> Optional[float]:
        c1 = self.close_at(end_t)
        c0 = self.close_at(end_t - lookback_ms)
        if c1 is None or c0 is None or c0 <= 0:
            return None
        return c1 / c0 - 1.0

    def qv_sum(self, start_t: int, end_t: int) -> float:
        lo = bisect.bisect_right(self.close_t, start_t)
        hi = bisect.bisect_right(self.close_t, end_t)
        return self.qv_prefix[hi] - self.qv_prefix[lo]

    def quotevol_ratio_24h_to_30d(self, end_t: int) -> Optional[float]:
        q24 = self.qv_sum(end_t - DAY_MS, end_t)
        q30 = self.qv_sum(end_t - 30 * DAY_MS, end_t)
        daily_avg = q30 / 30.0
        return q24 / daily_avg if daily_avg > 0 else None


def f(x, default=None):
    try:
        if x is None or x == "":
            return default
        return float(x)
    except (TypeError, ValueError):
        return default


def i(x, default=0):
    try:
        return int(float(x))
    except (TypeError, ValueError):
        return default


def get_json(session, path, params=None, retries=6):
    for attempt in range(retries):
        try:
            r = session.get(BASE + path, params=params, timeout=30)
            if r.status_code == 200:
                return r.json()
            if r.status_code in (418, 429):
                time.sleep(min(20, 1.5 * (2 ** attempt)))
                continue
            if r.status_code >= 500:
                time.sleep(min(10, 2 ** attempt))
                continue
            raise RuntimeError(f"HTTP {r.status_code}: {r.text[:200]}")
        except (requests.RequestException, RuntimeError):
            if attempt == retries - 1:
                raise
            time.sleep(min(10, 2 ** attempt))
    raise RuntimeError("unreachable")


def fetch_1h(session, symbol: str, start_ms: int, end_ms: int) -> List[HBar]:
    out: List[HBar] = []
    cur = start_ms
    while cur < end_ms:
        data = get_json(session, "/fapi/v1/klines", {
            "symbol": symbol, "interval": "1h", "startTime": cur,
            "endTime": end_ms, "limit": 1500,
        })
        if not data:
            break
        out.extend(HBar(int(x[0]), float(x[1]), float(x[2]), float(x[3]), float(x[4]), float(x[7])) for x in data)
        nxt = int(data[-1][0]) + HOUR_MS
        if nxt <= cur:
            break
        cur = nxt
        if len(data) < 1500:
            break
        time.sleep(0.06)
    dedup = {b.t: b for b in out if start_ms <= b.t <= end_ms}
    return [dedup[k] for k in sorted(dedup)]


def detect_pumps(symbol: str, bars: List[HBar], pump=0.15, cooldown_hours=24) -> List[dict]:
    events = []
    last_i = -10000
    for idx in range(24, len(bars) - 24):
        if idx - last_i < cooldown_hours:
            continue
        base_low = min(x.l for x in bars[idx - 24:idx])
        if base_low <= 0:
            continue
        ret = bars[idx].c / base_low - 1.0
        if ret < pump:
            continue
        event_px = bars[idx].c
        amp = event_px - base_low
        rev_level = event_px - 0.50 * amp
        cont_level = event_px * 1.10
        outcome = "NONE"
        hit_i = idx + 24
        for j in range(idx + 1, idx + 25):
            b = bars[j]
            hit_cont = b.h >= cont_level
            hit_rev = b.l <= rev_level
            if hit_cont and hit_rev:
                outcome = "CONTINUATION"
                hit_i = j
                break
            if hit_cont:
                outcome = "CONTINUATION"
                hit_i = j
                break
            if hit_rev:
                outcome = "REVERSAL"
                hit_i = j
                break
        events.append({
            "symbol": symbol,
            "event_t": bars[idx].t + HOUR_MS,
            "resolution_t": bars[hit_i].t + HOUR_MS,
            "pump_return": ret,
            "outcome": outcome,
        })
        last_i = idx
    return events


def detect_breakouts(symbol: str, bars: List[HBar], lookback_hours=168, buffer=0.01, cooldown_hours=24) -> List[dict]:
    """Event = close >=1% above prior 7d high; success = 24h-later close >= event close."""
    if len(bars) <= lookback_hours + 24:
        return []
    dq = deque()
    events = []
    last_i = -10000
    for idx in range(lookback_hours):
        while dq and bars[dq[-1]].h <= bars[idx].h:
            dq.pop()
        dq.append(idx)
    for idx in range(lookback_hours, len(bars) - 24):
        while dq and dq[0] < idx - lookback_hours:
            dq.popleft()
        prior_high = bars[dq[0]].h if dq else None
        if prior_high and idx - last_i >= cooldown_hours and bars[idx].c >= prior_high * (1.0 + buffer):
            resolved = bars[idx + 24]
            events.append({
                "symbol": symbol,
                "event_t": bars[idx].t + HOUR_MS,
                "resolution_t": resolved.t + HOUR_MS,
                "event_price": bars[idx].c,
                "prior_high": prior_high,
                "success": bool(resolved.c >= bars[idx].c),
                "return_24h": resolved.c / bars[idx].c - 1.0,
            })
            last_i = idx
        while dq and bars[dq[-1]].h <= bars[idx].h:
            dq.pop()
        dq.append(idx)
    return events


def percentile(xs: Sequence[float], p: float) -> Optional[float]:
    if not xs:
        return None
    ys = sorted(xs)
    if len(ys) == 1:
        return ys[0]
    k = (len(ys) - 1) * p
    lo, hi = int(math.floor(k)), int(math.ceil(k))
    if lo == hi:
        return ys[lo]
    return ys[lo] * (hi - k) + ys[hi] * (k - lo)


def beta_corr(asset: Series, btc: Series, entry_t: int, hours=168) -> Tuple[Optional[float], Optional[float]]:
    start_t = entry_t - hours * HOUR_MS
    btc_pairs = [(t, r) for t, r in btc.ret_by_t.items() if start_t < t <= entry_t]
    pairs = [(br, asset.ret_by_t[t]) for t, br in btc_pairs if t in asset.ret_by_t]
    if len(pairs) < 72:
        return None, None
    x = [a for a, _ in pairs]
    y = [b for _, b in pairs]
    mx, my = statistics.mean(x), statistics.mean(y)
    vx = sum((a - mx) ** 2 for a in x)
    vy = sum((b - my) ** 2 for b in y)
    if vx <= 0 or vy <= 0:
        return None, None
    cov = sum((a - mx) * (b - my) for a, b in pairs)
    return cov / vx, cov / math.sqrt(vx * vy)


def event_concentration(events: List[dict]) -> dict:
    if not events:
        return {
            "pump_event_n_14d": 0, "pump_active_symbols_14d": 0,
            "pump_events_per_active_symbol_14d": 0.0, "pump_symbol_hhi_14d": None,
            "pump_top10pct_symbol_share_14d": None, "median_pump_return_14d": None,
            "p90_pump_return_14d": None, "pump_reversal_rate_14d": None,
            "pump_continuation_rate_14d": None,
        }
    counts = Counter(e["symbol"] for e in events)
    n = len(events)
    shares = sorted((c / n for c in counts.values()), reverse=True)
    topk = max(1, math.ceil(0.10 * len(shares)))
    rets = [float(e["pump_return"]) for e in events]
    return {
        "pump_event_n_14d": n,
        "pump_active_symbols_14d": len(counts),
        "pump_events_per_active_symbol_14d": n / len(counts),
        "pump_symbol_hhi_14d": sum(s * s for s in shares),
        "pump_top10pct_symbol_share_14d": sum(shares[:topk]),
        "median_pump_return_14d": statistics.median(rets),
        "p90_pump_return_14d": percentile(rets, 0.90),
        "pump_reversal_rate_14d": sum(e["outcome"] == "REVERSAL" for e in events) / n,
        "pump_continuation_rate_14d": sum(e["outcome"] == "CONTINUATION" for e in events) / n,
    }


def breakout_context(events: List[dict]) -> dict:
    if not events:
        return {"breakout_event_n_14d": 0, "breakout_success_rate_14d": None}
    return {
        "breakout_event_n_14d": len(events),
        "breakout_success_rate_14d": sum(bool(e["success"]) for e in events) / len(events),
    }


def cross_section_context(series_by_symbol: Dict[str, Series], entry_t: int) -> dict:
    r24, r7, qratios, betas, corrs = [], [], [], [], []
    btc = series_by_symbol.get("BTCUSDT")
    for sym, s in series_by_symbol.items():
        if sym in ("BTCUSDT", "ETHUSDT"):
            continue
        a = s.return_between(entry_t, DAY_MS)
        b = s.return_between(entry_t, 7 * DAY_MS)
        if a is not None:
            r24.append(a)
        if b is not None:
            r7.append(b)
        q = s.quotevol_ratio_24h_to_30d(entry_t)
        if q is not None and math.isfinite(q):
            qratios.append(q)
        if btc is not None:
            beta, corr = beta_corr(s, btc, entry_t, 168)
            if beta is not None and math.isfinite(beta):
                betas.append(beta)
            if corr is not None and math.isfinite(corr):
                corrs.append(corr)
    return {
        "cross_section_n_24h": len(r24),
        "cross_section_n_7d": len(r7),
        "breadth_24h_pos": sum(x > 0 for x in r24) / len(r24) if r24 else None,
        "breadth_24h_gt3": sum(x > 0.03 for x in r24) / len(r24) if r24 else None,
        "breadth_7d_pos": sum(x > 0 for x in r7) / len(r7) if r7 else None,
        "breadth_7d_gt10": sum(x > 0.10 for x in r7) / len(r7) if r7 else None,
        "median_alt_24h_ret": statistics.median(r24) if r24 else None,
        "median_alt_7d_ret": statistics.median(r7) if r7 else None,
        "dispersion_24h": statistics.pstdev(r24) if len(r24) >= 2 else None,
        "dispersion_7d": statistics.pstdev(r7) if len(r7) >= 2 else None,
        "median_alt_beta_7d": statistics.median(betas) if betas else None,
        "median_alt_corr_btc_7d": statistics.median(corrs) if corrs else None,
        "median_quotevol_ratio_24h_to_30d": statistics.median(qratios) if qratios else None,
    }


def max_dd(rs: List[float]) -> float:
    eq = peak = dd = 0.0
    for r in rs:
        eq += r
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
    return dd


def trade_metrics(rows: List[dict]) -> dict:
    if not rows:
        return {"trades": 0}
    rs = [f(r.get("net_r"), 0.0) for r in rows]
    wins = [x for x in rs if x > 0]
    losses = [x for x in rs if x <= 0]
    return {
        "trades": len(rs), "win_rate": len(wins) / len(rs),
        "avg_r": statistics.mean(rs), "median_r": statistics.median(rs),
        "sum_r": sum(rs), "pf": sum(wins) / abs(sum(losses)) if losses and sum(losses) != 0 else None,
        "max_dd_r": max_dd(rs),
    }


def values(rows: List[dict], feature: str) -> List[float]:
    out = []
    for r in rows:
        x = f(r.get(feature))
        if x is not None and math.isfinite(x):
            out.append(x)
    return out


def standardized_mean_diff(a: List[float], b: List[float]) -> Optional[float]:
    if len(a) < 2 or len(b) < 2:
        return None
    pooled = math.sqrt((statistics.pvariance(a) + statistics.pvariance(b)) / 2.0)
    return 0.0 if pooled == 0 else (statistics.mean(a) - statistics.mean(b)) / pooled


def bootstrap_feature_diff(a: List[float], b: List[float], iterations=3000, seed=36001) -> dict:
    if not a or not b:
        return {"n_a": len(a), "n_b": len(b)}
    rng = random.Random(seed)
    ds = []
    for _ in range(iterations):
        ma = sum(a[rng.randrange(len(a))] for _ in range(len(a))) / len(a)
        mb = sum(b[rng.randrange(len(b))] for _ in range(len(b))) / len(b)
        ds.append(ma - mb)
    ds.sort()
    def q(p):
        return ds[min(len(ds) - 1, max(0, int(round((len(ds) - 1) * p))))]
    return {
        "n_a": len(a), "n_b": len(b),
        "mean_a": statistics.mean(a), "median_a": statistics.median(a),
        "mean_b": statistics.mean(b), "median_b": statistics.median(b),
        "observed_mean_diff": statistics.mean(a) - statistics.mean(b),
        "smd": standardized_mean_diff(a, b),
        "p2_5": q(0.025), "p50": q(0.50), "p97_5": q(0.975),
        "iterations": iterations,
    }


def feature_comparison(group_a: List[dict], group_b: List[dict], seed_offset=0) -> dict:
    out = {}
    for idx, feat in enumerate(FEATURES):
        out[feat] = bootstrap_feature_diff(values(group_a, feat), values(group_b, feat), seed=36001 + seed_offset + idx)
    return out


def quantile_bins(rows: List[dict], feature: str) -> List[dict]:
    xs = values(rows, feature)
    if len(xs) < 20:
        return []
    cuts = [percentile(xs, p) for p in (0, 0.25, 0.50, 0.75, 1.0)]
    unique = [cuts[0]]
    for x in cuts[1:]:
        if x is not None and x > unique[-1]:
            unique.append(x)
    if len(unique) < 3:
        return []
    bins = []
    for idx in range(len(unique) - 1):
        lo, hi = unique[idx], unique[idx + 1]
        def inside(r):
            x = f(r.get(feature))
            if x is None:
                return False
            return lo <= x <= hi if idx == len(unique) - 2 else lo <= x < hi
        subset = [r for r in rows if inside(r)]
        bins.append({
            "lo": lo, "hi": hi, "overall": trade_metrics(subset),
            "by_year": {str(y): trade_metrics([r for r in subset if i(r.get("year")) == y]) for y in (2024, 2025, 2026)},
        })
    return bins


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--trades", default="backtest_results/structure_v3_5/candidate_trades_v35.csv")
    ap.add_argument("--v32-summary", default="backtest_results/structure_v3_2/summary_v32.json")
    ap.add_argument("--output-dir", default="backtest_results/structure_v3_6")
    ap.add_argument("--lookback-days", type=int, default=14)
    args = ap.parse_args()

    outdir = Path(args.output_dir)
    outdir.mkdir(parents=True, exist_ok=True)
    with open(args.trades, newline="", encoding="utf-8") as fh:
        trades = list(csv.DictReader(fh))
    if not trades:
        raise SystemExit("No v3.5 frozen trade rows found")
    for r in trades:
        r["entry_t"] = i(r.get("entry_t"))
        r["net_r"] = f(r.get("net_r"), 0.0)
        r["year"] = i(r.get("year"))
    trades.sort(key=lambda r: r["entry_t"])

    v32 = json.loads(Path(args.v32_summary).read_text(encoding="utf-8"))
    universe = v32["meta"]["universe"]
    start = min(r["entry_t"] for r in trades) - 32 * DAY_MS
    end = max(r["entry_t"] for r in trades)
    sess = requests.Session()
    sess.headers.update({"User-Agent": "structure-v3.6-regime-autopsy"})

    series_by_symbol: Dict[str, Series] = {}
    pump_events, breakout_events, errors = [], [], []
    for n, meta in enumerate(universe, 1):
        sym = meta["symbol"] if isinstance(meta, dict) else str(meta)
        onboard = int(meta.get("onboard_date", 0)) if isinstance(meta, dict) else 0
        try:
            bars = fetch_1h(sess, sym, max(start, onboard or start), end)
            if bars:
                series_by_symbol[sym] = Series(bars)
                pe = detect_pumps(sym, bars)
                be = detect_breakouts(sym, bars)
                pump_events.extend(pe)
                breakout_events.extend(be)
                print(f"[{n}/{len(universe)}] {sym}: bars={len(bars)} pumps={len(pe)} breakouts={len(be)}", flush=True)
        except Exception as exc:
            errors.append({"symbol": sym, "error": repr(exc)})
            print(f"ERROR {sym}: {exc!r}", flush=True)
    pump_events.sort(key=lambda e: e["resolution_t"])
    breakout_events.sort(key=lambda e: e["resolution_t"])

    enriched = []
    for num, tr in enumerate(trades, 1):
        et = tr["entry_t"]
        lo = et - args.lookback_days * DAY_MS
        pe = [e for e in pump_events if lo <= e["resolution_t"] < et]
        be = [e for e in breakout_events if lo <= e["resolution_t"] < et]
        row = dict(tr)
        row.update(cross_section_context(series_by_symbol, et))
        row.update(event_concentration(pe))
        row.update(breakout_context(be))
        enriched.append(row)
        if num % 50 == 0:
            print(f"context {num}/{len(trades)}", flush=True)

    g2024 = [r for r in enriched if r["year"] == 2024]
    g2526 = [r for r in enriched if r["year"] in (2025, 2026)]
    g2024_loss = [r for r in g2024 if r["net_r"] <= 0]
    g2024_win = [r for r in g2024 if r["net_r"] > 0]
    g2526_loss = [r for r in g2526 if r["net_r"] <= 0]
    g2526_win = [r for r in g2526 if r["net_r"] > 0]

    comparisons = {
        "2024_vs_2025_2026": feature_comparison(g2024, g2526, 0),
        "2024_losers_vs_2025_2026_winners": feature_comparison(g2024_loss, g2526_win, 100),
        "2024_winners_vs_2024_losers": feature_comparison(g2024_win, g2024_loss, 200),
        "2025_2026_winners_vs_losers": feature_comparison(g2526_win, g2526_loss, 300),
    }

    ranking = []
    for feat, stats in comparisons["2024_vs_2025_2026"].items():
        smd = stats.get("smd")
        if smd is not None:
            ranking.append({
                "feature": feat, "abs_smd": abs(smd),
                "smd_2024_minus_2025_2026": smd,
                "mean_diff": stats.get("observed_mean_diff"),
                "bootstrap_ci": [stats.get("p2_5"), stats.get("p97_5")],
            })
    ranking.sort(key=lambda x: x["abs_smd"], reverse=True)

    summary = {
        "meta": {
            "generated_at_utc": datetime.now(timezone.utc).isoformat(),
            "source_rows": args.trades, "frozen_trade_count": len(enriched),
            "universe_count": len(universe), "loaded_series_count": len(series_by_symbol),
            "errors": errors, "research_only": True,
            "causal_rule": "only fully closed 1h bars and resolved events strictly before trade entry are used",
            "funding_oi_exclusion": "historical OI is not sufficiently available for the full 2023-2026 sample; derivatives features are excluded rather than mixed across partial eras",
            "survivorship_warning": "inherits current-universe survivorship bias from v3.2; delisted historical contracts remain absent",
            "no_promotion_rule": "no v3.6 feature or threshold can be promoted directly; any candidate must be frozen in v3.7 and tested on untouched/forward data",
        },
        "trade_groups": {
            "all": trade_metrics(enriched), "2024_all": trade_metrics(g2024),
            "2025_2026_all": trade_metrics(g2526), "2024_winners": trade_metrics(g2024_win),
            "2024_losers": trade_metrics(g2024_loss), "2025_2026_winners": trade_metrics(g2526_win),
            "2025_2026_losers": trade_metrics(g2526_loss),
        },
        "comparisons": comparisons,
        "ranked_2024_vs_2025_2026": ranking,
        "feature_quartiles": {feat: quantile_bins(enriched, feat) for feat in FEATURES},
    }

    keys = list(enriched[0].keys())
    with (outdir / "candidate_trades_autopsy.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=keys)
        w.writeheader()
        w.writerows(enriched)
    (outdir / "summary_v36.json").write_text(json.dumps(summary, indent=2, sort_keys=True), encoding="utf-8")

    lines = [
        "# v3.6 2024 Regime Autopsy", "",
        "Research-only. Exact frozen trade rows; no Entry/SL/TP/allocation tuning.", "",
        "## Trade groups", "", "```json", json.dumps(summary["trade_groups"], indent=2, sort_keys=True), "```", "",
        "## Largest 2024 vs 2025-2026 context differences", "",
        "| Rank | Feature | abs(SMD) | SMD 2024-2526 | mean diff | bootstrap 95% CI |",
        "|---:|---|---:|---:|---:|---|",
    ]
    for idx, item in enumerate(ranking[:12], 1):
        ci = item["bootstrap_ci"]
        lines.append(f"| {idx} | {item['feature']} | {item['abs_smd']:.3f} | {item['smd_2024_minus_2025_2026']:.3f} | {item['mean_diff']:.6f} | [{ci[0]:.6f}, {ci[1]:.6f}] |")
    lines += [
        "", "## Interpretation rules", "",
        "- Large effect size is descriptive evidence, not a trading gate.",
        "- Outcome-selected comparisons are diagnostic only and especially prone to overfit.",
        "- A useful candidate should also show coherent quartile behavior across 2024, 2025 and 2026.",
        "- Funding/OI were excluded because full-history availability is insufficient.",
        "- Current-universe survivorship bias remains.",
        "- Any candidate feature set must be frozen separately before untouched/forward validation.", "",
    ]
    (outdir / "REPORT_v36.md").write_text("\n".join(lines), encoding="utf-8")
    print(json.dumps(summary, indent=2, sort_keys=True), flush=True)


if __name__ == "__main__":
    main()
