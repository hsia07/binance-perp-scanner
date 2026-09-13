#!/usr/bin/env python3
from __future__ import annotations

import urllib.parse
import build_universal_factor_zoo_v14_final_neutral_panel_v1 as base


def q(x: str) -> str:
    return urllib.parse.quote(str(x), safe='')


def download_period(sym, ym):
    bars = []; hits = misses = bytes_n = 0
    if ym == '2026-03':
        for day in base.march_days():
            fn = f'{sym}-1h-{day}.zip'
            raw = base.http_get(f'{base.DAILY}/{q(sym)}/1h/{q(fn)}')
            if raw is None:
                misses += 1
                continue
            hits += 1; bytes_n += len(raw); bars.extend(base.parse_1h_zip(raw))
    else:
        fn = f'{sym}-1h-{ym}.zip'
        raw = base.http_get(f'{base.MONTHLY}/{q(sym)}/1h/{q(fn)}')
        if raw is None:
            misses += 1
        else:
            hits += 1; bytes_n += len(raw); bars.extend(base.parse_1h_zip(raw))
    dd = {b.t: b for b in bars if b.t < base.END_MS}
    bars = [dd[t] for t in sorted(dd)]
    return sym, bars, {'symbol': sym, 'month': ym, 'hits': hits, 'misses': misses, 'bytes': bytes_n, 'rows': len(bars)}


if __name__ == '__main__':
    base.download_period = download_period
    base.main()
