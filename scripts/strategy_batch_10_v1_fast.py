#!/usr/bin/env python3
"""Performance-only harness for Strategy Batch 10 v1.

This module preserves the frozen strategy thresholds, windows, execution model,
splits, costs and gates from strategy_batch_10_v1.py. It only replaces repeated
O(window) rolling calculations with mathematically equivalent cached/prefix
calculations so the frozen batch can finish within CI limits.
"""
from __future__ import annotations

import bisect
import math
import statistics
from collections import deque

from scripts import strategy_batch_10_v1 as base


def _prefix(vals):
    s = [0.0]
    ss = [0.0]
    for x in vals:
        s.append(s[-1] + x)
        ss.append(ss[-1] + x * x)
    return s, ss


def _range_mean_var(ps, pss, lo, hi):
    n = hi - lo
    if n <= 0:
        return 0.0, 0.0
    sx = ps[hi] - ps[lo]
    sx2 = pss[hi] - pss[lo]
    mean = sx / n
    var = max(0.0, sx2 / n - mean * mean)
    return mean, var


def _rolling_prior_extreme(vals, window, want_max):
    out = [None] * len(vals)
    q = deque()
    for i in range(len(vals)):
        add = i - 1
        if add >= 0:
            if want_max:
                while q and vals[q[-1]] <= vals[add]:
                    q.pop()
            else:
                while q and vals[q[-1]] >= vals[add]:
                    q.pop()
            q.append(add)
        cutoff = i - window
        while q and q[0] < cutoff:
            q.popleft()
        if q:
            out[i] = vals[q[0]]
    return out


def _rolling_prior_median(vals, window):
    out = [None] * len(vals)
    w = []
    for i, x in enumerate(vals):
        if w:
            n = len(w)
            if n & 1:
                out[i] = w[n // 2]
            else:
                out[i] = (w[n // 2 - 1] + w[n // 2]) / 2.0
        bisect.insort(w, x)
        if len(w) > window:
            old = vals[i - window]
            j = bisect.bisect_left(w, old)
            w.pop(j)
    return out


def causal_beta_pair_fast(alt, btc):
    am = {x.t: x for x in alt}
    bm = {x.t: x for x in btc}
    ts = sorted(set(am) & set(bm))
    if len(ts) < 800:
        return [], []

    ac = [am[t].c for t in ts]
    bc = [bm[t].c for t in ts]
    ao = [am[t].o for t in ts]
    bo = [bm[t].o for t in ts]
    xr = [0.0] * len(ts)
    yr = [0.0] * len(ts)
    for i in range(1, len(ts)):
        xr[i] = bc[i] / bc[i - 1] - 1
        yr[i] = ac[i] / ac[i - 1] - 1

    px, pxx = _prefix(xr)
    py, pyy = _prefix(yr)
    pxy = [0.0]
    for x, y in zip(xr, yr):
        pxy.append(pxy[-1] + x * y)

    under, over = [], []
    last_u = last_o = -999
    for i in range(730, len(ts) - 14):
        if base.split_name(ts[i + 1]) is None:
            continue
        lo = i - 4 - 720
        hi = i - 4
        if lo < 1:
            continue
        n = hi - lo
        mx, vx = _range_mean_var(px, pxx, lo, hi)
        if vx <= 1e-12:
            continue
        my, vy = _range_mean_var(py, pyy, lo, hi)
        if vy <= 1e-12:
            continue
        cov = (pxy[hi] - pxy[lo]) / n - mx * my
        beta = cov / vx
        corr = cov / math.sqrt(vx * vy)
        if not (0.30 <= beta <= 2.5 and corr >= 0.35):
            continue
        btc4 = bc[i] / bc[i - 4] - 1
        if abs(btc4) < 0.02:
            continue
        alt4 = ac[i] / ac[i - 4] - 1
        resid = alt4 - beta * btc4
        sig = max(1e-6, math.sqrt(vy) * 2)
        z = resid / sig

        def pairrow(name, side_sign):
            ei = i + 1
            ae, be = ao[ei], bo[ei]
            risk = max(0.5 * abs(resid), 0.003)
            end = min(len(ts) - 1, ei + 12)
            g = 0.0
            for j in range(ei, end + 1):
                pr = side_sign * ((ac[j] / ae - 1) - beta * (bc[j] / be - 1))
                g = pr
                if pr <= -risk:
                    g = -risk
                    break
                if pr >= risk:
                    g = risk
                    break
            return base.mkrow(
                name, "PAIR", ts[ei],
                "LONG_REL" if side_sign > 0 else "SHORT_REL",
                g / risk, risk, 2.0,
                {"alt": "", "beta": beta, "corr": corr, "z": z, "btc4": btc4, "resid": resid},
            )

        if btc4 > 0 and z <= -1 and i - last_u >= 12:
            under.append(pairrow("S01_LEAD_LAG_CATCHUP", 1)); last_u = i
        elif btc4 < 0 and z >= 1 and i - last_u >= 12:
            under.append(pairrow("S01_LEAD_LAG_CATCHUP", -1)); last_u = i
        if z >= 1.25 and i - last_o >= 12:
            over.append(pairrow("S02_LEAD_LAG_OVERREACTION_FADE", -1)); last_o = i
        elif z <= -1.25 and i - last_o >= 12:
            over.append(pairrow("S02_LEAD_LAG_OVERREACTION_FADE", 1)); last_o = i
    return under, over


def directional_strategies_fast(sym, b, funding):
    rows = []
    if len(b) < 800:
        return rows
    atr = base.atr14(b)
    closes = [x.c for x in b]
    rets = base.hourly_returns(b)
    e168 = base.ema(closes, 168)
    qvs = [x.qv for x in b]
    highs = [x.h for x in b]
    lows = [x.l for x in b]
    idx = {x.t: i for i, x in enumerate(b)}
    last = {k: -9999 for k in ("S03", "S04", "S05", "S06", "S07", "S08", "S09")}

    hi480 = _rolling_prior_extreme(highs, 480, True)
    lo480 = _rolling_prior_extreme(lows, 480, False)
    hi48 = _rolling_prior_extreme(highs, 48, True)
    lo48 = _rolling_prior_extreme(lows, 48, False)
    medq720 = _rolling_prior_median(qvs, 720)
    prs, prss = _prefix(rets)

    for i in range(720, len(b) - 50):
        if base.split_name(b[i + 1].t) is None or not atr[i] or atr[i] <= 0:
            continue
        a = atr[i]
        x = b[i]
        rng = max(x.h - x.l, 1e-12)
        uw = x.h - max(x.o, x.c)
        lw = min(x.o, x.c) - x.l
        ph = hi480[i]
        pl = lo480[i]

        if i - last["S03"] >= 24:
            if x.h > ph and x.c < ph and uw / rng >= 0.35:
                e = b[i + 1].o; st = x.h + 0.15 * a; r = st - e
                if r > 0:
                    q = base.sim_dir("S03_LIQUIDITY_SWEEP_RECLAIM", sym, b, i + 1, "SHORT", st, e - 1.5 * r, 30, {"sweep": "high"})
                    if q: rows.append(q); last["S03"] = i
            elif x.l < pl and x.c > pl and lw / rng >= 0.35:
                e = b[i + 1].o; st = x.l - 0.15 * a; r = e - st
                if r > 0:
                    q = base.sim_dir("S03_LIQUIDITY_SWEEP_RECLAIM", sym, b, i + 1, "LONG", st, e + 1.5 * r, 30, {"sweep": "low"})
                    if q: rows.append(q); last["S03"] = i

        if i - last["S04"] >= 24:
            medq = medq720[i] or 0
            trend = closes[i] / closes[i - 168] - 1
            if medq and x.c > ph and x.qv >= 1.8 * medq and trend >= 0.05:
                e = b[i + 1].o; st = e - 1.25 * a
                q = base.sim_dir("S04_DONCHIAN_VOLUME_BREAKOUT", sym, b, i + 1, "LONG", st, e + 2.0 * (e - st), 36, {"trend7d": trend})
                if q: rows.append(q); last["S04"] = i
            elif medq and x.c < pl and x.qv >= 1.8 * medq and trend <= -0.05:
                e = b[i + 1].o; st = e + 1.25 * a
                q = base.sim_dir("S04_DONCHIAN_VOLUME_BREAKOUT", sym, b, i + 1, "SHORT", st, e - 2.0 * (st - e), 36, {"trend7d": trend})
                if q: rows.append(q); last["S04"] = i

        if i - last["S05"] >= 18:
            dev = (x.c - e168[i]) / a
            if dev >= 3 and uw / rng >= 0.30 and x.c < x.o:
                e = b[i + 1].o; st = x.h + 0.15 * a; risk = st - e; tgt = e168[i]
                if risk > 0 and e - tgt >= 1.25 * risk:
                    q = base.sim_dir("S05_EMA_STRETCH_REVERSION", sym, b, i + 1, "SHORT", st, tgt, 48, {"dev_atr": dev})
                    if q: rows.append(q); last["S05"] = i
            elif dev <= -3 and lw / rng >= 0.30 and x.c > x.o:
                e = b[i + 1].o; st = x.l - 0.15 * a; risk = e - st; tgt = e168[i]
                if risk > 0 and tgt - e >= 1.25 * risk:
                    q = base.sim_dir("S05_EMA_STRETCH_REVERSION", sym, b, i + 1, "LONG", st, tgt, 48, {"dev_atr": dev})
                    if q: rows.append(q); last["S05"] = i

        if i - last["S06"] >= 24:
            _, v7 = _range_mean_var(prs, prss, i - 168, i)
            _, v30 = _range_mean_var(prs, prss, i - 720, i - 168)
            v7 = math.sqrt(v7); v30 = math.sqrt(v30)
            if v30 > 0 and v7 <= 0.60 * v30 and x.c > hi48[i]:
                e = b[i + 1].o; st = e - a
                q = base.sim_dir("S06_VOL_COMPRESSION_EXPANSION", sym, b, i + 1, "LONG", st, e + 1.8 * (e - st), 36, {"v7_v30": v7 / v30})
                if q: rows.append(q); last["S06"] = i
            elif v30 > 0 and v7 <= 0.60 * v30 and x.c < lo48[i]:
                e = b[i + 1].o; st = e + a
                q = base.sim_dir("S06_VOL_COMPRESSION_EXPANSION", sym, b, i + 1, "SHORT", st, e - 1.8 * (st - e), 36, {"v7_v30": v7 / v30})
                if q: rows.append(q); last["S06"] = i

        if i - last["S07"] >= 18:
            medq = medq720[i] or 0
            if medq and x.qv >= 4 * medq and rng >= 2 * a and uw / rng >= 0.45 and x.c <= x.l + 0.45 * rng:
                e = b[i + 1].o; st = x.h + 0.10 * a; r = st - e
                if r > 0:
                    q = base.sim_dir("S07_VOLUME_CLIMAX_REVERSAL", sym, b, i + 1, "SHORT", st, e - 1.35 * r, 24, {"qv_mult": x.qv / medq})
                    if q: rows.append(q); last["S07"] = i
            elif medq and x.qv >= 4 * medq and rng >= 2 * a and lw / rng >= 0.45 and x.c >= x.h - 0.45 * rng:
                e = b[i + 1].o; st = x.l - 0.10 * a; r = e - st
                if r > 0:
                    q = base.sim_dir("S07_VOLUME_CLIMAX_REVERSAL", sym, b, i + 1, "LONG", st, e + 1.35 * r, 24, {"qv_mult": x.qv / medq})
                    if q: rows.append(q); last["S07"] = i

    for t, rate in funding.items():
        i = idx.get(t)
        if i is None or i < 200 or i + 1 >= len(b) or base.split_name(b[i + 1].t) is None or not atr[i]:
            continue
        a = atr[i]; e = b[i + 1].o
        if abs(rate) >= 0.0005 and i - last["S08"] >= 8:
            if rate > 0:
                st = e + 1.4 * a; q = base.sim_dir("S08_FUNDING_EXTREME_CONTRARIAN", sym, b, i + 1, "SHORT", st, e - 1.5 * (st - e), 16, {"funding": rate})
            else:
                st = e - 1.4 * a; q = base.sim_dir("S08_FUNDING_EXTREME_CONTRARIAN", sym, b, i + 1, "LONG", st, e + 1.5 * (e - st), 16, {"funding": rate})
            if q: rows.append(q); last["S08"] = i
        if i >= 8 and abs(rate) >= 0.0003 and i - last["S09"] >= 8:
            p8 = b[i].c / b[i - 8].c - 1
            q = None
            if rate > 0 and p8 >= 0.04:
                st = e + 1.25 * a; q = base.sim_dir("S09_FUNDING_PRICE_DIVERGENCE", sym, b, i + 1, "SHORT", st, e - 1.75 * (st - e), 20, {"funding": rate, "p8": p8})
            elif rate < 0 and p8 <= -0.04:
                st = e - 1.25 * a; q = base.sim_dir("S09_FUNDING_PRICE_DIVERGENCE", sym, b, i + 1, "LONG", st, e + 1.75 * (e - st), 20, {"funding": rate, "p8": p8})
            if q: rows.append(q); last["S09"] = i
    return rows


base.causal_beta_pair = causal_beta_pair_fast
base.directional_strategies = directional_strategies_fast

if __name__ == "__main__":
    raise SystemExit(base.main())
