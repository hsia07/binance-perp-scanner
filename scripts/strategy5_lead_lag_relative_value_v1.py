#!/usr/bin/env python3
"""Strategy 5: BTC lead-lag relative-value discovery v1.

RESEARCH ONLY. NO ORDER PLACEMENT.

Hypothesis: after a large BTC 4h impulse, a positively correlated alt that has
materially under-reacted versus its causal rolling beta may catch up over the
next 12h. The trade is evaluated as a beta-hedged relative-value pair, not as
an outright directional alt position.

Anti-overfit design:
- exactly three pre-specified variants;
- rolling beta/correlation uses only data ending before the 4h event window;
- discovery and validation must both pass before final holdout is revealed;
- final holdout is not emitted for failed variants;
- no parameter optimizer and no live/demo orders.
"""
from __future__ import annotations

import csv
import json
import math
import statistics
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

BASE = "https://fapi.binance.com"
HOUR_MS = 60 * 60 * 1000
OUTDIR = Path("backtest_results/strategy5_lead_lag_relative_value_v1")

FETCH_START = datetime(2023, 8, 1, tzinfo=timezone.utc)
DISC_START = datetime(2023, 9, 13, tzinfo=timezone.utc)
VAL_START = datetime(2024, 9, 13, tzinfo=timezone.utc)
FINAL_START = datetime(2025, 9, 13, tzinfo=timezone.utc)
END = datetime(2026, 9, 12, tzinfo=timezone.utc)

TOP_N = 30
MIN_CURRENT_QV = 20_000_000.0
LOOKBACK_H = 24 * 30
EVENT_H = 4
MAX_HOLD_H = 12
MIN_CORR = 0.35
MIN_BETA = 0.30
MAX_BETA = 2.50
COOLDOWN_H = 12
BASE_COST_RATE = 0.001

VARIANTS = {
    "LL_A_IMP2_Z1": {"btc_impulse": 0.020, "lag_z": 1.00},
    "LL_B_IMP3_Z1": {"btc_impulse": 0.030, "lag_z": 1.00},
    "LL_C_IMP2_Z1_5": {"btc_impulse": 0.020, "lag_z": 1.50},
}


def ms(dt):
    return int(dt.timestamp() * 1000)


def get_json(sess, path, params=None, retries=6):
    url = BASE + path
    for attempt in range(retries):
        try:
            r = sess.get(url, params=params, timeout=30)
            if r.status_code == 200:
                return r.json()
            if r.status_code in (418, 429) or r.status_code >= 500:
                time.sleep(min(20.0, 1.2 * (2 ** attempt)))
                continue
            raise RuntimeError(f"HTTP {r.status_code}: {r.text[:200]}")
        except requests.RequestException:
            if attempt == retries - 1:
                raise
            time.sleep(min(10.0, 1.0 * (2 ** attempt)))
    raise RuntimeError("request retries exhausted")


def universe(sess):
    info = get_json(sess, "/fapi/v1/exchangeInfo")
    ticks = get_json(sess, "/fapi/v1/ticker/24hr")
    qv = {x["symbol"]: float(x.get("quoteVolume") or 0.0) for x in ticks}
    rows = []
    for s in info.get("symbols", []):
        sym = s.get("symbol")
        if sym == "BTCUSDT":
            continue
        if s.get("status") != "TRADING" or s.get("contractType") != "PERPETUAL" or s.get("quoteAsset") != "USDT":
            continue
        if qv.get(sym, 0.0) < MIN_CURRENT_QV:
            continue
        rows.append((qv[sym], sym, int(s.get("onboardDate") or ms(FETCH_START))))
    rows.sort(reverse=True)
    return rows[:TOP_N]


def fetch_1h(sess, symbol, start_ms, end_ms):
    out = []
    cur = start_ms
    while cur < end_ms:
        data = get_json(sess, "/fapi/v1/klines", {
            "symbol": symbol, "interval": "1h", "startTime": cur,
            "endTime": end_ms - 1, "limit": 1500,
        })
        if not data:
            break
        for x in data:
            out.append((int(x[0]), float(x[1]), float(x[4])))  # t, open, close
        nxt = int(data[-1][0]) + HOUR_MS
        if nxt <= cur:
            break
        cur = nxt
        time.sleep(0.08)
        if len(data) < 1500:
            break
    dedup = {t: (t, o, c) for t, o, c in out if start_ms <= t < end_ms}
    return [dedup[t] for t in sorted(dedup)]


def prefixes(xs, ys):
    fields = [[0.0] * (len(xs) + 1) for _ in range(5)]
    sx, sy, sx2, sy2, sxy = fields
    for i, (x, y) in enumerate(zip(xs, ys), 1):
        sx[i] = sx[i-1] + x
        sy[i] = sy[i-1] + y
        sx2[i] = sx2[i-1] + x*x
        sy2[i] = sy2[i-1] + y*y
        sxy[i] = sxy[i-1] + x*y
    return fields


def window_stats(pref, lo, hi):
    # half-open [lo, hi), on hourly returns arrays
    sx, sy, sx2, sy2, sxy = pref
    n = hi - lo
    if n < 100:
        return None
    def d(a): return a[hi] - a[lo]
    ax, ay, ax2, ay2, axy = map(d, (sx, sy, sx2, sy2, sxy))
    mx, my = ax/n, ay/n
    vx = max(0.0, ax2/n - mx*mx)
    vy = max(0.0, ay2/n - my*my)
    cov = axy/n - mx*my
    if vx <= 1e-12 or vy <= 1e-12:
        return None
    beta = cov / vx
    corr = cov / math.sqrt(vx * vy)
    return beta, corr, math.sqrt(vy)


def split_name(t):
    if ms(DISC_START) <= t < ms(VAL_START): return "discovery"
    if ms(VAL_START) <= t < ms(FINAL_START): return "validation"
    if ms(FINAL_START) <= t < ms(END): return "final"
    return None


def simulate_symbol(symbol, alt, btc, cfg):
    amap = {t: (o, c) for t, o, c in alt}
    bmap = {t: (o, c) for t, o, c in btc}
    ts = sorted(set(amap).intersection(bmap))
    if len(ts) < LOOKBACK_H + 100:
        return []
    ao = [amap[t][0] for t in ts]; ac = [amap[t][1] for t in ts]
    bo = [bmap[t][0] for t in ts]; bc = [bmap[t][1] for t in ts]
    xr = [0.0] * len(ts); yr = [0.0] * len(ts)
    for i in range(1, len(ts)):
        xr[i] = bc[i] / bc[i-1] - 1.0
        yr[i] = ac[i] / ac[i-1] - 1.0
    pref = prefixes(xr, yr)
    rows = []
    last_signal = -10_000
    for i in range(LOOKBACK_H + EVENT_H + 2, len(ts) - MAX_HOLD_H - 2):
        if i - last_signal < COOLDOWN_H:
            continue
        split = split_name(ts[i+1])
        if split is None:
            continue
        # Exclude the full 4h event window from beta/correlation estimation.
        hist_hi = i - EVENT_H + 1
        hist_lo = hist_hi - LOOKBACK_H
        st = window_stats(pref, hist_lo, hist_hi)
        if st is None:
            continue
        beta, corr, alt_sd = st
        if not (MIN_BETA <= beta <= MAX_BETA and corr >= MIN_CORR):
            continue
        btc4 = bc[i] / bc[i-EVENT_H] - 1.0
        if abs(btc4) < cfg["btc_impulse"]:
            continue
        alt4 = ac[i] / ac[i-EVENT_H] - 1.0
        residual = alt4 - beta * btc4
        sigma4 = max(1e-6, alt_sd * math.sqrt(EVENT_H))
        z = residual / sigma4
        side = 0
        if btc4 > 0 and z <= -cfg["lag_z"]:
            side = 1   # alt under-reacted upward: long alt / short beta BTC
        elif btc4 < 0 and z >= cfg["lag_z"]:
            side = -1  # alt under-reacted downward: short alt / long beta BTC
        if side == 0:
            continue

        ei = i + 1
        alt_entry, btc_entry = ao[ei], bo[ei]
        if alt_entry <= 0 or btc_entry <= 0:
            continue
        risk = max(0.5 * abs(residual), 0.0025)
        cost_ret = BASE_COST_RATE * (1.0 + abs(beta))
        exit_i = min(len(ts)-1, ei + MAX_HOLD_H)
        outcome = "TIME"
        gross_pair = 0.0
        for j in range(ei, exit_i + 1):
            alt_ret = ac[j] / alt_entry - 1.0
            btc_ret = bc[j] / btc_entry - 1.0
            pair_ret = side * (alt_ret - beta * btc_ret)
            gross_pair = pair_ret
            if pair_ret <= -risk:
                outcome = "SL"; exit_i = j; break
            if pair_ret >= risk:
                outcome = "TP"; exit_i = j; break
        gross_r = gross_pair / risk
        cost_r = cost_ret / risk
        rows.append({
            "symbol": symbol, "split": split, "signal_t": ts[i], "entry_t": ts[ei],
            "exit_t": ts[exit_i], "side": "LONG_REL" if side > 0 else "SHORT_REL",
            "btc4": btc4, "alt4": alt4, "beta": beta, "corr": corr,
            "lag_z": z, "initial_gap": residual, "risk_return": risk,
            "gross_pair_return": gross_pair, "gross_r": gross_r,
            "cost_r": cost_r, "net_r": gross_r - cost_r, "outcome": outcome,
        })
        last_signal = i
    return rows


def metrics(rows, cost_rate=BASE_COST_RATE):
    if not rows:
        return {"trades": 0, "win_rate": None, "avg_r": None, "pf": None, "sum_r": 0.0, "max_dd_r": 0.0}
    rs = []
    for r in sorted(rows, key=lambda x: x["entry_t"]):
        cost_r = cost_rate * (1.0 + abs(float(r["beta"]))) / float(r["risk_return"])
        rs.append(float(r["gross_r"]) - cost_r)
    gp = sum(x for x in rs if x > 0); gl = -sum(x for x in rs if x <= 0)
    eq = peak = dd = 0.0
    for x in rs:
        eq += x; peak = max(peak, eq); dd = max(dd, peak-eq)
    return {
        "trades": len(rs), "win_rate": sum(x > 0 for x in rs)/len(rs),
        "avg_r": statistics.mean(rs), "median_r": statistics.median(rs),
        "pf": gp/gl if gl > 0 else None, "sum_r": sum(rs), "max_dd_r": dd,
    }


def prelim_pass(d, v):
    return bool(
        d["trades"] >= 30 and v["trades"] >= 30 and
        d["avg_r"] is not None and d["avg_r"] > 0 and
        v["avg_r"] is not None and v["avg_r"] > 0 and
        (d["pf"] or 0) > 1.05 and (v["pf"] or 0) > 1.05
    )


def main():
    sess = requests.Session(); sess.headers.update({"User-Agent": "strategy5-lead-lag-rv-v1"})
    end_ms = ms(END)
    btc = fetch_1h(sess, "BTCUSDT", ms(FETCH_START), end_ms)
    uni = universe(sess)
    errors = []
    all_rows = {k: [] for k in VARIANTS}
    coverage = []
    for n, (_qv, sym, onboard) in enumerate(uni, 1):
        try:
            start = max(ms(FETCH_START), onboard)
            alt = fetch_1h(sess, sym, start, end_ms)
            coverage.append({"symbol": sym, "bars": len(alt)})
            for name, cfg in VARIANTS.items():
                all_rows[name].extend(simulate_symbol(sym, alt, btc, cfg))
            print(f"[{n}/{len(uni)}] {sym}: bars={len(alt)}", flush=True)
        except Exception as exc:
            errors.append({"symbol": sym, "error": repr(exc)})
            print(f"ERROR {sym}: {exc!r}", flush=True)

    report = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "research_only": True, "order_placement": False,
        "hypothesis": "BTC 4h impulse -> correlated alt relative under-reaction -> beta-hedged catch-up",
        "anti_overfit": "Three pre-specified variants; final holdout revealed only after discovery+validation gate.",
        "splits": {"discovery": [DISC_START.isoformat(), VAL_START.isoformat()],
                   "validation": [VAL_START.isoformat(), FINAL_START.isoformat()],
                   "final": [FINAL_START.isoformat(), END.isoformat()]},
        "variants": VARIANTS, "errors": errors, "coverage": coverage,
        "results": {}, "robust_shortlist": [],
        "limitations": [
            "Current top-volume universe creates survivorship/current-universe bias.",
            "Hourly close-based pair exits do not model intrahour residual path.",
            "Funding is excluded in v1; fee stress is included.",
        ],
    }
    OUTDIR.mkdir(parents=True, exist_ok=True)
    emitted_rows = []
    for name, rows in all_rows.items():
        drows = [r for r in rows if r["split"] == "discovery"]
        vrows = [r for r in rows if r["split"] == "validation"]
        d = metrics(drows); v = metrics(vrows)
        ok = prelim_pass(d, v)
        block = {"discovery": d, "validation": v, "prelim_pass": ok}
        emitted_rows.extend(drows); emitted_rows.extend(vrows)
        if ok:
            frows = [r for r in rows if r["split"] == "final"]
            f = metrics(frows)
            block["final_holdout"] = f
            block["cost_stress_final"] = {
                str(c): metrics(frows, c) for c in (0.001, 0.0015, 0.002, 0.003)
            }
            block["final_direction"] = {
                "LONG_REL": metrics([r for r in frows if r["side"] == "LONG_REL"]),
                "SHORT_REL": metrics([r for r in frows if r["side"] == "SHORT_REL"]),
            }
            emitted_rows.extend(frows)
            report["robust_shortlist"].append(name)
        else:
            block["final_holdout"] = "NOT_REVEALED"
        report["results"][name] = block

    (OUTDIR / "summary.json").write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    if emitted_rows:
        keys = list(emitted_rows[0].keys())
        with (OUTDIR / "emitted_trades.csv").open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=keys); w.writeheader(); w.writerows(emitted_rows)
    print(json.dumps({"robust_shortlist": report["robust_shortlist"],
                      "results": report["results"], "errors": errors}, indent=2), flush=True)
    return 0 if not errors else 2


if __name__ == "__main__":
    raise SystemExit(main())
