#!/usr/bin/env python3
"""Strategy 3: cross-sectional momentum / relative-strength research v1.

Research only. No order placement.

Design principles
-----------------
- Fixed, pre-specified basket of long-lived liquid Binance USD-M perpetuals.
- Signals use only CLOSED 1h bars.
- Ranking is cross-sectional at one timestamp; entry is the NEXT 1h open.
- Primary rebalance cadence is every 6h. No stale pending orders: this v1 uses
  next-open market entry, so a signal either has a valid next bar or is skipped.
- Equal-weight market-neutral long/short portfolios when both sides are available.
- Discovery / validation / final-holdout are fixed before results.
- Small pre-specified family, not a broad parameter sweep.

Setups
------
3A_RS12:
  rank by trailing 12h return; long top-2, short bottom-2.
3B_RS12_PERSIST24:
  same rank, but longs must also have positive 24h return and shorts negative 24h.
3C_RS12_BREAKOUT24:
  same rank, but long must close above the prior 24h high and short below the
  prior 24h low (all levels formed before the signal close).

Holding periods: 6h primary, 12h stress.
Costs: 0.10% round-trip primary; 0.15% and 0.20% stress.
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
CACHE = Path(".research_cache/strategy3_xs_momentum_v1")
OUTDIR = Path("backtest_results/strategy3_xs_momentum_v1")
HOUR_MS = 60 * 60 * 1000

START = datetime(2022, 1, 1, tzinfo=timezone.utc)
DISC_END = datetime(2024, 7, 1, tzinfo=timezone.utc)
VAL_END = datetime(2025, 7, 1, tzinfo=timezone.utc)
END = datetime(2026, 9, 1, tzinfo=timezone.utc)

# Fixed before results; same long-lived basket family used in Strategy 2 research.
SYMBOLS = (
    "BTCUSDT", "ETHUSDT", "BNBUSDT", "SOLUSDT", "XRPUSDT", "DOGEUSDT",
    "ADAUSDT", "LINKUSDT", "AVAXUSDT", "LTCUSDT", "DOTUSDT", "BCHUSDT",
    "ATOMUSDT", "UNIUSDT", "FILUSDT", "ETCUSDT", "XLMUSDT", "AAVEUSDT",
    "NEARUSDT", "TRXUSDT",
)
SETUPS = ("3A_RS12", "3B_RS12_PERSIST24", "3C_RS12_BREAKOUT24")
HOLDS = (6, 12)
COSTS = (0.001, 0.0015, 0.002)
PRIMARY_COST = 0.001
PRIMARY_HOLD = 6
TOP_K = 2
MIN_CROSS_SECTION = 12
MIN_QV24 = 5_000_000.0


@dataclass(frozen=True)
class Bar:
    t: int
    o: float
    h: float
    l: float
    c: float
    qv: float


def dt_ms(x: datetime) -> int:
    return int(x.timestamp() * 1000)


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
    miss = p.with_suffix(p.suffix + ".missing")
    if p.exists():
        return p.read_bytes()
    if miss.exists():
        return None
    p.parent.mkdir(parents=True, exist_ok=True)
    for a in range(retries):
        try:
            r = requests.get(url, timeout=30, headers={"User-Agent": "strategy3-xs-momentum-v1"})
            if r.status_code == 200:
                p.write_bytes(r.content)
                return r.content
            if r.status_code == 404:
                miss.write_text("404\n", encoding="utf-8")
                return None
            if r.status_code in (418, 429) or r.status_code >= 500:
                time.sleep(min(12, 1.5 * (2 ** a)))
                continue
            miss.write_text(f"HTTP {r.status_code}\n", encoding="utf-8")
            return None
        except requests.RequestException:
            if a == retries - 1:
                return None
            time.sleep(min(10, 1.5 * (2 ** a)))
    return None


def unzip_rows(data: bytes) -> List[List[str]]:
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        names = [n for n in zf.namelist() if n.lower().endswith(".csv")]
        if not names:
            return []
        txt = zf.read(names[0]).decode("utf-8-sig", errors="replace")
    return list(csv.reader(io.StringIO(txt)))


def load_symbol(symbol: str) -> List[Bar]:
    jobs = []
    for y, m in months(START, END):
        stamp = f"{y:04d}-{m:02d}"
        jobs.append((stamp, f"{BASE}/{symbol}/1h/{symbol}-1h-{stamp}.zip"))
    out: Dict[int, Bar] = {}
    with ThreadPoolExecutor(max_workers=10) as ex:
        futs = {ex.submit(get_bytes, u): s for s, u in jobs}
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
                if dt_ms(START) <= t < dt_ms(END):
                    out[t] = b
    return [out[t] for t in sorted(out)]


def segment(t: int) -> str:
    if t < dt_ms(DISC_END):
        return "discovery"
    if t < dt_ms(VAL_END):
        return "validation"
    return "final_holdout"


def safe_pf(xs: List[float]) -> Optional[float]:
    gp = sum(x for x in xs if x > 0)
    gl = -sum(x for x in xs if x < 0)
    return gp / gl if gl > 0 else None


def metric(xs: List[float]) -> dict:
    if not xs:
        return {"n": 0}
    eq = peak = dd = 0.0
    for x in xs:
        eq += x
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
    return {
        "n": len(xs),
        "win_rate": sum(x > 0 for x in xs) / len(xs),
        "avg_return": sum(xs) / len(xs),
        "median_return": statistics.median(xs),
        "pf": safe_pf(xs),
        "sum_return": sum(xs),
        "max_dd_return_units": dd,
    }


def prior_return(bmap: Dict[int, Bar], t: int, hours: int) -> Optional[float]:
    b0 = bmap.get(t - hours * HOUR_MS)
    b1 = bmap.get(t)
    if not b0 or not b1 or b0.c <= 0:
        return None
    return b1.c / b0.c - 1.0


def qv24(bmap: Dict[int, Bar], t: int) -> Optional[float]:
    vals = []
    for h in range(24):
        b = bmap.get(t - h * HOUR_MS)
        if not b:
            return None
        vals.append(b.qv)
    return sum(vals)


def breakout24(bmap: Dict[int, Bar], t: int, side: str) -> Optional[bool]:
    cur = bmap.get(t)
    if not cur:
        return None
    prev = [bmap.get(t - h * HOUR_MS) for h in range(1, 25)]
    if any(x is None for x in prev):
        return None
    if side == "LONG":
        return cur.c > max(x.h for x in prev if x is not None)
    return cur.c < min(x.l for x in prev if x is not None)


def trade_return(bmap: Dict[int, Bar], signal_t: int, side: str, hold_h: int, cost: float) -> Optional[Tuple[float, int, int]]:
    # Signal is known only after signal_t bar close. Enter next bar open.
    entry_t = signal_t + HOUR_MS
    exit_t = entry_t + hold_h * HOUR_MS
    eb = bmap.get(entry_t)
    xb = bmap.get(exit_t)
    if not eb or not xb or eb.o <= 0:
        return None
    gross = xb.o / eb.o - 1.0
    if side == "SHORT":
        gross = -gross
    return gross - cost, entry_t, exit_t


def main() -> int:
    OUTDIR.mkdir(parents=True, exist_ok=True)
    bars_by_symbol: Dict[str, List[Bar]] = {}
    maps: Dict[str, Dict[int, Bar]] = {}
    coverage = {}
    errors = []

    for i, sym in enumerate(SYMBOLS, 1):
        try:
            print(f"[{i}/{len(SYMBOLS)}] loading {sym}", flush=True)
            xs = load_symbol(sym)
            bars_by_symbol[sym] = xs
            maps[sym] = {b.t: b for b in xs}
            coverage[sym] = {"bars_1h": len(xs), "start": xs[0].t if xs else None, "end": xs[-1].t if xs else None}
        except Exception as exc:
            errors.append({"symbol": sym, "error": repr(exc)})
            print(f"ERROR {sym}: {exc!r}", flush=True)

    all_times = sorted({b.t for xs in bars_by_symbol.values() for b in xs})
    signal_rows = []
    trade_rows = []
    portfolio_rows = []

    for t in all_times:
        dt = datetime.fromtimestamp(t / 1000, tz=timezone.utc)
        if dt.hour % 6 != 0:
            continue
        feats = []
        for sym, bm in maps.items():
            r12 = prior_return(bm, t, 12)
            r24 = prior_return(bm, t, 24)
            vol = qv24(bm, t)
            if r12 is None or r24 is None or vol is None or vol < MIN_QV24:
                continue
            feats.append({"symbol": sym, "r12": r12, "r24": r24})
        if len(feats) < MIN_CROSS_SECTION:
            continue
        feats.sort(key=lambda x: x["r12"])
        lows = feats[:TOP_K]
        highs = feats[-TOP_K:]

        selections = {s: [] for s in SETUPS}
        for x in highs:
            selections["3A_RS12"].append((x["symbol"], "LONG", x))
            if x["r24"] > 0:
                selections["3B_RS12_PERSIST24"].append((x["symbol"], "LONG", x))
            if breakout24(maps[x["symbol"]], t, "LONG"):
                selections["3C_RS12_BREAKOUT24"].append((x["symbol"], "LONG", x))
        for x in lows:
            selections["3A_RS12"].append((x["symbol"], "SHORT", x))
            if x["r24"] < 0:
                selections["3B_RS12_PERSIST24"].append((x["symbol"], "SHORT", x))
            if breakout24(maps[x["symbol"]], t, "SHORT"):
                selections["3C_RS12_BREAKOUT24"].append((x["symbol"], "SHORT", x))

        for setup, picks in selections.items():
            longs = [p for p in picks if p[1] == "LONG"]
            shorts = [p for p in picks if p[1] == "SHORT"]
            # Keep market-neutral interpretation strict: at least one candidate each side.
            valid_pair = bool(longs and shorts)
            signal_rows.append({
                "signal_t": t, "segment": segment(t), "setup": setup,
                "eligible_symbols": len(feats), "long_candidates": len(longs),
                "short_candidates": len(shorts), "market_neutral_eligible": valid_pair,
            })
            if not valid_pair:
                continue
            for hold in HOLDS:
                for cost in COSTS:
                    legs = []
                    leg_meta = []
                    for sym, side, f in picks:
                        tr = trade_return(maps[sym], t, side, hold, cost)
                        if tr is None:
                            continue
                        ret, entry_t, exit_t = tr
                        legs.append(ret)
                        row = {
                            "signal_t": t, "entry_t": entry_t, "exit_t": exit_t,
                            "segment": segment(t), "setup": setup, "symbol": sym,
                            "side": side, "hold_h": hold, "cost": cost,
                            "signal_r12": f["r12"], "signal_r24": f["r24"],
                            "net_return": ret,
                        }
                        trade_rows.append(row)
                        leg_meta.append(row)
                    # Require at least one successfully entered long and short.
                    if not legs:
                        continue
                    got_long = any(x["side"] == "LONG" for x in leg_meta)
                    got_short = any(x["side"] == "SHORT" for x in leg_meta)
                    if not (got_long and got_short):
                        continue
                    portfolio_rows.append({
                        "signal_t": t, "segment": segment(t), "setup": setup,
                        "hold_h": hold, "cost": cost, "legs": len(legs),
                        "portfolio_return": sum(legs) / len(legs),
                    })

    def group_portfolio(setup: str, hold: int, cost: float, seg: str) -> List[float]:
        return [r["portfolio_return"] for r in portfolio_rows
                if r["setup"] == setup and r["hold_h"] == hold and abs(r["cost"] - cost) < 1e-12 and r["segment"] == seg]

    summary = {}
    robust = []
    for setup in SETUPS:
        summary[setup] = {}
        for hold in HOLDS:
            key = f"hold_{hold}h"
            summary[setup][key] = {}
            for cost in COSTS:
                ck = f"cost_{cost:.4f}"
                segs = {seg: metric(group_portfolio(setup, hold, cost, seg)) for seg in ("discovery", "validation", "final_holdout")}
                summary[setup][key][ck] = segs
                if hold == PRIMARY_HOLD and abs(cost - PRIMARY_COST) < 1e-12:
                    d, v, f = segs["discovery"], segs["validation"], segs["final_holdout"]
                    if (v.get("n", 0) >= 80 and f.get("n", 0) >= 80
                            and (v.get("avg_return") or 0) > 0 and (f.get("avg_return") or 0) > 0
                            and (v.get("pf") or 0) > 1.05 and (f.get("pf") or 0) > 1.05
                            and (d.get("avg_return") or 0) > -0.0005):
                        robust.append({"setup": setup, "hold_h": hold, "cost": cost, "validation": v, "final_holdout": f})

    # Side contribution at primary settings.
    side_summary = {}
    for setup in SETUPS:
        side_summary[setup] = {}
        for side in ("LONG", "SHORT"):
            side_summary[setup][side] = {}
            for seg in ("discovery", "validation", "final_holdout"):
                xs = [r["net_return"] for r in trade_rows
                      if r["setup"] == setup and r["side"] == side and r["hold_h"] == PRIMARY_HOLD
                      and abs(r["cost"] - PRIMARY_COST) < 1e-12 and r["segment"] == seg]
                side_summary[setup][side][seg] = metric(xs)

    frequency = {}
    for setup in SETUPS:
        rows = [r for r in signal_rows if r["setup"] == setup]
        frequency[setup] = {
            "signals": len(rows),
            "market_neutral_eligible": sum(bool(r["market_neutral_eligible"]) for r in rows),
            "eligible_rate": (sum(bool(r["market_neutral_eligible"]) for r in rows) / len(rows)) if rows else None,
        }

    report = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "research_only": True,
        "order_placement": False,
        "causal_entry": "next 1h open after closed signal bar",
        "execution_note": "Market-entry research; signals lacking a valid next bar are skipped, not carried forward as stale entries.",
        "fixed_universe": list(SYMBOLS),
        "survivorship_caveat": "Fixed currently known long-lived basket; delisted historical contracts are not represented.",
        "window": {"start": START.isoformat(), "discovery_end": DISC_END.isoformat(), "validation_end": VAL_END.isoformat(), "end": END.isoformat()},
        "design": {"rebalance_hours": 6, "top_k": TOP_K, "min_cross_section": MIN_CROSS_SECTION, "min_qv24": MIN_QV24, "holds": list(HOLDS), "costs": list(COSTS)},
        "coverage": coverage,
        "errors": errors,
        "frequency": frequency,
        "portfolio_summary": summary,
        "side_summary_primary": side_summary,
        "robust_shortlist": robust,
        "counts": {"signal_rows": len(signal_rows), "trade_rows": len(trade_rows), "portfolio_rows": len(portfolio_rows)},
    }

    (OUTDIR / "summary.json").write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    if trade_rows:
        with (OUTDIR / "trades.csv").open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(trade_rows[0].keys()))
            w.writeheader(); w.writerows(trade_rows)
    if portfolio_rows:
        with (OUTDIR / "portfolio.csv").open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(portfolio_rows[0].keys()))
            w.writeheader(); w.writerows(portfolio_rows)

    print(json.dumps({
        "errors": errors,
        "counts": report["counts"],
        "frequency": frequency,
        "primary": {s: summary[s]["hold_6h"]["cost_0.0010"] for s in SETUPS},
        "robust_shortlist": robust,
    }, indent=2, sort_keys=True), flush=True)
    return 0 if not errors else 2


if __name__ == "__main__":
    raise SystemExit(main())
