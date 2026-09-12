#!/usr/bin/env python3
"""Forced-flow / deleveraging reversal research lab v1.

Research only. No order placement.

Goal
----
Test whether large price shocks accompanied by sharp open-interest contraction
contain a causal reversal edge once entry confirmation and crowding context are
included.

Data
----
Official Binance Vision public archives only:
- USD-M 15m klines (monthly)
- USD-M 5m metrics (daily): OI value, long/short ratios, taker ratio
- USD-M funding-rate history (monthly)

The REST open-interest history endpoint only exposes roughly the latest month,
so this lab deliberately uses Binance Vision archives for multi-year history.

Design frozen before results
----------------------------
Universe: fixed liquid perpetual basket, 2024-09-01 through 2026-08-31.
Segments:
- discovery: 2024-09-01..2025-08-31
- validation: 2025-09-01..2026-02-28
- final_holdout: 2026-03-01..2026-08-31

A base event is a 1h price shock >=4% in magnitude with OI-value contraction
>=4% and 1h quote-volume >=1.5x its trailing 24h median. Event features are
known by the event close. Entry searches the next 2h for a causal reversal.

Explored dimensions:
- shock threshold: 4/6/8%
- OI contraction: 4/8/12%
- volume shock: 1.5x / 2.0x
- side: BOTH/LONG(after selloff)/SHORT(after squeeze)
- context: none, funding aligned, crowding aligned, taker extreme, pairwise,
  or all three
- entry: reclaim25, micro_bos3, reclaim_plus_bos, taker_flip_bos
- target: 1.5R / 2R / 3R

Selection is discovery-only. Validation and final_holdout are never used to
rank candidates. Any surviving candidate still requires a separately frozen
replication before execution use.
"""
from __future__ import annotations

import csv
import io
import json
import math
import os
import statistics
import time
import zipfile
from bisect import bisect_right
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

import requests

BASE = "https://data.binance.vision/data/futures/um"
INTERVAL_MS = 15 * 60 * 1000
HOUR_MS = 60 * 60 * 1000
DAY_MS = 24 * HOUR_MS
COST_RATE = 0.001  # round-trip friction convention used by prior research
CACHE = Path(".research_cache/forced_flow_v1")
OUTDIR = Path("backtest_results/forced_flow_edge_v1")

START = datetime(2024, 9, 1, tzinfo=timezone.utc)
DISC_END = datetime(2025, 9, 1, tzinfo=timezone.utc)
VAL_END = datetime(2026, 3, 1, tzinfo=timezone.utc)
END = datetime(2026, 9, 1, tzinfo=timezone.utc)

SYMBOLS = (
    "BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "DOGEUSDT", "BNBUSDT",
    "ADAUSDT", "LINKUSDT", "AVAXUSDT", "SUIUSDT", "1000PEPEUSDT", "ENAUSDT",
)

SHOCKS = (0.04, 0.06, 0.08)
OI_DROPS = (0.04, 0.08, 0.12)
VOL_RATIOS = (1.5, 2.0)
SIDES = ("BOTH", "LONG", "SHORT")
ENTRIES = ("RECLAIM25", "MICRO_BOS3", "RECLAIM_PLUS_BOS", "TAKER_FLIP_BOS")
RRS = (1.5, 2.0, 3.0)
CONTEXT_SETS = (
    "NONE", "FUNDING", "CROWDING", "TAKER",
    "FUNDING_CROWDING", "FUNDING_TAKER", "CROWDING_TAKER", "ALL3",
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
class Metric:
    t: int
    oi_value: float
    global_ls: Optional[float]
    top_ls: Optional[float]
    taker_ratio: Optional[float]


@dataclass
class EventCase:
    symbol: str
    side: str
    event_i: int
    event_t: int
    shock_abs: float
    oi_drop_abs: float
    vol_ratio: float
    funding: Optional[float]
    funding_aligned: bool
    crowding_aligned: bool
    taker_extreme: bool
    entry_mode: str
    entry_i: int
    entry_t: int
    entry: float
    stop: float
    risk_pct: float
    event_low: float
    event_high: float


def finite(x) -> Optional[float]:
    try:
        v = float(x)
        return v if math.isfinite(v) else None
    except Exception:
        return None


def dt_to_ms(dt: datetime) -> int:
    return int(dt.timestamp() * 1000)


def parse_time(x: str) -> Optional[int]:
    s = str(x).strip()
    if not s:
        return None
    try:
        v = float(s)
        if v > 1e15:
            return int(v / 1000)
        if v > 1e12:
            return int(v)
        if v > 1e9:
            return int(v * 1000)
    except Exception:
        pass
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S.%f"):
        try:
            return int(datetime.strptime(s, fmt).replace(tzinfo=timezone.utc).timestamp() * 1000)
        except ValueError:
            continue
    return None


def months(start: datetime, end: datetime) -> Iterable[Tuple[int, int]]:
    y, m = start.year, start.month
    while (y, m) < (end.year, end.month):
        yield y, m
        if m == 12:
            y, m = y + 1, 1
        else:
            m += 1


def days(start: datetime, end: datetime) -> Iterable[date]:
    d, e = start.date(), end.date()
    while d < e:
        yield d
        d += timedelta(days=1)


def cache_path(url: str) -> Path:
    rel = url.replace("https://data.binance.vision/", "")
    return CACHE / rel


def get_bytes(url: str, retries: int = 5) -> Optional[bytes]:
    p = cache_path(url)
    missing = p.with_suffix(p.suffix + ".missing")
    if p.exists():
        return p.read_bytes()
    if missing.exists():
        return None
    p.parent.mkdir(parents=True, exist_ok=True)
    for attempt in range(retries):
        try:
            r = requests.get(url, timeout=30, headers={"User-Agent": "forced-flow-edge-v1"})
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


def unzip_csv(data: bytes) -> List[List[str]]:
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        names = [n for n in zf.namelist() if n.lower().endswith(".csv")]
        if not names:
            return []
        text = zf.read(names[0]).decode("utf-8-sig", errors="replace")
    return list(csv.reader(io.StringIO(text)))


def load_klines(symbol: str) -> List[Bar]:
    out: Dict[int, Bar] = {}
    for y, m in months(START, END):
        stamp = f"{y:04d}-{m:02d}"
        url = f"{BASE}/monthly/klines/{symbol}/15m/{symbol}-15m-{stamp}.zip"
        data = get_bytes(url)
        if not data:
            continue
        rows = unzip_csv(data)
        for row in rows:
            if len(row) < 8:
                continue
            t = parse_time(row[0])
            if t is None:
                continue
            try:
                b = Bar(t, float(row[1]), float(row[2]), float(row[3]), float(row[4]), float(row[7]))
            except Exception:
                continue
            if dt_to_ms(START) <= t < dt_to_ms(END):
                out[t] = b
    return [out[t] for t in sorted(out)]


def metric_url(symbol: str, d: date) -> str:
    stamp = d.isoformat()
    return f"{BASE}/daily/metrics/{symbol}/{symbol}-metrics-{stamp}.zip"


def parse_metric_archive(data: bytes) -> List[Metric]:
    rows = unzip_csv(data)
    if not rows:
        return []
    header = [x.strip().lower() for x in rows[0]]
    has_header = any("open_interest" in x or x == "create_time" for x in header)
    body = rows[1:] if has_header else rows
    idx = {name: i for i, name in enumerate(header)} if has_header else {}

    def gi(names, default=None):
        for n in names:
            if n in idx:
                return idx[n]
        return default

    it = gi(("create_time", "timestamp", "time"), 0)
    ioi = gi(("sum_open_interest_value", "open_interest_value"), 3)
    itop = gi(("sum_toptrader_long_short_ratio", "sum_top_trader_long_short_ratio"), 5)
    iglobal = gi(("count_long_short_ratio", "global_long_short_ratio"), 6)
    itaker = gi(("sum_taker_long_short_vol_ratio", "taker_long_short_vol_ratio"), 7)
    out = []
    for row in body:
        try:
            t = parse_time(row[it])
            oi = finite(row[ioi])
            if t is None or oi is None or oi <= 0:
                continue
            out.append(Metric(
                t=t,
                oi_value=oi,
                global_ls=finite(row[iglobal]) if iglobal is not None and iglobal < len(row) else None,
                top_ls=finite(row[itop]) if itop is not None and itop < len(row) else None,
                taker_ratio=finite(row[itaker]) if itaker is not None and itaker < len(row) else None,
            ))
        except Exception:
            continue
    return out


def load_metrics(symbol: str) -> List[Metric]:
    ds = list(days(START, END))
    out: List[Metric] = []
    with ThreadPoolExecutor(max_workers=12) as ex:
        futs = {ex.submit(get_bytes, metric_url(symbol, d)): d for d in ds}
        done = 0
        for fut in as_completed(futs):
            data = fut.result()
            if data:
                out.extend(parse_metric_archive(data))
            done += 1
            if done % 100 == 0:
                print(f"{symbol} metrics {done}/{len(ds)}", flush=True)
    dedup = {m.t: m for m in out}
    return [dedup[t] for t in sorted(dedup)]


def load_funding(symbol: str) -> List[Tuple[int, float]]:
    out: Dict[int, float] = {}
    for y, m in months(START, END):
        stamp = f"{y:04d}-{m:02d}"
        url = f"{BASE}/monthly/fundingRate/{symbol}/{symbol}-fundingRate-{stamp}.zip"
        data = get_bytes(url)
        if not data:
            continue
        rows = unzip_csv(data)
        if not rows:
            continue
        hdr = [x.strip().lower() for x in rows[0]]
        has_header = any("fund" in x or "time" in x for x in hdr)
        body = rows[1:] if has_header else rows
        idx = {name: i for i, name in enumerate(hdr)} if has_header else {}

        def find_idx(keys, default):
            for k in keys:
                if k in idx:
                    return idx[k]
            return default

        it = find_idx(("fundingtime", "funding_time", "calc_time", "time"), 0)
        ir = find_idx(("fundingrate", "funding_rate", "last_funding_rate"), 1 if not has_header else 2)
        for row in body:
            if max(it, ir) >= len(row):
                continue
            t, r = parse_time(row[it]), finite(row[ir])
            if t is not None and r is not None:
                out[t] = r
    return sorted(out.items())


def atr14(bars: List[Bar]) -> List[Optional[float]]:
    out: List[Optional[float]] = [None] * len(bars)
    tr: List[float] = []
    for i, b in enumerate(bars):
        prev = bars[i - 1].c if i else b.c
        tr.append(max(b.h - b.l, abs(b.h - prev), abs(b.l - prev)))
        if i >= 13:
            out[i] = sum(tr[i - 13:i + 1]) / 14
    return out


def align_metric_to_bars(bars: List[Bar], metrics: List[Metric]) -> List[Optional[Metric]]:
    # Each daily metric snapshot is timestamped at 5m cadence. For a 15m bar,
    # use the latest snapshot known no later than that bar's close.
    ts = [m.t for m in metrics]
    out: List[Optional[Metric]] = []
    for b in bars:
        close_t = b.t + INTERVAL_MS
        j = bisect_right(ts, close_t) - 1
        m = metrics[j] if j >= 0 and close_t - metrics[j].t <= 20 * 60 * 1000 else None
        out.append(m)
    return out


def funding_at(t: int, funding: List[Tuple[int, float]]) -> Optional[float]:
    ts = [x[0] for x in funding]
    j = bisect_right(ts, t) - 1
    return funding[j][1] if j >= 0 else None


def median(xs: List[float]) -> Optional[float]:
    ys = [x for x in xs if math.isfinite(x) and x > 0]
    return statistics.median(ys) if ys else None


def entry_signal(mode: str, side: str, bars: List[Bar], aligned: List[Optional[Metric]], j: int,
                 event_low: float, event_high: float) -> bool:
    if j < 3:
        return False
    rng = event_high - event_low
    if rng <= 0:
        return False
    if side == "LONG":
        reclaim = bars[j].c >= event_low + 0.25 * rng
        bos = bars[j].c > max(b.h for b in bars[j - 3:j])
        flip = aligned[j] is not None and aligned[j].taker_ratio is not None and aligned[j].taker_ratio > 1.0
    else:
        reclaim = bars[j].c <= event_high - 0.25 * rng
        bos = bars[j].c < min(b.l for b in bars[j - 3:j])
        flip = aligned[j] is not None and aligned[j].taker_ratio is not None and aligned[j].taker_ratio < 1.0
    if mode == "RECLAIM25":
        return reclaim
    if mode == "MICRO_BOS3":
        return bos
    if mode == "RECLAIM_PLUS_BOS":
        return reclaim and bos
    if mode == "TAKER_FLIP_BOS":
        return bos and flip
    raise ValueError(mode)


def detect_cases(symbol: str, bars: List[Bar], metrics: List[Metric], funding: List[Tuple[int, float]]) -> List[EventCase]:
    if len(bars) < 500:
        return []
    aligned = align_metric_to_bars(bars, metrics)
    atr = atr14(bars)
    qv1h = [0.0] * len(bars)
    for i in range(len(bars)):
        if i >= 3:
            qv1h[i] = sum(b.qv for b in bars[i - 3:i + 1])
    cases: List[EventCase] = []
    last_event_i = -9999
    start_ms, end_ms = dt_to_ms(START), dt_to_ms(END)

    for i in range(100, len(bars) - 110):
        if bars[i].t < start_ms or bars[i].t >= end_ms or i - last_event_i < 8:
            continue
        if i < 4 or atr[i] is None or not aligned[i] or not aligned[i - 4]:
            continue
        prev_c = bars[i - 4].c
        if prev_c <= 0:
            continue
        r1h = bars[i].c / prev_c - 1
        oi0, oi1 = aligned[i - 4].oi_value, aligned[i].oi_value
        if oi0 <= 0:
            continue
        oi_chg = oi1 / oi0 - 1
        if abs(r1h) < 0.04 or oi_chg > -0.04:
            continue
        med = median(qv1h[max(4, i - 96):i - 4])
        if not med or qv1h[i] / med < 1.5:
            continue
        side = "LONG" if r1h < 0 else "SHORT"
        event_low = min(b.l for b in bars[i - 3:i + 1])
        event_high = max(b.h for b in bars[i - 3:i + 1])
        fr = funding_at(bars[i].t + INTERVAL_MS, funding)
        m = aligned[i]
        assert m is not None
        if side == "LONG":
            funding_aligned = fr is not None and fr > 0
            crowding_aligned = bool((m.global_ls is not None and m.global_ls > 1.05) or (m.top_ls is not None and m.top_ls > 1.05))
            taker_extreme = m.taker_ratio is not None and m.taker_ratio < 0.80
        else:
            funding_aligned = fr is not None and fr < 0
            crowding_aligned = bool((m.global_ls is not None and m.global_ls < 0.95) or (m.top_ls is not None and m.top_ls < 0.95))
            taker_extreme = m.taker_ratio is not None and m.taker_ratio > 1.25

        for mode in ENTRIES:
            signal_j = None
            for j in range(i + 1, min(i + 9, len(bars) - 100)):
                if entry_signal(mode, side, bars, aligned, j, event_low, event_high):
                    signal_j = j
                    break
            if signal_j is None:
                continue
            entry_i = signal_j + 1
            entry = bars[entry_i].o
            a = atr[signal_j] or atr[i]
            if not a or entry <= 0:
                continue
            buf = max(0.15 * a, 0.0015 * entry)
            stop = event_low - buf if side == "LONG" else event_high + buf
            risk = entry - stop if side == "LONG" else stop - entry
            if risk <= 0:
                continue
            risk_pct = risk / entry
            if not (0.004 <= risk_pct <= 0.06):
                continue
            cases.append(EventCase(
                symbol=symbol, side=side, event_i=i, event_t=bars[i].t, shock_abs=abs(r1h),
                oi_drop_abs=-oi_chg, vol_ratio=qv1h[i] / med, funding=fr,
                funding_aligned=funding_aligned, crowding_aligned=crowding_aligned,
                taker_extreme=taker_extreme, entry_mode=mode, entry_i=entry_i,
                entry_t=bars[entry_i].t, entry=entry, stop=stop, risk_pct=risk_pct,
                event_low=event_low, event_high=event_high,
            ))
        last_event_i = i
    return cases


def simulate(case: EventCase, bars: List[Bar], rr: float) -> dict:
    risk = abs(case.entry - case.stop)
    if case.side == "LONG":
        target = case.entry + rr * risk
    else:
        target = case.entry - rr * risk
    gross = None
    outcome = "TIME"
    last_close = case.entry
    for k in range(case.entry_i, min(len(bars), case.entry_i + 96)):
        b = bars[k]
        last_close = b.c
        if case.side == "LONG":
            if b.l <= case.stop:
                gross, outcome = -1.0, "SL"
                break
            if b.h >= target:
                gross, outcome = rr, "TP"
                break
        else:
            if b.h >= case.stop:
                gross, outcome = -1.0, "SL"
                break
            if b.l <= target:
                gross, outcome = rr, "TP"
                break
    if gross is None:
        gross = (last_close - case.entry) / risk if case.side == "LONG" else (case.entry - last_close) / risk
        gross = max(-1.0, min(rr, gross))
    net = gross - COST_RATE * case.entry / risk
    return {
        "symbol": case.symbol, "side": case.side, "event_t": case.event_t, "entry_t": case.entry_t,
        "entry_mode": case.entry_mode, "shock_abs": case.shock_abs, "oi_drop_abs": case.oi_drop_abs,
        "vol_ratio": case.vol_ratio, "funding": case.funding, "funding_aligned": case.funding_aligned,
        "crowding_aligned": case.crowding_aligned, "taker_extreme": case.taker_extreme,
        "risk_pct": case.risk_pct, "target_rr": rr, "gross_r": gross, "net_r": net, "outcome": outcome,
    }


def metric_rows(rows: List[dict]) -> dict:
    if not rows:
        return {"trades": 0, "win_rate": None, "avg_r": None, "median_r": None, "pf": None,
                "sum_r": 0.0, "max_dd_r": 0.0, "max_losing_streak": 0}
    rs = [float(r["net_r"]) for r in sorted(rows, key=lambda x: x["entry_t"])]
    wins = [x for x in rs if x > 0]
    gains = sum(x for x in rs if x > 0)
    losses = -sum(x for x in rs if x < 0)
    eq = peak = dd = 0.0
    streak = best_streak = 0
    for x in rs:
        eq += x
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
        if x <= 0:
            streak += 1
            best_streak = max(best_streak, streak)
        else:
            streak = 0
    return {
        "trades": len(rs), "win_rate": len(wins) / len(rs), "avg_r": sum(rs) / len(rs),
        "median_r": statistics.median(rs), "pf": gains / losses if losses > 0 else None,
        "sum_r": sum(rs), "max_dd_r": dd, "max_losing_streak": best_streak,
    }


def segment_of(t: int) -> str:
    if t < dt_to_ms(DISC_END):
        return "discovery"
    if t < dt_to_ms(VAL_END):
        return "validation"
    return "final_holdout"


def context_ok(r: dict, ctx: str) -> bool:
    f, c, t = r["funding_aligned"], r["crowding_aligned"], r["taker_extreme"]
    return {
        "NONE": True,
        "FUNDING": f,
        "CROWDING": c,
        "TAKER": t,
        "FUNDING_CROWDING": f and c,
        "FUNDING_TAKER": f and t,
        "CROWDING_TAKER": c and t,
        "ALL3": f and c and t,
    }[ctx]


def select_rows(rows: List[dict], cfg: dict, segment: Optional[str] = None) -> List[dict]:
    out = []
    for r in rows:
        if segment and r["segment"] != segment:
            continue
        if cfg["side"] != "BOTH" and r["side"] != cfg["side"]:
            continue
        if r["entry_mode"] != cfg["entry_mode"] or abs(r["target_rr"] - cfg["rr"]) > 1e-9:
            continue
        if r["shock_abs"] < cfg["shock"] or r["oi_drop_abs"] < cfg["oi_drop"] or r["vol_ratio"] < cfg["vol"]:
            continue
        if not context_ok(r, cfg["context"]):
            continue
        out.append(r)
    return out


def discovery_half_metrics(rows: List[dict]) -> List[dict]:
    cut = dt_to_ms(datetime(2025, 3, 1, tzinfo=timezone.utc))
    return [metric_rows([r for r in rows if r["entry_t"] < cut]), metric_rows([r for r in rows if r["entry_t"] >= cut])]


def main() -> int:
    OUTDIR.mkdir(parents=True, exist_ok=True)
    all_rows: List[dict] = []
    errors = []
    coverage = {}

    for si, sym in enumerate(SYMBOLS, 1):
        print(f"[{si}/{len(SYMBOLS)}] loading {sym}", flush=True)
        try:
            bars = load_klines(sym)
            metrics = load_metrics(sym)
            funding = load_funding(sym)
            coverage[sym] = {"bars": len(bars), "metrics": len(metrics), "funding": len(funding)}
            if not bars or not metrics:
                continue
            cases = detect_cases(sym, bars, metrics, funding)
            print(f"{sym}: bars={len(bars)} metrics={len(metrics)} funding={len(funding)} cases={len(cases)}", flush=True)
            for case in cases:
                for rr in RRS:
                    row = simulate(case, bars, rr)
                    row["segment"] = segment_of(row["entry_t"])
                    all_rows.append(row)
        except Exception as exc:
            errors.append({"symbol": sym, "error": repr(exc)})
            print(f"ERROR {sym}: {exc!r}", flush=True)

    configs = []
    for side in SIDES:
        for shock in SHOCKS:
            for oi in OI_DROPS:
                for vol in VOL_RATIOS:
                    for ctx in CONTEXT_SETS:
                        for ent in ENTRIES:
                            for rr in RRS:
                                configs.append({"side": side, "shock": shock, "oi_drop": oi, "vol": vol,
                                                "context": ctx, "entry_mode": ent, "rr": rr})

    scored = []
    for cfg in configs:
        disc = select_rows(all_rows, cfg, "discovery")
        dm = metric_rows(disc)
        if dm["trades"] < 25:
            continue
        halves = discovery_half_metrics(disc)
        positive_halves = sum(1 for x in halves if x["trades"] >= 8 and x["avg_r"] is not None and x["avg_r"] > 0)
        pf = dm["pf"] or 0.0
        score = (dm["avg_r"] or -9) + 0.10 * min(max(pf - 1.0, -1.0), 1.0) - 0.0015 * dm["max_dd_r"]
        scored.append({"cfg": cfg, "discovery": dm, "discovery_halves": halves,
                       "positive_discovery_halves": positive_halves, "score": score})

    scored.sort(key=lambda x: (x["positive_discovery_halves"], x["score"], x["discovery"]["trades"]), reverse=True)
    selected = scored[:25]
    evaluated = []
    robust = []
    for item in selected:
        cfg = item["cfg"]
        val = metric_rows(select_rows(all_rows, cfg, "validation"))
        hold = metric_rows(select_rows(all_rows, cfg, "final_holdout"))
        full = metric_rows(select_rows(all_rows, cfg, None))
        rec = dict(item)
        rec.update({"validation": val, "final_holdout": hold, "full": full})
        evaluated.append(rec)
        d = item["discovery"]
        if (d["trades"] >= 25 and d["pf"] is not None and d["pf"] >= 1.15 and d["avg_r"] >= 0.08
                and item["positive_discovery_halves"] == 2
                and val["trades"] >= 10 and val["pf"] is not None and val["pf"] >= 1.05 and val["avg_r"] > 0
                and hold["trades"] >= 10 and hold["pf"] is not None and hold["pf"] >= 1.05 and hold["avg_r"] > 0):
            robust.append(rec)

    # Baselines by entry mode, deliberately broad minimal event gate.
    baselines = {}
    for ent in ENTRIES:
        cfg = {"side": "BOTH", "shock": 0.04, "oi_drop": 0.04, "vol": 1.5,
               "context": "NONE", "entry_mode": ent, "rr": 2.0}
        baselines[ent] = {
            "discovery": metric_rows(select_rows(all_rows, cfg, "discovery")),
            "validation": metric_rows(select_rows(all_rows, cfg, "validation")),
            "final_holdout": metric_rows(select_rows(all_rows, cfg, "final_holdout")),
            "full": metric_rows(select_rows(all_rows, cfg)),
        }

    summary = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "research_only": True,
        "order_placement": False,
        "data_source": "official Binance Vision USD-M public archives",
        "period": {"start": START.isoformat(), "discovery_end": DISC_END.isoformat(),
                   "validation_end": VAL_END.isoformat(), "end": END.isoformat()},
        "symbols": list(SYMBOLS),
        "coverage": coverage,
        "errors": errors,
        "base_simulated_rows": len(all_rows),
        "configurations_total": len(configs),
        "configurations_with_discovery_n_ge_25": len(scored),
        "baselines": baselines,
        "top_discovery_selected_then_out_of_sample_evaluated": evaluated,
        "robust_shortlist": robust,
        "notes": [
            "Selection/ranking uses discovery only.",
            "Validation and final_holdout are not used to rank candidates.",
            "Multiple-comparison risk remains; robust candidates require a separately frozen replication.",
            "Direct historical liquidation prints are not used; OI contraction is a forced-flow/deleveraging proxy.",
        ],
    }
    (OUTDIR / "summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True), encoding="utf-8")
    (OUTDIR / "simulated_rows.json").write_text(json.dumps(all_rows, indent=2, sort_keys=True), encoding="utf-8")

    compact = {
        "errors": errors,
        "base_simulated_rows": len(all_rows),
        "configurations_total": len(configs),
        "configurations_with_discovery_n_ge_25": len(scored),
        "baselines": baselines,
        "top10": evaluated[:10],
        "robust_shortlist": robust,
    }
    print(json.dumps(compact, indent=2, sort_keys=True), flush=True)
    return 0 if not errors else 2


if __name__ == "__main__":
    raise SystemExit(main())
