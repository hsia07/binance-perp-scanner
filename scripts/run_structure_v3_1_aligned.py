#!/usr/bin/env python3
"""Launch v3.1 with UTC-aligned completed HTF aggregation."""
from __future__ import annotations

from collections import defaultdict

import backtest_structure_confluence_v3_1 as v31
from backtest_structure_confluence_v2 import Bar

BASE_MS=15*60*1000


def aggregate_completed_aligned(bars, factor, before_t):
    """Aggregate 15m bars to canonical UTC boundaries and use only complete bars ending <= before_t."""
    tf_ms=factor*BASE_MS
    buckets=defaultdict(list)
    for b in bars:
        bucket=(b.t//tf_ms)*tf_ms
        buckets[bucket].append(b)
    out=[]
    for start in sorted(buckets):
        chunk=sorted(buckets[start],key=lambda x:x.t)
        if start+tf_ms>before_t:
            continue
        expected=[start+i*BASE_MS for i in range(factor)]
        if len(chunk)!=factor or [x.t for x in chunk]!=expected:
            continue
        out.append(Bar(start,chunk[0].o,max(x.h for x in chunk),min(x.l for x in chunk),
                       chunk[-1].c,sum(x.v for x in chunk),sum(x.qv for x in chunk)))
    return out

v31.aggregate_completed=aggregate_completed_aligned

if __name__=="__main__":
    # Intentionally research-only; this process has no exchange order path.
    v31.main()
