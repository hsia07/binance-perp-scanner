#!/usr/bin/env python3
"""Alignment/performance-only runner for neutral_panel_v1.

This runner enforces the preregistered true 168h causal history span and keeps
one extra completed hourly bar for 7d close-to-close return baselines. It also
caches time indexes and completed-day quote-volume aggregates within each month.
No universe rule, feature definition, threshold, or selection rule is changed.
"""
from __future__ import annotations

import math
import statistics
from collections import defaultdict
from datetime import datetime, timedelta, timezone

import build_universal_factor_zoo_v14_neutral_panel_v1 as base

_CACHE_MONTH=None
_TIME_CACHE={}
_DAY_CACHE={}


def _reset_cache_if_needed(anchor):
    global _CACHE_MONTH,_TIME_CACHE,_DAY_CACHE
    d=datetime.fromtimestamp(anchor/1000,tz=timezone.utc)
    key=(d.year,d.month)
    if key!=_CACHE_MONTH:
        _CACHE_MONTH=key
        _TIME_CACHE={}
        _DAY_CACHE={}


def _cached_indexes(sym,bars,anchor):
    _reset_cache_if_needed(anchor)
    if sym not in _TIME_CACHE:
        _TIME_CACHE[sym]=[b.t for b in bars]
        days=defaultdict(lambda:[0,0.0])
        for b in bars:
            d=datetime.fromtimestamp(b.t/1000,tz=timezone.utc).date()
            days[d][0]+=1; days[d][1]+=b.qv
        _DAY_CACHE[sym]=dict(days)
    return _TIME_CACHE[sym],_DAY_CACHE[sym]


def _daily_liquidity_cached(daymap,anchor):
    ad=datetime.fromtimestamp(anchor/1000,tz=timezone.utc).date()
    sums=[]
    for days_ago in range(1,8):
        d=ad-timedelta(days=days_ago)
        count,total=daymap.get(d,(0,0.0))
        if count<23: return None
        sums.append(total)
    return statistics.median(sums) if len(sums)==7 else None


def primitive_row_aligned(sym,bars,anchor):
    times,daymap=_cached_indexes(sym,bars,anchor)
    w7=base.window(bars,times,anchor,168)
    if len(w7)<160: return None
    # Preregistered minimum causal history is a true 168h span.
    if not w7 or w7[0].t>anchor-168*base.HOUR_MS: return None
    liq=_daily_liquidity_cached(daymap,anchor)
    if liq is None: return None

    # 169 bars are only for causal close-to-close return baselines; eligibility
    # remains the preregistered 168h / 95% completeness rule.
    hist=base.window(bars,times,anchor,169)
    by_t={b.t:b for b in hist}
    last=by_t.get(anchor-base.HOUR_MS)
    if last is None or last.c<=0: return None

    def ww(h): return base.window(bars,times,anchor,h)
    def range_ret(xs):
        if not xs: return None
        lo=min(x.l for x in xs); hi=max(x.h for x in xs)
        return hi/lo-1.0 if lo>0 else None
    def dist_high(xs):
        if not xs: return None
        hi=max(x.h for x in xs); return last.c/hi-1.0 if hi>0 else None
    def dist_low(xs):
        if not xs: return None
        lo=min(x.l for x in xs); return last.c/lo-1.0 if lo>0 else None
    def qv(h): return sum(x.qv for x in ww(h))
    def rv(h):
        xs=ww(h); rets=[]
        for a,b in zip(xs,xs[1:]):
            if a.c>0 and b.c>0: rets.append(math.log(b.c/a.c))
        sd=base.safe_stdev(rets)
        return sd*math.sqrt(24) if sd is not None else None

    q6=qv(6); q24=qv(24); q7=qv(168)
    return {
      "anchor_t":anchor,"symbol":sym,"median_daily_quotevol_7d":liq,
      "ret_1h":base.ret_feature(by_t,anchor,1),"ret_6h":base.ret_feature(by_t,anchor,6),"ret_24h":base.ret_feature(by_t,anchor,24),
      "ret_72h":base.ret_feature(by_t,anchor,72),"ret_7d":base.ret_feature(by_t,anchor,168),
      "realized_vol_24h":rv(24),"realized_vol_7d":rv(168),
      "range_24h":range_ret(ww(24)),"range_7d":range_ret(ww(168)),
      "distance_to_24h_high":dist_high(ww(24)),"distance_to_24h_low":dist_low(ww(24)),
      "distance_to_7d_high":dist_high(ww(168)),"distance_to_7d_low":dist_low(ww(168)),
      "atr14_1h_pct":base.atr14_pct(by_t,anchor),"quotevol_6h":q6,"quotevol_24h":q24,"quotevol_7d":q7,
      "quotevol_6h_vs_7d_mean6h":(q6/(q7/28.0)) if q7>0 else None,
      "trailing_7d_bar_count":len(w7),
    }


if __name__=="__main__":
    base.primitive_row=primitive_row_aligned
    base.main()
