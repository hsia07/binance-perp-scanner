#!/usr/bin/env python3
"""Alignment-only runner for neutral_panel_v1.

The preregistered 7d return uses the last completed 1h close at an anchor and the
completed close 168h earlier. That requires retaining one extra hourly bar for
the baseline close. No universe rule, feature family, threshold, or selection
rule is changed here.
"""
from __future__ import annotations

import math

import build_universal_factor_zoo_v14_neutral_panel_v1 as base


def primitive_row_aligned(sym,bars,anchor):
    times=[b.t for b in bars]
    w7=base.window(bars,times,anchor,168)
    if len(w7)<160: return None
    # Preregistered minimum causal history is a true 168h span. The first retained
    # bar must therefore begin no later than anchor-168h; 95% completeness handles
    # occasional missing bars inside that span.
    if not w7 or w7[0].t>anchor-168*base.HOUR_MS: return None
    liq=base.daily_liquidity(bars,anchor)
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
