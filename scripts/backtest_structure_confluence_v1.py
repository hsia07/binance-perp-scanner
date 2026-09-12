#!/usr/bin/env python3
"""Deterministic 15m short backtest for post-pump structure/Fib/FVG confluence.

Research-only. Uses public Binance USD-M futures klines and never places orders.
The goal is to encode the trading logic discussed with the user without
hand-picking historical winners:

  pump -> confirmed swing high -> neckline/structure break -> pullback ->
  bearish rejection at >=2 key-level confluences (Fib / broken neckline /
  bearish FVG / confirmed M-top) -> structure-anchored SL -> prior low TP.

Important limitations are written into the generated report. In particular,
the universe is today's liquid, currently-listed USDT perpetuals, so delisted
contracts are absent (survivorship bias). A later v2 should build a historical
point-in-time universe from Binance's archive.
"""
from __future__ import annotations

import argparse
import csv
import json
import statistics
import sys
import time
from collections import defaultdict
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

import requests

BASE = "https://fapi.binance.com"
INTERVAL_MS = 15 * 60 * 1000
DAY_MS = 24 * 60 * 60 * 1000


@dataclass
class Bar:
    t: int
    o: float
    h: float
    l: float
    c: float
    v: float
    qv: float


@dataclass
class Trade:
    symbol: str
    peak_t: int
    bos_t: int
    entry_t: int
    entry: float
    stop: float
    target: float
    risk_pct: float
    target_rr: float
    gross_r: float
    net_r: float
    outcome: str
    confluences: str
    m_top: bool
    fib: bool
    neckline_retest: bool
    fvg: bool
    one_hour_confirm: bool
    pump_return: float
    trailing_24h_quote_volume: float
    peak: float
    neckline: float
    breakdown_low: float
    retest_high: float


def iso(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).isoformat()


def get_json(session: requests.Session, path: str, params=None, retries: int = 6):
    url = BASE + path
    for attempt in range(retries):
        try:
            r = session.get(url, params=params, timeout=30)
            if r.status_code == 200:
                return r.json()
            if r.status_code in (418, 429):
                wait = min(20.0, 1.5 * (2 ** attempt))
                print(f"rate limited {r.status_code}; sleeping {wait:.1f}s", file=sys.stderr)
                time.sleep(wait)
                continue
            if r.status_code >= 500:
                time.sleep(min(10.0, 1.0 * (2 ** attempt)))
                continue
            raise RuntimeError(f"Binance {path} -> HTTP {r.status_code}: {r.text[:300]}")
        except (requests.RequestException, RuntimeError):
            if attempt == retries - 1:
                raise
            time.sleep(min(10.0, 1.0 * (2 ** attempt)))
    raise RuntimeError("unreachable")


def current_universe(session: requests.Session, top_n: int, min_current_qv: float) -> List[str]:
    info = get_json(session, "/fapi/v1/exchangeInfo")
    tickers = get_json(session, "/fapi/v1/ticker/24hr")
    qv = {x["symbol"]: float(x.get("quoteVolume") or 0.0) for x in tickers}
    keep = []
    for s in info.get("symbols", []):
        if s.get("status") != "TRADING" or s.get("contractType") != "PERPETUAL" or s.get("quoteAsset") != "USDT":
            continue
        utype = s.get("underlyingType")
        if utype and utype not in {"COIN", "CRYPTO", "OTHER"}:
            continue
        sym = s["symbol"]
        if qv.get(sym, 0.0) >= min_current_qv:
            keep.append((qv.get(sym, 0.0), sym))
    keep.sort(reverse=True)
    return [sym for _, sym in keep[:top_n]]


def fetch_15m(session: requests.Session, symbol: str, start_ms: int, end_ms: int) -> List[Bar]:
    out: List[Bar] = []
    cursor = start_ms
    while cursor < end_ms:
        data = get_json(session, "/fapi/v1/klines", {
            "symbol": symbol, "interval": "15m", "startTime": cursor,
            "endTime": end_ms, "limit": 1500,
        })
        if not data:
            break
        for x in data:
            out.append(Bar(int(x[0]), float(x[1]), float(x[2]), float(x[3]), float(x[4]), float(x[5]), float(x[7])))
        nxt = int(data[-1][0]) + INTERVAL_MS
        if nxt <= cursor:
            break
        cursor = nxt
        time.sleep(0.20)
        if len(data) < 1500:
            break
    dedup = {b.t: b for b in out if start_ms <= b.t <= end_ms}
    return [dedup[t] for t in sorted(dedup)]


def rolling_sum(vals: Sequence[float], n: int) -> List[float]:
    out = [0.0] * len(vals)
    s = 0.0
    for i, x in enumerate(vals):
        s += x
        if i >= n:
            s -= vals[i - n]
        out[i] = s
    return out


def atr14(bars: Sequence[Bar]) -> List[Optional[float]]:
    trs: List[float] = []
    out: List[Optional[float]] = [None] * len(bars)
    for i, b in enumerate(bars):
        p = bars[i - 1].c if i else b.c
        tr = max(b.h - b.l, abs(b.h - p), abs(b.l - p))
        trs.append(tr)
        if i >= 13:
            out[i] = sum(trs[i - 13:i + 1]) / 14.0
    return out


def pivots(bars: Sequence[Bar], left: int = 2, right: int = 2) -> Tuple[List[bool], List[bool]]:
    ph = [False] * len(bars)
    pl = [False] * len(bars)
    for i in range(left, len(bars) - right):
        h, l = bars[i].h, bars[i].l
        if h > max(bars[j].h for j in range(i-left, i)) and h >= max(bars[j].h for j in range(i+1, i+right+1)):
            ph[i] = True
        if l < min(bars[j].l for j in range(i-left, i)) and l <= min(bars[j].l for j in range(i+1, i+right+1)):
            pl[i] = True
    return ph, pl


def recent_index(flags: Sequence[bool], lo: int, hi: int) -> Optional[int]:
    for i in range(hi, lo - 1, -1):
        if 0 <= i < len(flags) and flags[i]:
            return i
    return None


def bearish_fvgs(bars: Sequence[Bar], lo: int, hi: int) -> List[Tuple[float, float]]:
    zones: List[Tuple[float, float]] = []
    for j in range(max(2, lo), min(len(bars) - 1, hi) + 1):
        if bars[j].h < bars[j - 2].l:
            zones.append((bars[j].h, bars[j - 2].l))
    return zones


def overlaps(lo1: float, hi1: float, lo2: float, hi2: float) -> bool:
    return max(lo1, lo2) <= min(hi1, hi2)


def has_completed_1h_close_below(bars: Sequence[Bar], start_i: int, end_i: int, level: float) -> bool:
    for i in range(max(0, start_i), min(len(bars), end_i + 1)):
        minute = datetime.fromtimestamp(bars[i].t / 1000, tz=timezone.utc).minute
        if minute == 45 and bars[i].c < level:
            return True
    return False


def is_bearish_rejection(b: Bar) -> bool:
    rng = b.h - b.l
    if rng <= 0:
        return False
    body = abs(b.c - b.o)
    upper_wick = b.h - max(b.o, b.c)
    return b.c < b.o and b.c <= b.l + 0.50*rng and (upper_wick >= 0.30*max(body, 1e-12) or body >= 0.35*rng)


def metrics(trades: Sequence[Trade]) -> Dict[str, object]:
    if not trades:
        return {"trades": 0}
    rs = [t.net_r for t in trades]
    wins = [r for r in rs if r > 0]
    losses = [r for r in rs if r <= 0]
    eq = peak = max_dd = 0.0
    lose_streak = max_lose_streak = 0
    for r in rs:
        eq += r
        peak = max(peak, eq)
        max_dd = max(max_dd, peak - eq)
        if r <= 0:
            lose_streak += 1
            max_lose_streak = max(max_lose_streak, lose_streak)
        else:
            lose_streak = 0
    gp, gl = sum(wins), abs(sum(losses))
    return {
        "trades": len(trades), "wins": len(wins), "losses_or_flat": len(losses),
        "win_rate": len(wins)/len(trades), "avg_net_r": statistics.mean(rs),
        "median_net_r": statistics.median(rs),
        "avg_win_r": statistics.mean(wins) if wins else None,
        "avg_loss_r": statistics.mean(losses) if losses else None,
        "profit_factor": gp/gl if gl > 0 else None, "sum_net_r": sum(rs),
        "max_drawdown_r": max_dd, "max_losing_streak": max_lose_streak,
        "target_hit_rate": sum(t.outcome == "TP" for t in trades)/len(trades),
        "stop_hit_rate": sum(t.outcome == "SL" for t in trades)/len(trades),
        "time_stop_rate": sum(t.outcome == "TIME" for t in trades)/len(trades),
    }


def detect_trades(symbol: str, bars: Sequence[Bar], pump_threshold: float, min_event_qv: float, cost_rate: float) -> List[Trade]:
    if len(bars) < 250:
        return []
    atr = atr14(bars)
    ph, pl = pivots(bars)
    qv24 = rolling_sum([b.qv for b in bars], 96)
    trades: List[Trade] = []
    last_episode_peak = -10_000

    for i in range(100, len(bars) - 140):
        if not ph[i] or atr[i] is None or atr[i] <= 0 or i-last_episode_peak < 48:
            continue
        prior_low = min(b.l for b in bars[i-96:i])
        if prior_low <= 0:
            continue
        pump_ret = bars[i].h/prior_low - 1.0
        if pump_ret < pump_threshold or qv24[i] < min_event_qv:
            continue
        neck_i = recent_index(pl, max(5, i-32), i-3)
        if neck_i is None:
            continue
        neckline = bars[neck_i].l
        if neckline >= bars[i].h:
            continue

        m_top = False
        for k in range(max(5, i-32), i-3):
            if ph[k]:
                tol = max(0.015*bars[i].h, 1.25*(atr[i] or 0.0))
                if abs(bars[k].h-bars[i].h) <= tol:
                    m_top = True
                    break

        bos_i = None
        for j in range(i+3, min(len(bars)-110, i+36)):
            if bars[j].c < neckline:
                bos_i = j
                break
        if bos_i is None:
            continue
        breakdown_low = min(b.l for b in bars[i:bos_i+1])
        swing_range = bars[i].h-breakdown_low
        if swing_range <= 0:
            continue
        fib50 = breakdown_low + 0.500*swing_range
        fib786 = breakdown_low + 0.786*swing_range
        fvgs = bearish_fvgs(bars, max(i-2, bos_i-20), bos_i+1)
        one_hour = has_completed_1h_close_below(bars, bos_i, bos_i+24, neckline)

        entry_i = None
        entry_flags = None
        retest_high = None
        for j in range(bos_i+1, min(len(bars)-98, bos_i+25)):
            a = atr[j]
            if a is None or a <= 0:
                continue
            if bars[j].c > bars[i].h:
                break
            fib_hit = overlaps(bars[j].l, bars[j].h, fib50, fib786)
            neck_band = 0.30*a
            neck_hit = bars[j].h >= neckline-neck_band and bars[j].l <= neckline+neck_band
            fvg_hit = any(overlaps(bars[j].l, bars[j].h, zlo, zhi) for zlo, zhi in fvgs)
            flags = {"fib": fib_hit, "neckline": neck_hit, "fvg": fvg_hit, "m_top": m_top}
            if sum(bool(v) for v in flags.values()) < 2 or not is_bearish_rejection(bars[j]):
                continue
            entry_i = j+1
            entry_flags = flags
            retest_high = max(b.h for b in bars[bos_i+1:j+1])
            break
        if entry_i is None or entry_flags is None or retest_high is None:
            continue

        entry = bars[entry_i].o
        a = atr[entry_i] or atr[entry_i-1]
        if not a or a <= 0 or entry <= 0:
            continue
        buffer = max(0.15*a, 0.0015*entry)
        stop = retest_high+buffer
        if stop <= entry:
            continue
        risk = stop-entry
        risk_pct = risk/entry
        target = breakdown_low
        reward = entry-target
        if reward <= 0:
            continue
        target_rr = reward/risk
        if target_rr < 1.5 or risk_pct > 0.08:
            continue

        outcome = "TIME"
        gross_r = 0.0
        exit_i = min(len(bars)-1, entry_i+96)
        hit = False
        for j in range(entry_i, exit_i+1):
            hit_sl = bars[j].h >= stop
            hit_tp = bars[j].l <= target
            if hit_sl:
                outcome, gross_r, exit_i, hit = "SL", -1.0, j, True
                break
            if hit_tp:
                outcome, gross_r, exit_i, hit = "TP", target_rr, j, True
                break
        if not hit:
            gross_r = (entry-bars[exit_i].c)/risk

        cost_r = cost_rate*entry/risk
        net_r = gross_r-cost_r
        names = [k for k,v in entry_flags.items() if v]
        trades.append(Trade(
            symbol=symbol, peak_t=bars[i].t, bos_t=bars[bos_i].t, entry_t=bars[entry_i].t,
            entry=entry, stop=stop, target=target, risk_pct=risk_pct, target_rr=target_rr,
            gross_r=gross_r, net_r=net_r, outcome=outcome, confluences="+".join(names),
            m_top=bool(entry_flags["m_top"]), fib=bool(entry_flags["fib"]),
            neckline_retest=bool(entry_flags["neckline"]), fvg=bool(entry_flags["fvg"]),
            one_hour_confirm=one_hour, pump_return=pump_ret,
            trailing_24h_quote_volume=qv24[i], peak=bars[i].h, neckline=neckline,
            breakdown_low=breakdown_low, retest_high=retest_high,
        ))
        last_episode_peak = i
    return trades


def subset_metrics(trades: Sequence[Trade], pred) -> Dict[str, object]:
    return metrics([t for t in trades if pred(t)])


def fnum(x, pct=False):
    if x is None:
        return "n/a"
    if isinstance(x, int):
        return str(x)
    return f"{100*x:.2f}%" if pct else f"{x:.3f}"


def write_outputs(outdir: Path, trades: List[Trade], meta: Dict[str, object]) -> None:
    outdir.mkdir(parents=True, exist_ok=True)
    trades = sorted(trades, key=lambda t: t.entry_t)
    fields = list(Trade.__dataclass_fields__.keys())
    with (outdir/"trades.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields); w.writeheader()
        for t in trades:
            row = asdict(t)
            row["peak_t"], row["bos_t"], row["entry_t"] = iso(t.peak_t), iso(t.bos_t), iso(t.entry_t)
            w.writerow(row)

    full = metrics(trades)
    if trades:
        t0, t1 = min(t.entry_t for t in trades), max(t.entry_t for t in trades)
        split = t0 + int((t1-t0)*(2/3))
    else:
        split = 0
    dev = metrics([t for t in trades if t.entry_t < split])
    oos = metrics([t for t in trades if t.entry_t >= split])
    combos: Dict[str, List[Trade]] = defaultdict(list)
    for t in trades: combos[t.confluences].append(t)
    by_combo = {k: metrics(v) for k,v in sorted(combos.items(), key=lambda kv:(-len(kv[1]),kv[0]))}
    buckets = {
        "m_top": subset_metrics(trades, lambda t:t.m_top),
        "fvg": subset_metrics(trades, lambda t:t.fvg),
        "fib": subset_metrics(trades, lambda t:t.fib),
        "neckline_retest": subset_metrics(trades, lambda t:t.neckline_retest),
        "1h_confirmed": subset_metrics(trades, lambda t:t.one_hour_confirm),
        "without_1h_confirm": subset_metrics(trades, lambda t:not t.one_hour_confirm),
    }
    summary = {"meta":meta, "full":full, "development_first_two_thirds":dev,
               "out_of_sample_last_third":oos, "feature_buckets":buckets,
               "confluence_combinations":by_combo}
    (outdir/"summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True), encoding="utf-8")

    lines = [
        "# Structure + Fib/FVG Confluence Short Backtest v1", "",
        "Mechanically generated from Binance USD-M 15m candles; no historical trades are hand-picked.", "",
        "## Frozen rules", "",
        "- Universe: today's top liquid, currently-listed crypto USDT perpetuals (survivorship caveat below).",
        f"- Pump: >= {100*meta['pump_threshold']:.1f}% from trailing 24h low and >= ${meta['min_event_quote_volume']:,.0f} event-day quote volume.",
        "- Structure: confirmed 15m pivot high, prior pivot-low neckline, then 15m close below neckline.",
        "- Pullback: within 6h after BOS, bearish rejection plus >=2 confluences among Fib 50-78.6%, broken-neckline retest, bearish FVG fill, confirmed M/double-top.",
        "- Entry: next 15m open after rejection; SL: actual retest swing high + max(0.15*ATR14, 0.15%) buffer.",
        "- TP: actual breakdown swing low; discard if that real level offers <1.5R.",
        "- Same 15m bar hits TP and SL: count SL first. Time stop: 24h.",
        f"- Trading friction: {100*meta['cost_rate']:.3f}% round-trip notional.", "",
        "## Results", "",
        "| Slice | Trades | Win rate | Avg R | Avg win | Avg loss | PF | Max DD (R) | Max losing streak |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for name,m in [("Full",full),("Development 2/3",dev),("OOS last 1/3",oos)]:
        lines.append(f"| {name} | {m.get('trades',0)} | {fnum(m.get('win_rate'),True)} | {fnum(m.get('avg_net_r'))} | {fnum(m.get('avg_win_r'))} | {fnum(m.get('avg_loss_r'))} | {fnum(m.get('profit_factor'))} | {fnum(m.get('max_drawdown_r'))} | {m.get('max_losing_streak','n/a')} |")
    lines += ["", "## Feature buckets", "", "| Bucket | Trades | Win rate | Avg R | PF |", "|---|---:|---:|---:|---:|"]
    for name,m in buckets.items():
        lines.append(f"| {name} | {m.get('trades',0)} | {fnum(m.get('win_rate'),True)} | {fnum(m.get('avg_net_r'))} | {fnum(m.get('profit_factor'))} |")
    lines += ["", "## Caveats", "",
        "1. Survivorship bias: v1 starts from contracts listed and liquid today; delisted contracts are absent.",
        "2. Current-liquidity top-N is not point-in-time. Event-day volume is checked, but historical universe membership is not reconstructed.",
        "3. FVG/M-top/pivot/neckline are explicit approximations of discretionary chart reading, frozen for reproducibility.",
        "4. 15m OHLC does not reveal intrabar path; ambiguous TP/SL bars are conservatively scored SL-first.",
        "5. Leverage is not part of signal generation and cannot improve the strategy's raw win rate.", "",
        "## Next validation", "",
        "Build v2 from Binance archive point-in-time universe including delisted contracts, freeze these v1 parameters, and replicate out-of-sample.", "",
        "## Run metadata", "", "```json", json.dumps(meta, indent=2, sort_keys=True), "```"]
    (outdir/"REPORT.md").write_text("\n".join(lines)+"\n", encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=365)
    ap.add_argument("--top-symbols", type=int, default=80)
    ap.add_argument("--min-current-quote-volume", type=float, default=10_000_000)
    ap.add_argument("--min-event-quote-volume", type=float, default=5_000_000)
    ap.add_argument("--pump-threshold", type=float, default=0.15)
    ap.add_argument("--cost-rate", type=float, default=0.001)
    ap.add_argument("--output-dir", default="backtest_results/structure_v1")
    args = ap.parse_args()

    session = requests.Session(); session.headers.update({"User-Agent":"structure-backtest-v1/1.0"})
    end_ms = int(time.time()*1000); start_ms = end_ms-args.days*DAY_MS
    symbols = current_universe(session, args.top_symbols, args.min_current_quote_volume)
    print(f"Universe: {len(symbols)} symbols")
    all_trades: List[Trade] = []; failures = {}; bars_seen = 0
    for n,sym in enumerate(symbols,1):
        try:
            bars = fetch_15m(session, sym, start_ms, end_ms); bars_seen += len(bars)
            ts = detect_trades(sym, bars, args.pump_threshold, args.min_event_quote_volume, args.cost_rate)
            all_trades.extend(ts)
            print(f"[{n:03d}/{len(symbols):03d}] {sym}: bars={len(bars)} trades={len(ts)} total={len(all_trades)}")
        except Exception as e:
            failures[sym] = repr(e); print(f"[{n:03d}/{len(symbols):03d}] {sym}: ERROR {e}", file=sys.stderr)

    meta = {
        "generated_at_utc":datetime.now(timezone.utc).isoformat(), "start_utc":iso(start_ms), "end_utc":iso(end_ms),
        "days":args.days, "top_symbols_requested":args.top_symbols, "symbols_selected":len(symbols), "symbols":symbols,
        "min_current_quote_volume":args.min_current_quote_volume, "min_event_quote_volume":args.min_event_quote_volume,
        "pump_threshold":args.pump_threshold, "cost_rate":args.cost_rate, "bars_seen":bars_seen, "failures":failures,
        "strategy_version":"structure_confluence_short_v1", "data_source":"Binance USD-M /fapi/v1/klines 15m",
    }
    write_outputs(Path(args.output_dir), all_trades, meta)
    print(json.dumps(metrics(all_trades), indent=2))
    return 0 if all_trades else 2


if __name__ == "__main__":
    raise SystemExit(main())
