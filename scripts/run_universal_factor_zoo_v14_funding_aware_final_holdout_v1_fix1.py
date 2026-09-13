#!/usr/bin/env python3
from __future__ import annotations

import urllib.parse
import run_universal_factor_zoo_v14_funding_aware_final_holdout_v1 as base


def q(x: str) -> str:
    return urllib.parse.quote(str(x), safe='')


def funding_url(sym, key):
    fn = f'{sym}-fundingRate-{key}.zip'
    tier = 'monthly' if len(key) == 7 else 'daily'
    return f'{base.BASE}/{tier}/fundingRate/{q(sym)}/{q(fn)}'


def metrics_url(sym, day):
    fn = f'{sym}-metrics-{day}.zip'
    return f'{base.BASE}/daily/metrics/{q(sym)}/{q(fn)}'


def kline15_url(sym, key):
    fn = f'{sym}-15m-{key}.zip'
    tier = 'monthly' if len(key) == 7 else 'daily'
    return f'{base.BASE}/{tier}/klines/{q(sym)}/15m/{q(fn)}'


if __name__ == '__main__':
    base.funding_url = funding_url
    base.metrics_url = metrics_url
    base.kline15_url = kline15_url
    base.main()
