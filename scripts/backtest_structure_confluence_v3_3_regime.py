#!/usr/bin/env python3
"""Structure Confluence v3.3 regime research.

Research only. No order path and no entry/stop/target retuning.

Input is the already-frozen v3.2 Candidate A trade list. This script asks only:
which causal, entry-time market regimes are associated with stronger/weaker SHORT-after-pump expectancy?

All regime features use BTCUSDT/ETHUSDT 15m bars strictly BEFORE each trade entry.
No future candle is used. Thresholds below are pre-specified, not optimized by this run.

This run is exploratory: no regime gate may be promoted to production from these same
results. Any promising gate must be frozen and validated separately.

Known limitations:
- v3.2 universe still has survivorship bias (today's listed/liquid contracts).
- Regime layer here is price-only BTC/ETH context; historical broad-market breadth,
  funding and OI are not assumed available over the full ~3y horizon.
"""
from __future__ import annotations

import argparse, bisect, csv, json, math, random, statistics
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

import requests

from backtest_structure_confluence_v2 import DAY_MS, Bar, fetch_15m


def metric_rows(rows: List[dict]) -> dict:
    if not rows:
        return {"trades": 0}
    rs = [float(x["net_r"]) for x in rows]
    wins = [r for r in rs if r > 0]
    losses = [r for r in rs if r <= 0]
    eq = peak = dd = 0.0
    streak = max_streak = 0
    for r in rs:
        eq += r
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
        if r <= 0:
            streak += 1
            max_streak = max(max_streak, streak)
        else:
            streak = 0
    gp, gl = sum(wins), abs(sum(losses))
    return {
        "trades": len(rs),
        "win_rate": len(wins) / len(rs),
        "avg_r": statistics.mean(rs),
        "median_r": statistics.median(rs),
        "sum_r": sum(rs),
        "pf": gp / gl if gl else None,
        "max_dd_r": dd,
        "max_losing_streak": max_streak,
    }


def bootstrap_diff(a: List[float], b: List[float], iterations=5000, seed=33026) -> dict:
    if not a or not b:
        return {"n_a": len(a), "n_b": len(b)}
    rng = random.Random(seed)
    diffs = []
    for _ in range(iterations):
        ma = sum(a[rng.randrange(len(a))] for _ in range(len(a))) / len(a)
        mb = sum(b[rng.randrange(len(b))] for _ in range(len(b))) / len(b)
        diffs.append(ma - mb)
    diffs.sort()
    def q(p):
        return diffs[min(len(diffs)-1, max(0, int(round((len(diffs)-1)*p))))]
    return {
        "n_a": len(a), "n_b": len(b), "iterations": iterations,
        "observed_diff": statistics.mean(a) - statistics.mean(b),
        "p2_5": q(.025), "p50": q(.50), "p97_5": q(.975),
    }


def ret(close_now: float, close_then: float) -> Optional[float]:
    if close_then <= 0:
        return None
    return close_now / close_then - 1.0


def pct_bin(x: Optional[float], lo: float, hi: float, names=("down", "flat", "up")) -> str:
    if x is None:
        return "missing"
    if x < lo:
        return names[0]
    if x > hi:
        return names[2]
    return names[1]


def range_bin(x: Optional[float]) -> str:
    if x is None:
        return "missing"
    if x < .10:
        return "low_lt10pct"
    if x > .20:
        return "high_gt20pct"
    return "mid_10_20pct"


def dd_bin(x: Optional[float]) -> str:
    if x is None:
        return "missing"
    if x > -.05:
        return "shallow_lt5pct"
    if x < -.15:
        return "deep_gt15pct"
    return "medium_5_15pct"


def completed_daily_closes(bars: List[Bar], upto_i: int) -> List[float]:
    out = []
    for i in range(0, upto_i + 1):
        dt = datetime.fromtimestamp(bars[i].t / 1000, tz=timezone.utc)
        if dt.hour == 23 and dt.minute == 45:
            out.append(bars[i].c)
    return out


def features_at(entry_t: int, btc: List[Bar], eth: List[Bar], btc_times: List[int], eth_times: List[int]) -> Optional[dict]:
    # Last completed 15m candle strictly before trade entry.
    bi = bisect.bisect_left(btc_times, entry_t) - 1
    ei = bisect.bisect_left(eth_times, entry_t) - 1
    if bi < 3000 or ei < 700:
        return None
    bc = btc[bi].c
    ec = eth[ei].c
    btc24 = ret(bc, btc[bi-96].c)
    btc7 = ret(bc, btc[bi-672].c)
    btc30 = ret(bc, btc[bi-2880].c)
    eth7 = ret(ec, eth[ei-672].c)
    eth_rel7 = ((1 + eth7) / (1 + btc7) - 1) if eth7 is not None and btc7 is not None and btc7 > -1 else None
    w7 = btc[bi-671:bi+1]
    w30 = btc[bi-2879:bi+1]
    range7 = max(x.h for x in w7) / min(x.l for x in w7) - 1
    high30 = max(x.h for x in w30)
    dd30 = bc / high30 - 1
    daily = completed_daily_closes(btc, bi)
    sma20 = statistics.mean(daily[-20:]) if len(daily) >= 20 else None
    sma50 = statistics.mean(daily[-50:]) if len(daily) >= 50 else None
    if sma20 is None or sma50 is None:
        trend = "missing"
    elif bc > sma20 > sma50:
        trend = "bull"
    elif bc < sma20 < sma50:
        trend = "bear"
    else:
        trend = "mixed"
    return {
        "btc_24h_ret": btc24,
        "btc_7d_ret": btc7,
        "btc_30d_ret": btc30,
        "btc_7d_range": range7,
        "btc_30d_drawdown": dd30,
        "eth_7d_ret": eth7,
        "eth_btc_rel_7d": eth_rel7,
        "btc_trend": trend,
        "btc_24h_bin": pct_bin(btc24, -.03, .03),
        "btc_7d_bin": pct_bin(btc7, -.05, .05),
        "btc_30d_bin": pct_bin(btc30, -.10, .10),
        "btc_7d_range_bin": range_bin(range7),
        "btc_30d_dd_bin": dd_bin(dd30),
        "eth_btc_rel_7d_bin": pct_bin(eth_rel7, -.05, .05, ("underperform", "neutral", "outperform")),
        # Pre-specified exploratory states; not tuned from this run.
        "strong_btc_momentum": bool(trend == "bull" and btc30 is not None and btc30 > .10 and btc7 is not None and btc7 > .05),
        "alt_hot": bool(btc7 is not None and btc7 > .05 and eth_rel7 is not None and eth_rel7 > .05),
        "risk_off": bool((btc30 is not None and btc30 < -.10) or trend == "bear"),
        "high_vol": bool(range7 > .20),
        "deep_drawdown": bool(dd30 < -.15),
    }


def split_metrics(rows: List[dict]) -> dict:
    years = sorted(set(x["year"] for x in rows))
    return {
        "full": metric_rows(rows),
        "older_history": metric_rows([x for x in rows if x.get("segment") == "older_history"]),
        "recent_365d": metric_rows([x for x in rows if x.get("segment") == "recent_365d"]),
        "by_year": {y: metric_rows([x for x in rows if x["year"] == y]) for y in years},
    }


def summarize_factor(rows: List[dict], field: str) -> dict:
    vals = sorted(set(str(x.get(field, "missing")) for x in rows))
    return {v: split_metrics([x for x in rows if str(x.get(field, "missing")) == v]) for v in vals}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default="backtest_results/structure_v3_2/candidate_trades.csv")
    ap.add_argument("--output-dir", default="backtest_results/structure_v3_3")
    ap.add_argument("--lookback-buffer-days", type=int, default=70)
    args = ap.parse_args()

    out = Path(args.output_dir)
    out.mkdir(parents=True, exist_ok=True)
    rows = []
    with open(args.input, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            r["entry_t"] = int(float(r["entry_t"]))
            r["net_r"] = float(r["net_r"])
            r["year"] = str(r.get("year") or datetime.fromtimestamp(r["entry_t"]/1000, tz=timezone.utc).year)
            rows.append(r)
    rows.sort(key=lambda x: x["entry_t"])
    if not rows:
        raise SystemExit("No frozen v3.2 candidate trades found")

    start = rows[0]["entry_t"] - args.lookback_buffer_days * DAY_MS
    end = rows[-1]["entry_t"] + DAY_MS
    sess = requests.Session()
    sess.headers.update({"User-Agent": "structure-v3.3-regime-research"})
    btc = fetch_15m(sess, "BTCUSDT", start, end)
    eth = fetch_15m(sess, "ETHUSDT", start, end)
    bt = [b.t for b in btc]
    et = [b.t for b in eth]

    enriched = []
    missing = 0
    for r in rows:
        feat = features_at(r["entry_t"], btc, eth, bt, et)
        if feat is None:
            missing += 1
            continue
        x = dict(r)
        x.update(feat)
        enriched.append(x)

    factors = [
        "btc_trend", "btc_24h_bin", "btc_7d_bin", "btc_30d_bin",
        "btc_7d_range_bin", "btc_30d_dd_bin", "eth_btc_rel_7d_bin",
        "strong_btc_momentum", "alt_hot", "risk_off", "high_vol", "deep_drawdown",
    ]
    summary = {
        "meta": {
            "input": args.input,
            "generated_at_utc": datetime.now(timezone.utc).isoformat(),
            "frozen_trade_count": len(rows),
            "enriched_trade_count": len(enriched),
            "missing_regime_features": missing,
            "causal_rule": "BTC/ETH features use only completed 15m bars strictly before entry",
            "thresholds_pre_specified": True,
            "exploratory_only": True,
            "promotion_rule": "Any promising regime gate must be frozen and tested in a separate validation run; do not promote from v3.3 alone.",
            "survivorship_warning": "Underlying v3.2 trade universe still uses today's listed/liquid contracts; delisted historical contracts are absent.",
        },
        "baseline": split_metrics(enriched),
        "factors": {f: summarize_factor(enriched, f) for f in factors},
        "gates": {},
    }

    gates = {
        "avoid_strong_btc_momentum": lambda x: not x["strong_btc_momentum"],
        "avoid_alt_hot": lambda x: not x["alt_hot"],
        "avoid_strong_or_alt_hot": lambda x: not (x["strong_btc_momentum"] or x["alt_hot"]),
        "risk_off_only": lambda x: x["risk_off"],
        "not_high_vol": lambda x: not x["high_vol"],
        "not_deep_drawdown": lambda x: not x["deep_drawdown"],
    }
    for name, fn in gates.items():
        kept = [x for x in enriched if fn(x)]
        excluded = [x for x in enriched if not fn(x)]
        summary["gates"][name] = {
            "kept": split_metrics(kept),
            "excluded": split_metrics(excluded),
            "bootstrap_mean_diff_kept_minus_excluded": bootstrap_diff(
                [x["net_r"] for x in kept], [x["net_r"] for x in excluded]
            ),
        }

    if enriched:
        keys = sorted(set().union(*(x.keys() for x in enriched)))
        with (out / "candidate_trades_regime.csv").open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=keys, extrasaction="ignore")
            w.writeheader(); w.writerows(enriched)
    (out / "summary_v33.json").write_text(json.dumps(summary, indent=2, sort_keys=True), encoding="utf-8")

    lines = [
        "# Structure Confluence v3.3 Regime Research", "",
        "Frozen v3.2 trades only. No entry/SL/TP retuning. Regime features are causal and use completed BTC/ETH bars strictly before entry.", "",
        "## Baseline", "", json.dumps(summary["baseline"], indent=2, sort_keys=True), "",
        "## Pre-specified exploratory gates", "",
    ]
    for name, z in summary["gates"].items():
        k = z["kept"]["full"]; e = z["excluded"]["full"]; d = z["bootstrap_mean_diff_kept_minus_excluded"]
        lines += [
            f"### {name}",
            f"- kept: N={k.get('trades',0)}, AvgR={k.get('avg_r')}, PF={k.get('pf')}, DD={k.get('max_dd_r')}",
            f"- excluded: N={e.get('trades',0)}, AvgR={e.get('avg_r')}, PF={e.get('pf')}, DD={e.get('max_dd_r')}",
            f"- bootstrap kept-excluded mean-R diff 95% CI: {d.get('p2_5')} .. {d.get('p97_5')}", "",
        ]
    lines += [
        "## Guardrails", "",
        "- This is exploratory multiple-hypothesis research. Do not promote the best-looking gate from this same run.",
        "- A useful gate should show the same directional effect across multiple calendar-year slices, not only improve the total sample.",
        "- Any candidate gate must be frozen and validated separately before forward paper trading uses it.",
        "- Survivorship bias from the underlying v3.2 universe remains.",
        "- Historical broad alt breadth/funding/OI are intentionally not fabricated where full-horizon data are unavailable.",
    ]
    (out / "REPORT_v33.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
