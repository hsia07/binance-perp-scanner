#!/usr/bin/env python3
from __future__ import annotations

import bisect
import csv
import glob
import io
import json
import math
import time
import urllib.error
import urllib.request
import zipfile
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path
import heapq

import numpy as np
import pandas as pd

SPEC_PATH = Path('research_specs/universal_factor_zoo_v14_funding_aware_final_holdout_v1.json')
FACTOR_PATH = Path('factor/oi_positioning_factor_panel.csv.gz')
NEUTRAL_PATH = Path('neutral/final_neutral_panel.csv.gz')
OUT = Path('backtest_results/universal_factor_zoo_v14_funding_aware_final_holdout_v1')
BASE = 'https://data.binance.vision/data/futures/um'
UA = {'User-Agent': 'universal-factor-zoo-v14-funding-aware-final-holdout-v1/1.0'}
HOUR_MS = 3600 * 1000
STEP_MS = 15 * 60 * 1000
START_MS = int(datetime(2025, 9, 13, tzinfo=timezone.utc).timestamp() * 1000)
END_MS = int(datetime(2026, 3, 13, tzinfo=timezone.utc).timestamp() * 1000)
TRAIN_START_MS = int(datetime(2023, 9, 13, tzinfo=timezone.utc).timestamp() * 1000)
TRAIN_END_MS = int(datetime(2024, 9, 1, tzinfo=timezone.utc).timestamp() * 1000)
WORKERS = 40


def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def find_one(root, name='summary.json'):
    z = glob.glob(str(Path(root) / '**' / name), recursive=True)
    if len(z) != 1:
        raise RuntimeError(f'expected one {name} under {root}, got {z}')
    return Path(z[0])


def get(url, retries=7):
    err = None
    for i in range(retries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r:
                return r.read(), True
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None, False
            err = e
        except Exception as e:
            err = e
        if i < retries - 1:
            time.sleep(min(10.0, 0.5 * (2 ** i)))
    raise RuntimeError(f'GET failed: {url}: {err!r}')


def parse_zip_csv(raw):
    if raw is None:
        return []
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        names = [n for n in z.namelist() if not n.endswith('/')]
        if not names:
            return []
        rr = [r for r in csv.reader(io.StringIO(z.read(names[0]).decode('utf-8-sig', errors='replace'))) if r]
    return rr


def months(a, b):
    ay, am = map(int, a.split('-')); by, bm = map(int, b.split('-')); out = []
    y, m = ay, am
    while (y, m) <= (by, bm):
        out.append(f'{y:04d}-{m:02d}'); m += 1
        if m == 13:
            y += 1; m = 1
    return out


def march_days():
    d = datetime(2026, 3, 1, tzinfo=timezone.utc); e = datetime(2026, 3, 13, tzinfo=timezone.utc); out = []
    while d < e:
        out.append(d.strftime('%Y-%m-%d')); d += timedelta(days=1)
    return out


def dt_date(t):
    return datetime.fromtimestamp(t/1000, tz=timezone.utc).strftime('%Y-%m-%d')


def dt_month(t):
    return datetime.fromtimestamp(t/1000, tz=timezone.utc).strftime('%Y-%m')


def required_funding_keys(lo, hi_exclusive):
    if hi_exclusive <= lo:
        return []
    out = []
    cur = datetime.fromtimestamp(lo/1000, tz=timezone.utc).date()
    last = datetime.fromtimestamp((hi_exclusive-1)/1000, tz=timezone.utc).date()
    seen = set()
    while cur <= last:
        if cur.year == 2026 and cur.month == 3:
            k = cur.strftime('%Y-%m-%d')
        else:
            k = cur.strftime('%Y-%m')
        if k not in seen:
            out.append(k); seen.add(k)
        cur += timedelta(days=1)
    return out


def funding_url(sym, key):
    if len(key) == 7:
        return f'{BASE}/monthly/fundingRate/{sym}/{sym}-fundingRate-{key}.zip'
    return f'{BASE}/daily/fundingRate/{sym}/{sym}-fundingRate-{key}.zip'


def parse_funding(raw):
    rr = parse_zip_csv(raw)
    if not rr:
        return []
    head = rr[0]; out = []
    for row in rr[1:]:
        r = dict(zip(head, row))
        try:
            t = int(float(r['calc_time'])); v = float(r['last_funding_rate'])
        except Exception:
            continue
        if math.isfinite(v) and t < END_MS:
            out.append((t, v))
    return out


def fetch_funding(sym, key):
    raw, ok = get(funding_url(sym, key))
    return sym, key, ok, parse_funding(raw) if ok else []


def load_funding(symbols):
    keys = months('2025-09', '2026-02') + march_days()
    events = {s: [] for s in symbols}; coverage = {s: set() for s in symbols}
    total = len(symbols) * len(keys); done = existing = 0
    print(f'funding archive requests={total}', flush=True)
    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        futs = [ex.submit(fetch_funding, s, k) for s in symbols for k in keys]
        for fut in as_completed(futs):
            s, k, ok, rows = fut.result(); done += 1
            if ok:
                existing += 1; coverage[s].add(k); events[s].extend(rows)
            if done % 500 == 0 or done == total:
                print(f'funding {done}/{total}', flush=True)
    ft = {}; fp = {}
    for s in symbols:
        dd = {}
        for t, v in events[s]:
            if t in dd and abs(dd[t]-v) > 1e-15:
                raise RuntimeError(f'conflicting funding {s} {t}')
            dd[t] = v
        z = sorted(dd.items()); tt = np.asarray([x[0] for x in z], np.int64); vv = np.asarray([x[1] for x in z], np.float64)
        ft[s] = tt; fp[s] = np.r_[0.0, np.cumsum(vv, dtype=np.float64)]
    return ft, fp, coverage, {'requests': total, 'existing': existing, 'missing': total-existing}


def coverage_ok(coverage, sym, lo, hi_exclusive):
    return all(k in coverage[sym] for k in required_funding_keys(lo, hi_exclusive))


def funding_sum(ft, fp, coverage, sym, lo, hi, include_hi, require_event=False):
    # lower endpoint is always strict. Feature uses hi exclusive; cashflow uses hi inclusive.
    hi_excl_for_coverage = hi + 1 if include_hi else hi
    if not coverage_ok(coverage, sym, lo, hi_excl_for_coverage):
        return math.nan
    tt = ft[sym]; pref = fp[sym]
    a = np.searchsorted(tt, lo, side='right')
    b = np.searchsorted(tt, hi, side='right' if include_hi else 'left')
    if require_event and b <= a:
        return math.nan
    return float(pref[b] - pref[a])


def parse_create_time(s):
    s = str(s).strip()
    try:
        dt = datetime.fromisoformat(s.replace('Z', '+00:00'))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        else:
            dt = dt.astimezone(timezone.utc)
        return int(dt.timestamp()*1000)
    except Exception:
        return int(datetime.strptime(s, '%Y-%m-%d %H:%M:%S').replace(tzinfo=timezone.utc).timestamp()*1000)


def metrics_url(sym, day):
    return f'{BASE}/daily/metrics/{sym}/{sym}-metrics-{day}.zip'


def fetch_metrics(sym, day):
    raw, ok = get(metrics_url(sym, day)); out = []
    if ok:
        rr = parse_zip_csv(raw)
        if rr:
            head = rr[0]
            for row in rr[1:]:
                r = dict(zip(head, row))
                try:
                    t = parse_create_time(r['create_time']); oi = float(r['sum_open_interest']); taker = float(r['sum_taker_long_short_vol_ratio'])
                except Exception:
                    continue
                if math.isfinite(oi) and math.isfinite(taker):
                    out.append((t, oi, taker))
    return sym, day, ok, out


def needed_metric_days(rows):
    tasks = set()
    for r in rows.itertuples(index=False):
        a = int(r.anchor_t)
        for target in (a-1, a-72*HOUR_MS):
            tasks.add((str(r.symbol), dt_date(target)))
            tasks.add((str(r.symbol), dt_date(target-10*60*1000)))
    return sorted(tasks)


def load_metrics(rows):
    tasks = needed_metric_days(rows); bysym = defaultdict(list); coverage = set(); done = 0
    print(f'metrics archive requests={len(tasks)}', flush=True)
    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        futs = [ex.submit(fetch_metrics, s, d) for s, d in tasks]
        for fut in as_completed(futs):
            s, d, ok, z = fut.result(); done += 1
            if ok:
                coverage.add((s, d)); bysym[s].extend(z)
            if done % 500 == 0 or done == len(tasks):
                print(f'metrics {done}/{len(tasks)}', flush=True)
    for s in list(bysym):
        dd = {x[0]: x for x in bysym[s]}; bysym[s] = [dd[t] for t in sorted(dd)]
    return bysym, coverage, {'requests': len(tasks), 'existing': len(coverage), 'missing': len(tasks)-len(coverage)}


def latest_metric(arr, target, max_age=10*60*1000):
    if not arr:
        return None
    ts = [x[0] for x in arr]
    i = bisect.bisect_right(ts, target)-1
    if i < 0:
        return None
    x = arr[i]; age = target-x[0]
    return x if 0 <= age <= max_age else None


def add_metrics(df, bysym):
    tak = np.full(len(df), np.nan, np.float64); oi72 = np.full(len(df), np.nan, np.float64)
    for i, r in enumerate(df.itertuples(index=False)):
        a = int(r.anchor_t); arr = bysym.get(str(r.symbol), [])
        cur = latest_metric(arr, a-1); old = latest_metric(arr, a-72*HOUR_MS)
        if cur is not None:
            tak[i] = cur[2]
        if cur is not None and old is not None and old[1] != 0:
            oi72[i] = cur[1]/old[1]-1.0
    df = df.copy(); df['taker_long_short_ratio_last'] = tak; df['open_interest_change_72h'] = oi72
    return df


def kline15_url(sym, key):
    if len(key) == 7:
        return f'{BASE}/monthly/klines/{sym}/15m/{sym}-15m-{key}.zip'
    return f'{BASE}/daily/klines/{sym}/15m/{sym}-15m-{key}.zip'


def parse_15m(raw):
    rr = parse_zip_csv(raw); out = []
    if not rr:
        return out
    if rr[0] and rr[0][0].replace('.', '', 1).isdigit():
        rows = rr
    else:
        rows = rr[1:]
    for x in rows:
        if len(x) < 5:
            continue
        try:
            t = int(float(x[0])); o,h,l,c = map(float, x[1:5])
        except Exception:
            continue
        if START_MS <= t < END_MS:
            out.append((t,o,h,l,c))
    return out


def fetch_15m(sym, key):
    raw, ok = get(kline15_url(sym, key)); return sym, key, ok, parse_15m(raw) if ok else []


def path_key(anchor):
    d = datetime.fromtimestamp(anchor/1000, tz=timezone.utc)
    return d.strftime('%Y-%m-%d') if (d.year, d.month) == (2026,3) else d.strftime('%Y-%m')


def load_paths(rows):
    tasks = sorted({(str(r.symbol), path_key(int(r.anchor_t))) for r in rows.itertuples(index=False)})
    bysym = defaultdict(dict); coverage = set(); done = 0
    print(f'15m path archive requests={len(tasks)}', flush=True)
    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        futs = [ex.submit(fetch_15m, s, k) for s,k in tasks]
        for fut in as_completed(futs):
            s,k,ok,z = fut.result(); done += 1
            if ok:
                coverage.add((s,k)); bysym[s].update({x[0]: x for x in z})
            if done % 200 == 0 or done == len(tasks):
                print(f'15m {done}/{len(tasks)}', flush=True)
    return bysym, coverage, {'requests': len(tasks), 'existing': len(coverage), 'missing': len(tasks)-len(coverage)}


def q32(v, mask, q):
    x = np.asarray(v, dtype=np.float32)[mask]; x = x[np.isfinite(x)]
    return float(np.quantile(x, q)) if len(x) else math.nan


def frozen_thresholds():
    cols = ['anchor_t','realized_funding_sum_72h','quotevol_6h_vs_7d_mean6h','ret_6h_percentile','taker_long_short_ratio_last','distance_to_7d_low','ret_7d_percentile','open_interest_change_72h']
    f = pd.read_csv(FACTOR_PATH, usecols=cols)
    t = pd.to_numeric(f.anchor_t, errors='raise').to_numpy(np.int64); tr = (t>=TRAIN_START_MS)&(t<TRAIN_END_MS)
    raw = {c: pd.to_numeric(f[c], errors='coerce').to_numpy(np.float32) for c in cols if c != 'anchor_t'}
    neg_taker = -raw['taker_long_short_ratio_last']
    th = {
        'funding72_q10': q32(raw['realized_funding_sum_72h'], tr, .1),
        'quotevol6_vs7_med': q32(raw['quotevol_6h_vs_7d_mean6h'], tr, .5),
        'ret6pct_med': q32(raw['ret_6h_percentile'], tr, .5),
        'neg_taker_q30': q32(neg_taker, tr, .3),
        'distance7low_q90': q32(raw['distance_to_7d_low'], tr, .9),
        'ret7pct_med': q32(raw['ret_7d_percentile'], tr, .5),
        'oi72_med': q32(raw['open_interest_change_72h'], tr, .5),
    }
    if not all(math.isfinite(x) for x in th.values()):
        raise RuntimeError(f'nonfinite frozen threshold {th}')
    return th


def finite(x):
    return np.isfinite(x)


def prefilter(neutral, th, ft, fp, fcov):
    n = neutral.copy(); f72 = np.full(len(n), np.nan, np.float64)
    for i,r in enumerate(n.itertuples(index=False)):
        a = int(r.anchor_t); s = str(r.symbol)
        f72[i] = funding_sum(ft, fp, fcov, s, a-72*HOUR_MS, a, include_hi=False, require_event=True)
    n['realized_funding_sum_72h'] = f72
    f = np.asarray(f72, np.float32)
    qv = pd.to_numeric(n.quotevol_6h_vs_7d_mean6h, errors='coerce').to_numpy(np.float32)
    r6 = pd.to_numeric(n.ret_6h_percentile, errors='coerce').to_numpy(np.float32)
    dist = pd.to_numeric(n.distance_to_7d_low, errors='coerce').to_numpy(np.float32)
    c1 = finite(f) & (f <= th['funding72_q10'])
    pa = finite(qv) & (qv >= th['quotevol6_vs7_med']); pb = finite(r6) & (r6 <= th['ret6pct_med'])
    c2 = pa | pb
    c4 = finite(dist) & (dist >= th['distance7low_q90'])
    mask = c1 & c2 & c4
    return n, mask


def fullmask(df, pre, th):
    tak = pd.to_numeric(df.taker_long_short_ratio_last, errors='coerce').to_numpy(np.float32)
    oi = pd.to_numeric(df.open_interest_change_72h, errors='coerce').to_numpy(np.float32)
    r7 = pd.to_numeric(df.ret_7d_percentile, errors='coerce').to_numpy(np.float32)
    neg = -tak
    c3 = finite(neg) & (neg >= th['neg_taker_q30'])
    c5a = finite(r7) & (r7 <= th['ret7pct_med']); c5b = finite(oi) & (oi >= th['oi72_med'])
    return np.asarray(pre, bool) & c3 & c5a & c5b


def decode_outcomes(rows, paths, pathcov, ft, fp, fcov):
    rs = np.full(len(rows), np.nan, np.float64); dur = np.zeros(len(rows), np.int16); why = Counter()
    for i,r in enumerate(rows.itertuples(index=False)):
        a = int(r.anchor_t); s = str(r.symbol); atr = float(r.atr14_1h_pct)
        if not math.isfinite(atr) or atr <= 0:
            why['bad_atr'] += 1; continue
        key = path_key(a)
        if (s,key) not in pathcov:
            why['missing_path_archive'] += 1; continue
        seq = [paths.get(s, {}).get(a+j*STEP_MS) for j in range(12)]
        if any(x is None for x in seq):
            why['incomplete_3h_path'] += 1; continue
        entry = seq[0][1]
        if not math.isfinite(entry) or entry <= 0:
            why['bad_entry'] += 1; continue
        up = entry*(1+2.0*atr); dn = entry*(1-2.0*atr); sb = tb = None
        for j,b in enumerate(seq,1):
            if sb is None and b[2] >= up: sb = j
            if tb is None and b[3] <= dn: tb = j
            if sb is not None and tb is not None: break
        sh = sb is not None and sb <= 12; thit = tb is not None and tb <= 12
        adverse = sh and (not thit or sb <= tb); profit = thit and (not sh or tb < sb)
        den = 2.0*atr
        if adverse:
            d = int(sb); price_r = -1.0 - 0.002/den
        elif profit:
            d = int(tb); price_r = 1.0 - 0.002/den
        else:
            d = 12; ret3 = seq[-1][4]/entry - 1.0; price_r = -ret3/den - 0.002/den
        exit_t = a + d*STEP_MS
        fund = funding_sum(ft, fp, fcov, s, a, exit_t, include_hi=True, require_event=False)
        if not math.isfinite(fund):
            why['missing_funding_coverage'] += 1; continue
        rs[i] = price_r + fund/den; dur[i] = d; why['valid'] += 1
    return rs, dur, dict(why)


def pf(vals):
    w = float(vals[vals>0].sum()); l = -float(vals[vals<0].sum())
    if l <= 1e-12:
        return 999.0 if w > 0 else 0.0
    return min(999.0, w/l)


def maxdd(vals):
    if not len(vals): return 0.0
    eq = np.cumsum(vals, dtype=np.float64); peak = np.maximum.accumulate(np.r_[0.0, eq])[:-1]
    return float(np.max(peak-eq))


def portfolio(rows, rs, dur):
    if len(rows) == 0:
        return np.asarray([], np.int64)
    liq32 = pd.to_numeric(rows.median_daily_quotevol_7d, errors='coerce').to_numpy(np.float32)
    order = sorted(range(len(rows)), key=lambda i: (int(rows.iloc[i].anchor_t), -float(liq32[i]) if math.isfinite(float(liq32[i])) else math.inf, str(rows.iloc[i].symbol)))
    chosen = []; heap = []; active = set(); i = 0
    while i < len(order):
        t = int(rows.iloc[order[i]].anchor_t)
        while heap and heap[0][0] <= t:
            _, sy = heapq.heappop(heap); active.discard(sy)
        j = i+1
        while j < len(order) and int(rows.iloc[order[j]].anchor_t) == t:
            j += 1
        want = min(3, max(0, 5-len(heap))); added = 0
        for oi in order[i:j]:
            if added >= want: break
            sy = str(rows.iloc[oi].symbol)
            if sy in active or not math.isfinite(float(rs[oi])) or int(dur[oi]) <= 0:
                continue
            chosen.append(oi); heapq.heappush(heap, (t+int(dur[oi])*STEP_MS, sy)); active.add(sy); added += 1
        i = j
    return np.asarray(chosen, np.int64)


def metrics(rows, rs, chosen):
    complexity = 7
    if len(chosen) == 0:
        return {'n':0,'effective_anchor_count':0,'expectancy_r':-999.0,'lcb_expectancy_r':-999.0,'worst_cost_expectancy_r':-999.0,'profit_factor':0.0,'max_drawdown_r':999.0,'positive_month_fraction':0.0,'max_symbol_trade_share':1.0,'complexity':complexity,'score':-999.0,'noise_gene_count':0}
    vals = rs[chosen].astype(np.float64); rr = rows.iloc[chosen].reset_index(drop=True)
    anchors = rr.anchor_t.to_numpy(np.int64); unique, st = np.unique(anchors, return_index=True); sums = np.add.reduceat(vals, st); cnt = np.diff(np.r_[st, len(vals)]); cl = sums/cnt; ne = len(cl)
    shr = float(cl.sum()/(ne+30)); sd = float(cl.std(ddof=1)) if ne >= 2 else max(abs(float(cl[0])),1.0); lcb = shr-sd/math.sqrt(max(1,ne))
    exp = float(vals.mean()); P = pf(vals); dd = maxdd(vals)
    mons = pd.to_datetime(anchors, unit='ms', utc=True).strftime('%Y-%m').to_numpy(); pos = float(np.mean([vals[mons==m].sum()>0 for m in np.unique(mons)]))
    counts = Counter(rr.symbol.astype(str)); share = max(counts.values())/len(vals)
    score = 2*lcb + .5*exp + .1*math.log(max(1e-6,min(999.0,P))) + .25*(2*pos-1) - .02*dd - .03*complexity - .25*share
    return {'n':len(vals),'effective_anchor_count':ne,'expectancy_r':exp,'lcb_expectancy_r':float(lcb),'worst_cost_expectancy_r':exp,'profit_factor':float(P),'max_drawdown_r':dd,'positive_month_fraction':pos,'max_symbol_trade_share':float(share),'complexity':complexity,'score':float(score),'noise_gene_count':0}


def gate(m, g):
    return bool(m['n']>=g['minimum_trades'] and m['effective_anchor_count']>=g['minimum_effective_anchors'] and m['expectancy_r']>=g['minimum_expectancy_r'] and m['profit_factor']>=g['minimum_profit_factor'] and m['max_drawdown_r']<=g['maximum_drawdown_r'] and m['positive_month_fraction']>=g['minimum_positive_month_fraction'] and m['max_symbol_trade_share']<=g['maximum_symbol_trade_share'] and m['noise_gene_count']==g['noise_gene_count_must_equal'])


def main():
    spec = read_json(SPEC_PATH)
    assert spec['status'] == 'PREREGISTERED_BEFORE_FINAL_HOLDOUT_OPEN'
    stage1 = read_json(find_one('stage1')); cert = read_json(find_one('cert'))
    assert stage1['final_holdout_read'] is False and stage1['funding_cashflow_in_outcome'] is True
    assert cert['final_holdout_read'] is False and cert['null_certification_pass'] is True
    assert cert['label'] == spec['locked_parent']['certification_required_label']
    assert float(cert['binding_empirical_p']) <= float(spec['locked_parent']['certification_required_binding_p_max'])
    best = stage1['best_real_world']['best_validation']
    frozen_genome = {'side':spec['frozen_candidate']['side'],'hold_h':spec['frozen_candidate']['hold_h'],'stop_atr':spec['frozen_candidate']['stop_atr'],'tp_atr':spec['frozen_candidate']['tp_atr'],'clauses':spec['frozen_candidate']['clauses']}
    assert best['genome'] == frozen_genome, (best['genome'], frozen_genome)
    assert abs(float(stage1['best_real_world']['best_validation_score'])-float(spec['frozen_candidate']['observed_validation_score'])) < 1e-12

    th = frozen_thresholds(); print('frozen thresholds', json.dumps(th, sort_keys=True), flush=True)
    neutral = pd.read_csv(NEUTRAL_PATH)
    neutral = neutral[(neutral.anchor_t>=START_MS)&(neutral.anchor_t<END_MS)].copy(); neutral.sort_values(['anchor_t','symbol'], kind='mergesort', inplace=True); neutral.reset_index(drop=True, inplace=True)
    if neutral.empty or neutral.duplicated(['anchor_t','symbol']).any():
        raise RuntimeError('invalid final neutral panel')
    symbols = sorted(neutral.symbol.astype(str).unique())

    ft, fp, fcov, fdiag = load_funding(symbols)
    enriched, pre = prefilter(neutral, th, ft, fp, fcov)
    pre_rows = enriched.loc[pre].copy(); print(f'prefilter survivors {len(pre_rows)}/{len(enriched)}', flush=True)

    metric_data, mcov, mdiag = load_metrics(pre_rows)
    pre_enriched = add_metrics(pre_rows, metric_data)
    # Re-expand only the survivor frame: pre is all true inside this frame by construction.
    full = fullmask(pre_enriched, np.ones(len(pre_enriched), dtype=bool), th)
    candidates = pre_enriched.loc[full].copy(); candidates.sort_values(['anchor_t','symbol'], kind='mergesort', inplace=True); candidates.reset_index(drop=True, inplace=True)
    print(f'full frozen-gene candidates {len(candidates)}', flush=True)

    paths, pcov, pdiag = load_paths(candidates)
    rs, dur, outcome_diag = decode_outcomes(candidates, paths, pcov, ft, fp, fcov)
    chosen = portfolio(candidates, rs, dur); m = metrics(candidates, rs, chosen); passed = gate(m, spec['final_pass_gate'])

    label = spec['interpretation']['pass_label'] if passed else spec['interpretation']['fail_label']
    summary = {
        'version': spec['version'],
        'status': 'PASS_COMPUTE',
        'label': label,
        'final_holdout_opened': True,
        'final_holdout_opened_once': True,
        'final_holdout_start_utc': spec['final_holdout']['start_utc_inclusive'],
        'final_holdout_end_utc_exclusive': spec['final_holdout']['end_utc_exclusive'],
        'frozen_candidate_unchanged': True,
        'search_on_final': False,
        'reranking_on_final': False,
        'funding_cashflow_in_outcome': True,
        'final_gate_pass': passed,
        'certified_edge': bool(passed),
        'deployment_certified': bool(passed),
        'deployment_certification_scope': spec['interpretation']['deployment_certified_means'],
        'final_metrics': m,
        'frozen_gate': spec['final_pass_gate'],
        'frozen_thresholds': th,
        'data_diagnostics': {
            'neutral_rows': len(neutral),
            'neutral_unique_symbols': len(symbols),
            'prefilter_survivors': int(pre.sum()),
            'full_gene_candidates': len(candidates),
            'valid_outcome_candidates': int(np.isfinite(rs).sum()),
            'portfolio_trades': len(chosen),
            'funding': fdiag,
            'metrics': mdiag,
            'paths': pdiag,
            'outcome': outcome_diag,
        },
        'next_action': 'FREEZE_AND_FORWARD_PAPER_TRADE_ONLY' if passed else 'STOP_NO_RESCUE_NO_SECOND_FINAL',
        'notes': [
            'Final Holdout was opened once under the preregistered six-month window.',
            'No genome search, reranking, threshold fitting, or gate change used Final outcomes.',
            'Frozen training thresholds came only from the locked pre-Final factor artifact.',
            'PASS is a historical research deployment certification, not a guarantee of future profitability.'
        ]
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT/'summary.json').write_text(json.dumps(summary, indent=2, sort_keys=True), encoding='utf-8')
    trades = candidates.iloc[chosen].copy() if len(chosen) else candidates.iloc[:0].copy()
    if len(chosen):
        trades['r'] = rs[chosen]; trades['duration_15m_bars'] = dur[chosen]
    trades.to_csv(OUT/'final_trades.csv', index=False)
    (OUT/'REPORT.md').write_text(
        '# Universal Factor Zoo v14 — Funding-Aware Final Holdout v1\n\n'
        f"- Label: **{label}**\n"
        f"- Final gate pass: **{passed}**\n"
        f"- Trades: **{m['n']}**\n"
        f"- Effective anchors: **{m['effective_anchor_count']}**\n"
        f"- Expectancy: **{m['expectancy_r']:.6f} R**\n"
        f"- LCB expectancy: **{m['lcb_expectancy_r']:.6f} R**\n"
        f"- Profit factor: **{m['profit_factor']:.6f}**\n"
        f"- Max drawdown: **{m['max_drawdown_r']:.6f} R**\n"
        f"- Positive-month fraction: **{m['positive_month_fraction']:.6f}**\n"
        f"- Max symbol share: **{m['max_symbol_trade_share']:.6f}**\n\n"
        'The Final Holdout was opened once. No retuning or second Final is permitted after this result.\n', encoding='utf-8')
    print(json.dumps(summary, indent=2, sort_keys=True), flush=True)


if __name__ == '__main__':
    main()
