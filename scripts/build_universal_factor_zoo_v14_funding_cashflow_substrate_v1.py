#!/usr/bin/env python3
from __future__ import annotations

import csv
import io
import json
import math
import time
import urllib.error
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import numpy as np
import pandas as pd

SPEC_PATH = Path('research_specs/universal_factor_zoo_v14_funding_cashflow_substrate_v1.json')
PATH_DIR = Path('path')
OUT = Path('backtest_results/universal_factor_zoo_v14_funding_cashflow_substrate_v1')
BASE_URL = 'https://data.binance.vision/data/futures/um'
UA = {'User-Agent': 'universal-factor-zoo-v14-funding-cashflow-substrate-v1/1.0'}
WORKERS = 32
HOUR_MS = 3600 * 1000
STEP_MS = 15 * 60 * 1000


def months_between(a: str, b: str):
    ay, am = map(int, a.split('-')); by, bm = map(int, b.split('-'))
    out = []
    y, m = ay, am
    while (y, m) <= (by, bm):
        out.append(f'{y:04d}-{m:02d}')
        m += 1
        if m == 13:
            y += 1; m = 1
    return out


def get(url: str, retries: int = 6):
    err = None
    for i in range(retries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=45) as r:
                return r.read(), True
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None, False
            err = e
        except Exception as e:
            err = e
        if i < retries - 1:
            time.sleep(min(8.0, 0.5 * (2 ** i)))
    raise RuntimeError(f'download failed after retries: {url}: {err!r}')


def funding_url(symbol: str, key: str):
    if len(key) == 7:
        return f'{BASE_URL}/monthly/fundingRate/{symbol}/{symbol}-fundingRate-{key}.zip'
    return f'{BASE_URL}/daily/fundingRate/{symbol}/{symbol}-fundingRate-{key}.zip'


def parse_zip(raw):
    if raw is None:
        return []
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        names = [n for n in z.namelist() if not n.endswith('/')]
        if not names:
            return []
        text = z.read(names[0]).decode('utf-8-sig', errors='replace')
    rr = [r for r in csv.reader(io.StringIO(text)) if r]
    if not rr:
        return []
    head = rr[0]
    out = []
    for row in rr[1:]:
        r = dict(zip(head, row))
        try:
            t = int(float(r['calc_time']))
            rate = float(r['last_funding_rate'])
        except Exception:
            continue
        if math.isfinite(rate):
            out.append((t, rate))
    return out


def fetch_one(symbol: str, key: str):
    raw, exists = get(funding_url(symbol, key))
    return symbol, key, exists, parse_zip(raw) if exists else []


def tag(m: float):
    return str(float(m)).replace('.', 'p')


def main():
    spec = json.loads(SPEC_PATH.read_text(encoding='utf-8'))
    assert spec['status'] == 'PREREGISTERED_BEFORE_BUILD'
    assert spec['strategy_selection_performed'] is False
    assert spec['final_holdout_read'] is False

    holds = [int(x) for x in spec['precomputed_endpoints']['hold_hours']]
    mults = [float(x) for x in spec['precomputed_endpoints']['barrier_atr_multiples']]
    barrier_cols = [f'{side}_{tag(m)}atr_first_bar' for side in ('up', 'down') for m in mults]
    usecols = ['anchor_t', 'symbol'] + barrier_cols
    shards = sorted(PATH_DIR.glob('path_shard_*.csv.gz'))
    assert len(shards) == 4, len(shards)
    d = pd.concat([pd.read_csv(p, usecols=usecols) for p in shards], ignore_index=True)
    expected = int(spec['locked_parent']['rows_expected'])
    assert len(d) == expected
    assert not d.duplicated(['anchor_t', 'symbol']).any()
    d.sort_values(['anchor_t', 'symbol'], kind='mergesort', inplace=True)
    d.reset_index(drop=True, inplace=True)

    t = pd.to_numeric(d['anchor_t'], errors='raise').to_numpy(np.int64)
    symbols = d['symbol'].astype(str).to_numpy()
    unique_symbols = sorted(set(symbols))

    src = spec['source']
    keys = months_between(src['monthly_archives']['start'], src['monthly_archives']['end']) + list(src['daily_archives_allowed_after_monthly_boundary'])
    forbidden = set(src['forbidden_monthly_archives'])
    assert not forbidden.intersection(keys)

    events = {s: [] for s in unique_symbols}
    coverage = {s: set() for s in unique_symbols}
    total = len(unique_symbols) * len(keys)
    print(f'Funding archive requests: {total}', flush=True)
    done = 0
    existing = 0
    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        futs = [ex.submit(fetch_one, s, k) for s in unique_symbols for k in keys]
        for fut in as_completed(futs):
            s, k, exists, rows = fut.result()
            if exists:
                existing += 1
                coverage[s].add(k)
                events[s].extend(rows)
            done += 1
            if done % 500 == 0:
                print(f'Funding archives {done}/{total}', flush=True)

    times = {}
    prefixes = {}
    event_rows = 0
    for s in unique_symbols:
        by_t = {}
        for tt, rr in events[s]:
            if tt in by_t and abs(by_t[tt] - rr) > 1e-15:
                raise AssertionError(f'conflicting funding rate at same timestamp: {s} {tt}')
            by_t[tt] = rr
        z = sorted(by_t.items())
        tt = np.asarray([x[0] for x in z], dtype=np.int64)
        rr = np.asarray([x[1] for x in z], dtype=np.float64)
        times[s] = tt
        prefixes[s] = np.r_[0.0, np.cumsum(rr, dtype=np.float64)]
        event_rows += len(z)
    print(f'Funding event rows: {event_rows}', flush=True)

    final_ms = int(pd.Timestamp(spec['archive_boundary']['final_holdout_start']).timestamp() * 1000)
    allowed_daily = set(src['daily_archives_allowed_after_monthly_boundary'])
    sid_map = {s: i for i, s in enumerate(unique_symbols)}
    sid = np.fromiter((sid_map[s] for s in symbols), dtype=np.int32, count=len(symbols))

    def coverage_ok(symbol: str, starts: np.ndarray, ends: np.ndarray):
        out = np.ones(len(starts), dtype=bool)
        cov = coverage[symbol]
        sdt = pd.to_datetime(starts, unit='ms', utc=True)
        edt = pd.to_datetime(ends, unit='ms', utc=True)
        sm = sdt.strftime('%Y-%m').to_numpy()
        em = edt.strftime('%Y-%m').to_numpy()
        for m in np.unique(sm):
            if m <= src['monthly_archives']['end'] and m not in cov:
                out[sm == m] = False
        for m in np.unique(em):
            if m <= src['monthly_archives']['end'] and m not in cov:
                out[em == m] = False
        cross_sep = em == '2025-09'
        if np.any(cross_sep) and not allowed_daily.issubset(cov):
            out[cross_sep] = False
        out &= ends < final_ms
        return out

    def funding_sum_to(ends: np.ndarray, endpoint_valid: np.ndarray):
        out = np.full(len(d), np.nan, dtype=np.float64)
        for i, s in enumerate(unique_symbols):
            rows = np.flatnonzero((sid == i) & endpoint_valid)
            if not len(rows):
                continue
            starts = t[rows]
            er = ends[rows]
            ok = coverage_ok(s, starts, er)
            if not np.any(ok):
                continue
            rr = rows[ok]
            st = t[rr]
            en = ends[rr]
            tt = times[s]
            pref = prefixes[s]
            a = np.searchsorted(tt, st, side='right')
            b = np.searchsorted(tt, en, side='right')
            out[rr] = pref[b] - pref[a]
        return out

    out = pd.DataFrame({'anchor_t': t, 'symbol': symbols})
    endpoint_cols = []

    for h in holds:
        name = f'funding_rate_sum_hold_{h}h'
        ends = t + h * HOUR_MS
        valid = ends < final_ms
        out[name] = funding_sum_to(ends, valid)
        endpoint_cols.append(name)
        print(name, 'known', int(out[name].notna().sum()), flush=True)

    for side in ('up', 'down'):
        for m in mults:
            pc = f'{side}_{tag(m)}atr_first_bar'
            bars = pd.to_numeric(d[pc], errors='coerce').to_numpy(np.float64)
            valid = np.isfinite(bars) & (bars >= 0)
            ends = np.zeros(len(d), dtype=np.int64)
            if np.any(valid):
                ends[valid] = t[valid] + bars[valid].astype(np.int64) * STEP_MS
            valid &= ends < final_ms
            name = f'funding_rate_sum_{side}_{tag(m)}atr_first_hit'
            out[name] = funding_sum_to(ends, valid)
            endpoint_cols.append(name)
            print(name, 'known', int(out[name].notna().sum()), flush=True)

    assert len(endpoint_cols) == int(spec['precomputed_endpoints']['expected_funding_sum_columns']) == 16
    assert len(out) == expected
    assert not out.duplicated(['anchor_t', 'symbol']).any()
    assert int(out['anchor_t'].max()) < final_ms

    OUT.mkdir(parents=True, exist_ok=True)
    data_path = OUT / 'funding_cashflow_substrate.csv.gz'
    out.to_csv(data_path, index=False, compression='gzip')

    known = {c: int(out[c].notna().sum()) for c in endpoint_cols}
    zero = {c: int((out[c] == 0).fillna(False).sum()) for c in endpoint_cols}
    summary = {
        'version': spec['version'],
        'status': 'PASS',
        'rows': len(out),
        'unique_keys': int(out[['anchor_t', 'symbol']].drop_duplicates().shape[0]),
        'symbols': len(unique_symbols),
        'funding_archive_requests': total,
        'funding_archives_existing': existing,
        'funding_archives_missing': total - existing,
        'funding_event_rows': event_rows,
        'funding_sum_columns': endpoint_cols,
        'funding_sum_known_rows': known,
        'funding_sum_zero_rows': zero,
        'strategy_selection_performed': False,
        'future_return_or_strategy_label_inputs_used': False,
        'final_holdout_read': False,
        'maximum_anchor_t': int(out['anchor_t'].max()),
    }
    (OUT / 'summary.json').write_text(json.dumps(summary, indent=2, sort_keys=True), encoding='utf-8')
    report = [
        '# Universal Factor Zoo v14 — Funding Cashflow Substrate v1',
        '',
        '**Status: PASS**',
        f'- rows: {len(out)}',
        f'- symbols: {len(unique_symbols)}',
        f'- funding events: {event_rows}',
        f'- endpoint columns: {len(endpoint_cols)}',
        '- strategy selection performed: false',
        '- Final Holdout read: false',
        '- missing required archive coverage remains NaN; zero is emitted only with known coverage.',
    ]
    (OUT / 'REPORT.md').write_text('\n'.join(report) + '\n', encoding='utf-8')
    print(json.dumps(summary, indent=2, sort_keys=True), flush=True)


if __name__ == '__main__':
    main()
