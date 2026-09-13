#!/usr/bin/env python3
from __future__ import annotations

import bisect
import csv
import gzip
import io
import json
import math
import statistics
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path

SPEC_PATH = Path('research_specs/universal_factor_zoo_v14_funding_aware_final_holdout_v1.json')
OUT = Path('backtest_results/universal_factor_zoo_v14_final_neutral_panel_v1')
S3 = 'https://s3-ap-northeast-1.amazonaws.com/data.binance.vision'
MONTHLY = 'https://data.binance.vision/data/futures/um/monthly/klines'
DAILY = 'https://data.binance.vision/data/futures/um/daily/klines'
ROOT = 'data/futures/um/monthly/klines/'
NS = {'s3': 'http://s3.amazonaws.com/doc/2006-03-01/'}
UA = 'universal-factor-zoo-v14-final-neutral-panel-v1/1.0'
HOUR_MS = 3600 * 1000
DAY_MS = 24 * HOUR_MS
START_MS = int(datetime(2025, 9, 13, tzinfo=timezone.utc).timestamp() * 1000)
END_MS = int(datetime(2026, 3, 13, tzinfo=timezone.utc).timestamp() * 1000)
MONTH_START = '2025-09'
MONTH_END = '2026-03'
WORKERS = 32


class Bar:
    __slots__ = ('t', 'o', 'h', 'l', 'c', 'qv')
    def __init__(self, t, o, h, l, c, qv):
        self.t = int(t); self.o = float(o); self.h = float(h); self.l = float(l); self.c = float(c); self.qv = float(qv)


def safe_median(xs):
    z = [x for x in xs if x is not None and math.isfinite(float(x))]
    return statistics.median(z) if z else None


def month_keys():
    y, m = 2025, 9
    while (y, m) <= (2026, 3):
        yield f'{y:04d}-{m:02d}'
        m += 1
        if m == 13:
            y += 1; m = 1


def stable_perp(sym):
    return '_' not in sym and (sym.endswith('USDT') or sym.endswith('USDC') or sym.endswith('BUSD'))


def http_get(url, retries=7):
    err = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': UA})
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            err = e
            if e.code < 500 and e.code not in (408, 429):
                raise
        except (urllib.error.URLError, TimeoutError) as e:
            err = e
        if attempt < retries - 1:
            time.sleep(min(12.0, 0.5 * (2 ** attempt)))
    raise RuntimeError(f'GET failed after retries: {url}: {err!r}')


def s3_pages(prefix, delimiter='/'):
    token = None
    while True:
        q = {'list-type': '2', 'max-keys': '1000', 'prefix': prefix, 'delimiter': delimiter}
        if token:
            q['continuation-token'] = token
        raw = http_get(S3 + '?' + urllib.parse.urlencode(q))
        root = ET.fromstring(raw)
        yield root
        if root.findtext('s3:IsTruncated', 'false', NS) != 'true':
            break
        token = root.findtext('s3:NextContinuationToken', None, NS)
        if not token:
            break


def list_symbol_prefixes():
    out = []
    for root in s3_pages(ROOT):
        out += [e.text or '' for e in root.findall('s3:CommonPrefixes/s3:Prefix', NS)]
    syms = sorted({p.rstrip('/').split('/')[-1] for p in out})
    return [s for s in syms if stable_perp(s)]


def list_1h_months(sym):
    pref = f'{ROOT}{sym}/1h/'
    months = set()
    for root in s3_pages(pref, delimiter=''):
        for c in root.findall('s3:Contents', NS):
            k = c.findtext('s3:Key', '', NS)
            if k.endswith('.CHECKSUM') or not k.endswith('.zip'):
                continue
            fn = k.rsplit('/', 1)[-1]
            marker = f'{sym}-1h-'
            if not fn.startswith(marker):
                continue
            ym = fn[len(marker):len(marker)+7]
            if MONTH_START <= ym <= MONTH_END:
                months.add(ym)
    return sym, months


def build_availability():
    syms = list_symbol_prefixes()
    by_month = defaultdict(set); errors = []
    with ThreadPoolExecutor(max_workers=24) as ex:
        futs = {ex.submit(list_1h_months, s): s for s in syms}
        for n, fut in enumerate(as_completed(futs), 1):
            s = futs[fut]
            try:
                sym, months = fut.result()
                for m in months:
                    by_month[m].add(sym)
            except Exception as e:
                errors.append({'symbol': s, 'error': repr(e)})
            if n % 100 == 0 or n == len(futs):
                print(f'availability {n}/{len(syms)}', flush=True)
    return syms, by_month, errors


def parse_1h_zip(raw):
    if raw is None:
        return []
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        members = [x for x in zf.namelist() if not x.endswith('/')]
        if not members:
            return []
        rr = list(csv.reader(io.StringIO(zf.read(members[0]).decode('utf-8-sig', errors='replace'))))
    if rr and rr[0] and not rr[0][0].replace('.', '', 1).isdigit():
        rr = rr[1:]
    bars = []
    for x in rr:
        if len(x) < 8:
            continue
        try:
            t = int(float(x[0]))
            if t >= END_MS:
                continue
            bars.append(Bar(t, x[1], x[2], x[3], x[4], x[7]))
        except Exception:
            continue
    return bars


def march_days():
    d = datetime(2026, 3, 1, tzinfo=timezone.utc)
    end = datetime(2026, 3, 13, tzinfo=timezone.utc)
    out = []
    while d < end:
        out.append(d.strftime('%Y-%m-%d'))
        d += timedelta(days=1)
    return out


def download_period(sym, ym):
    bars = []; hits = misses = bytes_n = 0
    if ym == '2026-03':
        for day in march_days():
            fn = f'{sym}-1h-{day}.zip'
            raw = http_get(f'{DAILY}/{sym}/1h/{fn}')
            if raw is None:
                misses += 1
                continue
            hits += 1; bytes_n += len(raw); bars.extend(parse_1h_zip(raw))
    else:
        fn = f'{sym}-1h-{ym}.zip'
        raw = http_get(f'{MONTHLY}/{sym}/1h/{fn}')
        if raw is None:
            misses += 1
        else:
            hits += 1; bytes_n += len(raw); bars.extend(parse_1h_zip(raw))
    dd = {b.t: b for b in bars if b.t < END_MS}
    bars = [dd[t] for t in sorted(dd)]
    return sym, bars, {'symbol': sym, 'month': ym, 'hits': hits, 'misses': misses, 'bytes': bytes_n, 'rows': len(bars)}


def anchors_for_month(ym):
    y, m = map(int, ym.split('-'))
    a = datetime(y, m, 1, tzinfo=timezone.utc)
    b = datetime(y+1, 1, 1, tzinfo=timezone.utc) if m == 12 else datetime(y, m+1, 1, tzinfo=timezone.utc)
    start = max(a, datetime.fromtimestamp(START_MS/1000, tz=timezone.utc))
    end = min(b, datetime.fromtimestamp(END_MS/1000, tz=timezone.utc))
    cur = datetime(start.year, start.month, start.day, tzinfo=timezone.utc)
    while cur < start:
        cur += timedelta(hours=6)
    while cur < end:
        if cur.hour in (0, 6, 12, 18) and int(cur.timestamp()*1000) >= START_MS:
            yield int(cur.timestamp()*1000)
        cur += timedelta(hours=6)


def window(bars, times, anchor, hours):
    lo = anchor - hours * HOUR_MS
    a = bisect.bisect_left(times, lo); b = bisect.bisect_left(times, anchor)
    return bars[a:b]


def exact_close_before(by_t, anchor, hours_ago=0):
    b = by_t.get(anchor - (hours_ago + 1) * HOUR_MS)
    return b.c if b else None


def ret_feature(by_t, anchor, hours):
    now = exact_close_before(by_t, anchor, 0); old = exact_close_before(by_t, anchor, hours)
    if now is None or old is None or old <= 0:
        return None
    return now / old - 1.0


def true_range(cur, prev_close):
    return max(cur.h-cur.l, abs(cur.h-prev_close), abs(cur.l-prev_close))


def atr14_pct(by_t, anchor):
    vals = []
    for ago in range(13, -1, -1):
        t = anchor - (ago + 1) * HOUR_MS; p = t - HOUR_MS
        b = by_t.get(t); pb = by_t.get(p)
        if b is None or pb is None:
            return None
        vals.append(true_range(b, pb.c))
    last = by_t.get(anchor-HOUR_MS)
    if not last or last.c <= 0:
        return None
    return (sum(vals) / len(vals)) / last.c


def daily_liquidity(daymap, anchor):
    ad = datetime.fromtimestamp(anchor/1000, tz=timezone.utc).date(); sums = []
    for days_ago in range(1, 8):
        d = ad - timedelta(days=days_ago)
        count, total = daymap.get(d, (0, 0.0))
        if count < 23:
            return None
        sums.append(total)
    return statistics.median(sums) if len(sums) == 7 else None


def primitive_row(sym, bars, times, daymap, anchor):
    w7 = window(bars, times, anchor, 168)
    if len(w7) < 160 or not w7 or w7[0].t > anchor - 168*HOUR_MS:
        return None
    liq = daily_liquidity(daymap, anchor)
    if liq is None:
        return None
    hist = window(bars, times, anchor, 169)
    by_t = {b.t: b for b in hist}
    last = by_t.get(anchor-HOUR_MS)
    if last is None or last.c <= 0:
        return None
    w6 = window(bars, times, anchor, 6)
    q6 = sum(x.qv for x in w6); q7 = sum(x.qv for x in w7)
    lo7 = min(x.l for x in w7)
    return {
        'anchor_t': anchor,
        'symbol': sym,
        'median_daily_quotevol_7d': liq,
        'quotevol_6h_vs_7d_mean6h': (q6/(q7/28.0)) if q7 > 0 else None,
        'ret_6h': ret_feature(by_t, anchor, 6),
        'ret_7d': ret_feature(by_t, anchor, 168),
        'distance_to_7d_low': last.c/lo7 - 1.0 if lo7 > 0 else None,
        'atr14_1h_pct': atr14_pct(by_t, anchor),
        'trailing_7d_bar_count': len(w7),
    }


def percentile_ranks(rows, key):
    pairs = [(float(r[key]), idx) for idx, r in enumerate(rows) if r.get(key) is not None and math.isfinite(float(r[key]))]
    pairs.sort(); out = [None] * len(rows); n = len(pairs)
    if n == 1:
        out[pairs[0][1]] = 0.5
        return out
    j = 0
    while j < n:
        k = j + 1
        while k < n and pairs[k][0] == pairs[j][0]:
            k += 1
        rank = ((j+k-1)/2)/(n-1)
        for z in range(j, k):
            out[pairs[z][1]] = rank
        j = k
    return out


def panelize(candidates):
    eligible = [r for r in candidates if r['median_daily_quotevol_7d'] >= 1_000_000]
    eligible.sort(key=lambda r: (-r['median_daily_quotevol_7d'], r['symbol']))
    selected = eligible[:300]
    r6 = percentile_ranks(selected, 'ret_6h') if selected else []
    r7 = percentile_ranks(selected, 'ret_7d') if selected else []
    for i, r in enumerate(selected):
        r['ret_6h_percentile'] = r6[i]
        r['ret_7d_percentile'] = r7[i]
        r['eligible_universe_n'] = len(eligible)
        r['selected_universe_n'] = len(selected)
    return selected, len(eligible), len(selected)


def main():
    spec = json.loads(SPEC_PATH.read_text(encoding='utf-8'))
    assert spec['status'] == 'PREREGISTERED_BEFORE_FINAL_HOLDOUT_OPEN'
    assert spec['final_holdout']['start_utc_inclusive'] == '2025-09-13T00:00:00Z'
    assert spec['final_holdout']['end_utc_exclusive'] == '2026-03-13T00:00:00Z'
    OUT.mkdir(parents=True, exist_ok=True)

    stable_syms, by_month, availability_errors = build_availability()
    if availability_errors:
        raise RuntimeError(f'availability errors: {availability_errors[:5]}')

    fields = ['anchor_t','symbol','median_daily_quotevol_7d','quotevol_6h_vs_7d_mean6h','ret_6h','ret_7d','ret_6h_percentile','ret_7d_percentile','distance_to_7d_low','atr14_1h_pct','trailing_7d_bar_count','eligible_universe_n','selected_universe_n']
    panel_path = OUT / 'final_neutral_panel.csv.gz'
    pfh = gzip.open(panel_path, 'wt', newline='', encoding='utf-8')
    writer = csv.DictWriter(pfh, fieldnames=fields); writer.writeheader()

    tails = {}; diag = []; archive_manifest = []; included = Counter(); total_rows = 0; anchors_total = 0; anchors_with_rows = 0
    months = list(month_keys())
    for mi, ym in enumerate(months, 1):
        active = sorted(by_month.get(ym, set())); month_data = {}; errors = []
        with ThreadPoolExecutor(max_workers=WORKERS) as ex:
            futs = {ex.submit(download_period, s, ym): s for s in active}
            for n, fut in enumerate(as_completed(futs), 1):
                s = futs[fut]
                try:
                    sym, bars, meta = fut.result(); month_data[sym] = bars; archive_manifest.append(meta)
                except Exception as e:
                    errors.append({'month': ym, 'symbol': s, 'error': repr(e)})
                if n % 100 == 0 or n == len(futs):
                    print(f'{ym} archives {n}/{len(futs)}', flush=True)
        if errors:
            raise RuntimeError(f'archive errors {errors[:10]}')

        combined = {}
        for s in active:
            dd = {b.t: b for b in tails.get(s, []) + month_data.get(s, [])}
            combined[s] = [dd[t] for t in sorted(dd)]

        cache = {}
        for s, bars in combined.items():
            times = [b.t for b in bars]; days = defaultdict(lambda: [0, 0.0])
            for b in bars:
                d = datetime.fromtimestamp(b.t/1000, tz=timezone.utc).date(); days[d][0] += 1; days[d][1] += b.qv
            cache[s] = (times, dict(days))

        m_anchors = list(anchors_for_month(ym)); month_rows = 0; eligs = []; sels = []
        for anchor in m_anchors:
            anchors_total += 1; candidates = []
            for s, bars in combined.items():
                times, daymap = cache[s]
                r = primitive_row(s, bars, times, daymap, anchor)
                if r is not None:
                    candidates.append(r)
            selected, en, sn = panelize(candidates); eligs.append(en); sels.append(sn)
            if selected:
                anchors_with_rows += 1
            for r in selected:
                writer.writerow({k: r.get(k) for k in fields}); included[r['symbol']] += 1
            month_rows += len(selected); total_rows += len(selected)

        max_t = max((b.t for bars in month_data.values() for b in bars), default=None)
        new_tails = {}
        if max_t is not None:
            cutoff = max_t - 8*DAY_MS
            for s, bars in combined.items():
                z = [b for b in bars if b.t >= cutoff]
                if z:
                    new_tails[s] = z
        tails = new_tails
        diag.append({'month': ym, 'archive_symbols': len(active), 'anchors': len(m_anchors), 'panel_rows': month_rows, 'eligible_n_median': safe_median(eligs), 'selected_n_median': safe_median(sels), 'selected_n_min': min(sels) if sels else None, 'selected_n_max': max(sels) if sels else None})
        print(f'[{mi}/{len(months)}] {ym}: anchors={len(m_anchors)} rows={month_rows} total={total_rows}', flush=True)
    pfh.close()

    expected_anchors = int((END_MS - START_MS) // (6*HOUR_MS))
    summary = {
        'version': 'universal_factor_zoo_v14_final_neutral_panel_v1',
        'status': 'PASS' if total_rows > 0 and anchors_with_rows >= int(.98*expected_anchors) else 'FAIL',
        'final_holdout_opened': True,
        'strategy_selection_performed': False,
        'future_outcomes_computed': False,
        'start_utc': spec['final_holdout']['start_utc_inclusive'],
        'end_utc_exclusive': spec['final_holdout']['end_utc_exclusive'],
        'anchors_expected': expected_anchors,
        'anchors_total': anchors_total,
        'anchors_with_rows': anchors_with_rows,
        'panel_rows': total_rows,
        'unique_symbols': len(included),
        'stable_symbol_prefixes_inspected': len(stable_syms),
        'archive_requests_existing': sum(x['hits'] for x in archive_manifest),
        'archive_requests_missing': sum(x['misses'] for x in archive_manifest),
        'archive_download_bytes': sum(x['bytes'] for x in archive_manifest),
        'monthly_diagnostics': diag,
        'point_in_time_universe_rules_identical_to_neutral_panel_v1': True,
        'current_exchange_info_used': False,
    }
    (OUT/'summary.json').write_text(json.dumps(summary, indent=2, sort_keys=True), encoding='utf-8')
    (OUT/'archive_manifest.json').write_text(json.dumps(archive_manifest, indent=2, sort_keys=True), encoding='utf-8')
    print(json.dumps(summary, indent=2, sort_keys=True), flush=True)
    if summary['status'] != 'PASS':
        raise SystemExit(2)


if __name__ == '__main__':
    main()
