#!/usr/bin/env python3
"""Strategy 2 HTF Structure + Fibonacci research v1.

Research only. No order placement.

Strategy registry slot:
- 2A: HTF trend pullback continuation (LONG)
- 2B: bottom-bounce LONG after daily support sweep/reclaim

Design is intentionally small and pre-specified. This is not a parameter sweep.
All higher-timeframe structure uses only completed daily bars and confirmed pivots.
Entry is always the next 1h open after a completed 1h confirmation bar.

Data: official Binance Vision USD-M monthly 1h kline archives.
Daily bars are aggregated from completed UTC 1h bars.
"""
from __future__ import annotations

import csv
import io
import json
import math
import statistics
import time
import zipfile
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

import requests

BASE = "https://data.binance.vision/data/futures/um/monthly/klines"
CACHE = Path(".research_cache/strategy2_htf_fib_v1")
OUTDIR = Path("backtest_results/strategy2_htf_fib_v1")
HOUR_MS = 60 * 60 * 1000
DAY_MS = 24 * HOUR_MS
COST_RATE = 0.001

START = datetime(2022, 1, 1, tzinfo=timezone.utc)
DISC_END = datetime(2024, 7, 1, tzinfo=timezone.utc)
VAL_END = datetime(2025, 7, 1, tzinfo=timezone.utc)
END = datetime(2026, 9, 1, tzinfo=timezone.utc)

# Fixed, long-lived liquid basket chosen before results.
SYMBOLS = (
    "BTCUSDT", "ETHUSDT", "BNBUSDT", "SOLUSDT", "XRPUSDT", "DOGEUSDT",
    "ADAUSDT", "LINKUSDT", "AVAXUSDT", "LTCUSDT", "DOTUSDT", "BCHUSDT",
    "ATOMUSDT", "UNIUSDT", "FILUSDT", "ETCUSDT", "XLMUSDT", "AAVEUSDT",
    "NEARUSDT", "TRXUSDT",
)

RRS = (1.5, 2.0, 3.0)
SETUPS = (
    "2A_TREND_PULLBACK_NOFIB",
    "2A_FIB_50_618",
    "2A_FIB_618_786",
    "2A_FIB_50_786",
    "2B_SUPPORT_SWEEP",
    "2B_SUPPORT_SWEEP_FIB_786_886",
)


@dataclass
class Bar:
    t: int
    o: float
    h: float
    l: float
    c: float
    qv: float


@dataclass
class DayBar:
    t: int
    o: float
    h: float
    l: float
    c: float
    qv: float


@dataclass
class Case:
    symbol: str
    setup: str
    touch_i: int
    signal_i: int
    entry_i: int
    entry_t: int
    entry: float
    stop: float
    risk_pct: float
    anchor_low: float
    anchor_high: float
    support: Optional[float]
    fib_depth: Optional[float]


def dt_to_ms(dt: datetime) -> int:
    return int(dt.timestamp() * 1000)


def months(start: datetime, end: datetime) -> Iterable[Tuple[int, int]]:
    y, m = start.year, start.month
    while (y, m) < (end.year, end.month):
        yield y, m
        if m == 12:
            y, m = y + 1, 1
        else:
            m += 1


def get_bytes(url: str, retries: int = 5) -> Optional[bytes]:
    rel = url.replace("https://data.binance.vision/", "")
    p = CACHE / rel
    missing = p.with_suffix(p.suffix + ".missing")
    if p.exists():
        return p.read_bytes()
    if missing.exists():
        return None
    p.parent.mkdir(parents=True, exist_ok=True)
    for attempt in range(retries):
        try:
            r = requests.get(url, timeout=30, headers={"User-Agent": "strategy2-htf-fib-v1"})
            if r.status_code == 200:
                p.write_bytes(r.content)
                return r.content
            if r.status_code == 404:
                missing.write_text("404\n", encoding="utf-8")
                return None
            if r.status_code in (418, 429) or r.status_code >= 500:
                time.sleep(min(12, 1.5 * (2 ** attempt)))
                continue
            missing.write_text(f"HTTP {r.status_code}\n", encoding="utf-8")
            return None
        except requests.RequestException:
            if attempt == retries - 1:
                return None
            time.sleep(min(10, 1.5 * (2 ** attempt)))
    return None


def unzip_rows(data: bytes) -> List[List[str]]:
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        names = [n for n in zf.namelist() if n.lower().endswith(".csv")]
        if not names:
            return []
        text = zf.read(names[0]).decode("utf-8-sig", errors="replace")
    return list(csv.reader(io.StringIO(text)))


def load_1h(symbol: str) -> List[Bar]:
    jobs = []
    for y, m in months(START, END):
        stamp = f"{y:04d}-{m:02d}"
        url = f"{BASE}/{symbol}/1h/{symbol}-1h-{stamp}.zip"
        jobs.append((stamp, url))
    out: Dict[int, Bar] = {}
    with ThreadPoolExecutor(max_workers=10) as ex:
        futs = {ex.submit(get_bytes, url): stamp for stamp, url in jobs}
        for fut in as_completed(futs):
            data = fut.result()
            if not data:
                continue
            for row in unzip_rows(data):
                if len(row) < 8:
                    continue
                try:
                    t = int(float(row[0]))
                    b = Bar(t, float(row[1]), float(row[2]), float(row[3]), float(row[4]), float(row[7]))
                except Exception:
                    continue
                if dt_to_ms(START) <= t < dt_to_ms(END):
                    out[t] = b
    return [out[t] for t in sorted(out)]


def aggregate_days(bars: List[Bar]) -> List[DayBar]:
    groups: Dict[int, List[Bar]] = defaultdict(list)
    for b in bars:
        day_t = (b.t // DAY_MS) * DAY_MS
        groups[day_t].append(b)
    out = []
    for t in sorted(groups):
        xs = sorted(groups[t], key=lambda x: x.t)
        if len(xs) != 24:
            continue
        out.append(DayBar(t, xs[0].o, max(x.h for x in xs), min(x.l for x in xs), xs[-1].c, sum(x.qv for x in xs)))
    return out


def ema(vals: List[float], n: int) -> List[Optional[float]]:
    out: List[Optional[float]] = [None] * len(vals)
    if len(vals) < n:
        return out
    seed = sum(vals[:n]) / n
    out[n - 1] = seed
    a = 2.0 / (n + 1.0)
    prev = seed
    for i in range(n, len(vals)):
        prev = a * vals[i] + (1 - a) * prev
        out[i] = prev
    return out


def atr_days(days_: List[DayBar], n: int = 14) -> List[Optional[float]]:
    trs = []
    out: List[Optional[float]] = [None] * len(days_)
    for i, b in enumerate(days_):
        prev = days_[i - 1].c if i else b.c
        trs.append(max(b.h - b.l, abs(b.h - prev), abs(b.l - prev)))
        if i >= n - 1:
            out[i] = sum(trs[i - n + 1:i + 1]) / n
    return out


def atr_hours(bars: List[Bar], n: int = 14) -> List[Optional[float]]:
    trs = []
    out: List[Optional[float]] = [None] * len(bars)
    for i, b in enumerate(bars):
        prev = bars[i - 1].c if i else b.c
        trs.append(max(b.h - b.l, abs(b.h - prev), abs(b.l - prev)))
        if i >= n - 1:
            out[i] = sum(trs[i - n + 1:i + 1]) / n
    return out


def pivots(days_: List[DayBar], l: int = 2, r: int = 2) -> Tuple[List[bool], List[bool]]:
    ph = [False] * len(days_)
    pl = [False] * len(days_)
    for i in range(l, len(days_) - r):
        h, lo = days_[i].h, days_[i].l
        ph[i] = all(h > days_[j].h for j in range(i - l, i)) and all(h >= days_[j].h for j in range(i + 1, i + r + 1))
        pl[i] = all(lo < days_[j].l for j in range(i - l, i)) and all(lo <= days_[j].l for j in range(i + 1, i + r + 1))
    return ph, pl


def day_index_before(days_: List[DayBar], t: int) -> Optional[int]:
    cur_day = (t // DAY_MS) * DAY_MS
    lo, hi = 0, len(days_)
    while lo < hi:
        mid = (lo + hi) // 2
        if days_[mid].t < cur_day:
            lo = mid + 1
        else:
            hi = mid
    return lo - 1 if lo > 0 else None


def confirmed_pivot_indices(flags: List[bool], known_day_i: int, r: int = 2) -> List[int]:
    return [p for p in range(2, min(len(flags) - 2, known_day_i - r + 1)) if flags[p]]


def latest_impulse(days_: List[DayBar], ph: List[bool], pl: List[bool], known_i: int, atrd: List[Optional[float]]) -> Optional[Tuple[int, int]]:
    highs = confirmed_pivot_indices(ph, known_i)
    lows = confirmed_pivot_indices(pl, known_i)
    for h in reversed(highs):
        prior_lows = [x for x in lows if x < h]
        if not prior_lows:
            continue
        l = prior_lows[-1]
        a = atrd[h]
        if a and days_[h].h - days_[l].l >= 2.0 * a and h - l <= 90:
            return l, h
    return None


def latest_support(days_: List[DayBar], pl: List[bool], known_i: int) -> Optional[int]:
    lows = confirmed_pivot_indices(pl, known_i)
    lows = [x for x in lows if known_i - x <= 90]
    return lows[-1] if lows else None


def fib_depth(low: float, high: float, price: float) -> Optional[float]:
    rng = high - low
    return (high - price) / rng if rng > 0 else None


def bullish_bos3(bars: List[Bar], i: int) -> bool:
    return i >= 3 and bars[i].c > max(x.h for x in bars[i - 3:i])


def simulate(case: Case, bars: List[Bar], rr: float, cost_rate: float = COST_RATE) -> dict:
    risk = case.entry - case.stop
    target = case.entry + rr * risk
    gross = None
    outcome = "TIME"
    last = case.entry
    for k in range(case.entry_i, min(len(bars), case.entry_i + 120)):
        b = bars[k]
        last = b.c
        if b.l <= case.stop:
            gross, outcome = -1.0, "SL"
            break
        if b.h >= target:
            gross, outcome = rr, "TP"
            break
    if gross is None:
        gross = max(-1.0, min(rr, (last - case.entry) / risk))
    net = gross - cost_rate * case.entry / risk
    return {
        "symbol": case.symbol, "setup": case.setup, "entry_t": case.entry_t,
        "entry": case.entry, "stop": case.stop, "risk_pct": case.risk_pct,
        "rr": rr, "gross_r": gross, "net_r": net, "outcome": outcome,
        "anchor_low": case.anchor_low, "anchor_high": case.anchor_high,
        "support": case.support, "fib_depth": case.fib_depth,
    }


def detect_cases(symbol: str, bars: List[Bar]) -> List[Case]:
    if len(bars) < 24 * 120:
        return []
    days_ = aggregate_days(bars)
    if len(days_) < 100:
        return []
    closes = [x.c for x in days_]
    e20, e50 = ema(closes, 20), ema(closes, 50)
    atrd = atr_days(days_)
    atrh = atr_hours(bars)
    ph, pl = pivots(days_)

    cases: List[Case] = []
    cooldown: Dict[str, int] = {s: -999999 for s in SETUPS}
    active_anchor: Dict[str, Tuple[int, int]] = {}

    for i in range(24 * 60, len(bars) - 130):
        if bars[i].t < dt_to_ms(START) or bars[i].t >= dt_to_ms(END):
            continue
        di = day_index_before(days_, bars[i].t)
        if di is None or di < 60 or e20[di] is None or e50[di] is None or atrd[di] is None:
            continue
        if i - 5 < 0 or atrh[i] is None:
            continue

        impulse = latest_impulse(days_, ph, pl, di, atrd)
        if impulse:
            li, hi = impulse
            low, high = days_[li].l, days_[hi].h
            rng = high - low
            trend = bool(
                days_[di].c > e20[di] > e50[di]
                and di >= 5 and e20[di - 5] is not None and e20[di] > e20[di - 5]
                and days_[di].c > low
            )
            if trend and rng > 0 and high > low:
                drawdown = (high - bars[i].l) / high if high > 0 else 0.0
                depth = fib_depth(low, high, bars[i].l)
                variants = []
                if drawdown >= 0.03 and bars[i].l > low:
                    variants.append("2A_TREND_PULLBACK_NOFIB")
                if depth is not None and 0.50 <= depth <= 0.618:
                    variants.append("2A_FIB_50_618")
                if depth is not None and 0.618 < depth <= 0.786:
                    variants.append("2A_FIB_618_786")
                if depth is not None and 0.50 <= depth <= 0.786:
                    variants.append("2A_FIB_50_786")

                for setup in variants:
                    if i - cooldown[setup] < 48:
                        continue
                    anchor_key = (li, hi)
                    if active_anchor.get(setup) == anchor_key and i - cooldown[setup] < 24 * 14:
                        continue
                    signal = None
                    for j in range(i, min(i + 25, len(bars) - 121)):
                        if bars[j].l <= low:
                            break
                        if bullish_bos3(bars, j):
                            signal = j
                            break
                    if signal is None:
                        continue
                    entry_i = signal + 1
                    entry = bars[entry_i].o
                    local_low = min(x.l for x in bars[i:signal + 1])
                    a = atrh[signal] or atrh[i]
                    if not a:
                        continue
                    stop = local_low - max(0.25 * a, 0.0015 * entry)
                    risk = entry - stop
                    if risk <= 0 or entry <= 0:
                        continue
                    rp = risk / entry
                    if not (0.005 <= rp <= 0.08):
                        continue
                    cases.append(Case(symbol, setup, i, signal, entry_i, bars[entry_i].t,
                                      entry, stop, rp, low, high, None, depth))
                    cooldown[setup] = i
                    active_anchor[setup] = anchor_key

        si = latest_support(days_, pl, di)
        if si is not None and atrd[di] is not None:
            support = days_[si].l
            high90 = max(x.h for x in days_[max(0, di - 89):di + 1])
            depressed = days_[di].c < e50[di] and high90 > 0 and (high90 - days_[di].c) / high90 >= 0.20
            if depressed and bars[i].l < support and bars[i].c > support:
                sweep_depth = (support - bars[i].l) / support if support > 0 else 99
                if sweep_depth <= 0.05:
                    base_variants = ["2B_SUPPORT_SWEEP"]
                    imp = latest_impulse(days_, ph, pl, di, atrd)
                    deep_fib_ok = False
                    depth = None
                    alow = support
                    ahigh = high90
                    if imp:
                        li, hi = imp
                        alow, ahigh = days_[li].l, days_[hi].h
                        depth = fib_depth(alow, ahigh, support)
                        deep_fib_ok = depth is not None and 0.786 <= depth <= 0.886
                    if deep_fib_ok:
                        base_variants.append("2B_SUPPORT_SWEEP_FIB_786_886")
                    for setup in base_variants:
                        if i - cooldown[setup] < 72:
                            continue
                        signal = None
                        for j in range(i, min(i + 13, len(bars) - 121)):
                            if bars[j].c < support:
                                continue
                            if bullish_bos3(bars, j):
                                signal = j
                                break
                        if signal is None:
                            continue
                        entry_i = signal + 1
                        entry = bars[entry_i].o
                        low_sweep = min(x.l for x in bars[i:signal + 1])
                        a = atrh[signal] or atrh[i]
                        if not a:
                            continue
                        stop = low_sweep - max(0.25 * a, 0.0015 * entry)
                        risk = entry - stop
                        if risk <= 0 or entry <= 0:
                            continue
                        rp = risk / entry
                        if not (0.005 <= rp <= 0.08):
                            continue
                        cases.append(Case(symbol, setup, i, signal, entry_i, bars[entry_i].t,
                                          entry, stop, rp, alow, ahigh, support, depth))
                        cooldown[setup] = i
    return cases


def metric_rows(rows: List[dict]) -> dict:
    if not rows:
        return {"trades": 0, "win_rate": None, "avg_r": None, "median_r": None,
                "pf": None, "sum_r": 0.0, "max_dd_r": 0.0, "max_losing_streak": 0}
    xs = sorted(rows, key=lambda r: r["entry_t"])
    rs = [float(r["net_r"]) for r in xs]
    gains = sum(x for x in rs if x > 0)
    losses = -sum(x for x in rs if x < 0)
    eq = peak = dd = 0.0
    streak = best = 0
    for x in rs:
        eq += x
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
        if x <= 0:
            streak += 1
            best = max(best, streak)
        else:
            streak = 0
    return {
        "trades": len(rs), "win_rate": sum(x > 0 for x in rs) / len(rs),
        "avg_r": sum(rs) / len(rs), "median_r": statistics.median(rs),
        "pf": gains / losses if losses > 0 else None, "sum_r": sum(rs),
        "max_dd_r": dd, "max_losing_streak": best,
    }


def segment(t: int) -> str:
    if t < dt_to_ms(DISC_END):
        return "discovery"
    if t < dt_to_ms(VAL_END):
        return "validation"
    return "final_holdout"


def by_year(rows: List[dict]) -> dict:
    out = {}
    for y in sorted({datetime.fromtimestamp(r["entry_t"] / 1000, tz=timezone.utc).year for r in rows}):
        xs = [r for r in rows if datetime.fromtimestamp(r["entry_t"] / 1000, tz=timezone.utc).year == y]
        out[str(y)] = metric_rows(xs)
    return out


def main() -> int:
    OUTDIR.mkdir(parents=True, exist_ok=True)
    all_rows: List[dict] = []
    coverage = {}
    errors = []

    for n, sym in enumerate(SYMBOLS, 1):
        try:
            print(f"[{n}/{len(SYMBOLS)}] {sym} loading", flush=True)
            bars = load_1h(sym)
            days_ = aggregate_days(bars)
            cases = detect_cases(sym, bars)
            coverage[sym] = {"bars_1h": len(bars), "daily_bars": len(days_), "cases": len(cases)}
            print(f"{sym}: 1h={len(bars)} days={len(days_)} cases={len(cases)}", flush=True)
            for c in cases:
                for rr in RRS:
                    r = simulate(c, bars, rr)
                    r["segment"] = segment(r["entry_t"])
                    all_rows.append(r)
        except Exception as exc:
            errors.append({"symbol": sym, "error": repr(exc)})
            print(f"ERROR {sym}: {exc!r}", flush=True)

    report = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "research_only": True,
        "order_placement": False,
        "fixed_universe": list(SYMBOLS),
        "window": {"start": START.isoformat(), "discovery_end": DISC_END.isoformat(),
                   "validation_end": VAL_END.isoformat(), "end": END.isoformat()},
        "cost_rate": COST_RATE,
        "coverage": coverage,
        "errors": errors,
        "design_notes": [
            "All HTF state uses only completed UTC daily bars.",
            "Daily pivots use L2/R2 and become usable only after the right-side confirmation days complete.",
            "Entry is next 1h open after a completed 1h bullish BOS3 confirmation.",
            "2A compares no-Fib pullback against pre-specified Fib zones to test incremental Fib value.",
            "2B compares support sweep/reclaim with and without deep 0.786-0.886 Fib confluence.",
            "No setup is selected using validation or final holdout.",
        ],
        "setups": {},
        "robust_shortlist": [],
    }

    for setup in SETUPS:
        report["setups"][setup] = {}
        for rr in RRS:
            xs = [r for r in all_rows if r["setup"] == setup and abs(r["rr"] - rr) < 1e-9]
            segs = {s: metric_rows([r for r in xs if r["segment"] == s])
                    for s in ("discovery", "validation", "final_holdout")}
            full = metric_rows(xs)
            obj = {"rr": rr, "full": full, "segments": segs, "by_year": by_year(xs)}
            report["setups"][setup][str(rr)] = obj
            d, v, h = segs["discovery"], segs["validation"], segs["final_holdout"]
            if (d["trades"] >= 20 and v["trades"] >= 15 and h["trades"] >= 15
                    and (d["avg_r"] or -99) > 0 and (v["avg_r"] or -99) > 0 and (h["avg_r"] or -99) > 0
                    and (v["pf"] or 0) >= 1.05 and (h["pf"] or 0) >= 1.05):
                report["robust_shortlist"].append({"setup": setup, "rr": rr, "segments": segs, "full": full})

    comparisons = {}
    for rr in RRS:
        k = str(rr)
        comparisons[k] = {
            "2A_no_fib": report["setups"]["2A_TREND_PULLBACK_NOFIB"][k]["segments"],
            "2A_50_618": report["setups"]["2A_FIB_50_618"][k]["segments"],
            "2A_618_786": report["setups"]["2A_FIB_618_786"][k]["segments"],
            "2A_50_786": report["setups"]["2A_FIB_50_786"][k]["segments"],
            "2B_no_fib": report["setups"]["2B_SUPPORT_SWEEP"][k]["segments"],
            "2B_deep_fib": report["setups"]["2B_SUPPORT_SWEEP_FIB_786_886"][k]["segments"],
        }
    report["fib_incremental_comparison"] = comparisons

    (OUTDIR / "summary.json").write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    (OUTDIR / "rows.json").write_text(json.dumps(all_rows, indent=2), encoding="utf-8")

    compact = {
        "errors": errors,
        "total_simulated_rows": len(all_rows),
        "robust_shortlist_n": len(report["robust_shortlist"]),
        "setups": {
            s: {r: {
                "discovery": report["setups"][s][r]["segments"]["discovery"],
                "validation": report["setups"][s][r]["segments"]["validation"],
                "final_holdout": report["setups"][s][r]["segments"]["final_holdout"],
            } for r in report["setups"][s]}
            for s in SETUPS
        },
    }
    print(json.dumps(compact, indent=2, sort_keys=True), flush=True)
    return 0 if not errors else 2


if __name__ == "__main__":
    raise SystemExit(main())
