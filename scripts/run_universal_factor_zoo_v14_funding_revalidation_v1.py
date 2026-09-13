#!/usr/bin/env python3
from __future__ import annotations

import argparse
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

import universal_evolution_v14_core as core
from universal_evolution_v14_core_fix1 import Env as BaseEnv

BASE_SPEC = 'research_specs/universal_factor_zoo_v14_universal_evolution_v1.json'
FUND_SPEC = 'research_specs/universal_factor_zoo_v14_funding_revalidation_v1.json'
BASE_URL = 'https://data.binance.vision/data/futures/um'
UA = {'User-Agent': 'universal-factor-zoo-v14-funding-revalidation-v1/1.0'}
WORKERS = 32


def read_json(p):
    return json.loads(Path(p).read_text(encoding='utf-8'))


def norm_json(x):
    return json.dumps(x, sort_keys=True, separators=(',', ':'))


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


def http_get(url: str, retries: int = 6):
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
    raise RuntimeError(f'download failed: {url}: {err!r}')


def parse_funding_zip(raw):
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


def archive_url(symbol: str, key: str):
    if len(key) == 7:
        return f'{BASE_URL}/monthly/fundingRate/{symbol}/{symbol}-fundingRate-{key}.zip'
    return f'{BASE_URL}/daily/fundingRate/{symbol}/{symbol}-fundingRate-{key}.zip'


def fetch_one(symbol: str, key: str):
    raw, exists = http_get(archive_url(symbol, key))
    rows = parse_funding_zip(raw) if exists else []
    return symbol, key, exists, rows


class FundingEnv(BaseEnv):
    def __init__(self, spec_path: str, fund_spec: dict):
        self.fund_spec = fund_spec
        super().__init__(spec_path)
        self.base_outcomes = {}
        self.funding_outcomes = {}
        self._load_funding_events()

    def _load_funding_events(self):
        # Selection starts 2024-09 and frozen validation ends 2025-09-01.
        monthly = months_between('2024-09', '2025-08')
        daily = list(self.fund_spec['archive_boundary']['daily_archives_allowed_after_monthly_boundary'])
        keys = monthly + daily
        symbols = list(self.symnames)
        events = {s: [] for s in symbols}
        coverage = {s: set() for s in symbols}
        total = len(symbols) * len(keys)
        done = 0
        print(f'Funding archive requests: {total}', flush=True)
        with ThreadPoolExecutor(max_workers=WORKERS) as ex:
            futs = [ex.submit(fetch_one, s, k) for s in symbols for k in keys]
            for fut in as_completed(futs):
                s, k, exists, rows = fut.result()
                if exists:
                    coverage[s].add(k)
                    events[s].extend(rows)
                done += 1
                if done % 500 == 0:
                    print(f'Funding archives {done}/{total}', flush=True)

        self.funding_times = {}
        self.funding_prefix = {}
        self.funding_coverage = coverage
        for s in symbols:
            z = sorted(set(events[s]))
            tt = np.asarray([x[0] for x in z], dtype=np.int64)
            rr = np.asarray([x[1] for x in z], dtype=np.float64)
            self.funding_times[s] = tt
            self.funding_prefix[s] = np.r_[0.0, np.cumsum(rr, dtype=np.float64)]

        self.selection_or_validation = self.part['selection'] | self.part['validation']
        print('Funding event rows:', sum(len(x) for x in self.funding_times.values()), flush=True)

    def _coverage_ok_for_symbol(self, symbol: str, starts: np.ndarray, ends: np.ndarray):
        # Horizon <=48h, so an interval can touch at most two calendar months.
        out = np.ones(len(starts), dtype=bool)
        cov = self.funding_coverage[symbol]
        sdt = pd.to_datetime(starts, unit='ms', utc=True)
        edt = pd.to_datetime(ends, unit='ms', utc=True)
        sm = sdt.strftime('%Y-%m').to_numpy()
        em = edt.strftime('%Y-%m').to_numpy()
        for m in np.unique(sm):
            if m <= '2025-08' and m not in cov:
                out[sm == m] = False
        # If end crosses into September 2025, require every allowed early-September day
        # touched by the modeled holding interval. We conservatively require Sep1-3
        # coverage for all Aug->Sep trades, avoiding any monthly September archive.
        cross = em == '2025-09'
        if np.any(cross):
            need = set(self.fund_spec['archive_boundary']['daily_archives_allowed_after_monthly_boundary'])
            if not need.issubset(cov):
                out[cross] = False
        # No modeled selection/validation outcome may require data on/after Final.
        final_ms = core.ms(self.fund_spec['archive_boundary']['final_holdout_start'])
        out &= ends < final_ms
        return out

    def _funding_sum_for_duration(self, dur: np.ndarray):
        sums = np.zeros(self.n, dtype=np.float64)
        known = np.ones(self.n, dtype=bool)
        mask = self.selection_or_validation & (dur > 0)
        known[~self.selection_or_validation] = True
        for sid, symbol in enumerate(self.symnames):
            rows = np.flatnonzero(mask & (self.sym == sid))
            if not len(rows):
                continue
            starts = self.t[rows].astype(np.int64)
            ends = starts + dur[rows].astype(np.int64) * core.STEP_MS
            okcov = self._coverage_ok_for_symbol(symbol, starts, ends)
            known[rows] = okcov
            tt = self.funding_times[symbol]
            pref = self.funding_prefix[symbol]
            if len(tt):
                a = np.searchsorted(tt, starts, side='right')
                b = np.searchsorted(tt, ends, side='right')
                sums[rows] = pref[b] - pref[a]
        return sums, known

    def _base_outcome(self, g, cost=None):
        cost = float(self.spec['outcome_decoder']['fitness_cost_scenario'] if cost is None else cost)
        key = (g['side'], float(g['stop_atr']), float(g['tp_atr']), int(g['hold_h']), cost)
        if key in self.base_outcomes:
            return self.base_outcomes[key]
        side, sl, tp, h = g['side'], float(g['stop_atr']), float(g['tp_atr']), int(g['hold_h'])
        hb = h * 4
        st = str(sl).replace('.', 'p'); tt = str(tp).replace('.', 'p')
        if side == 'long':
            sb = self.path[f'down_{st}atr_first_bar']; tb = self.path[f'up_{tt}atr_first_bar']; sign = 1.0
        else:
            sb = self.path[f'up_{st}atr_first_bar']; tb = self.path[f'down_{tt}atr_first_bar']; sign = -1.0
        sh = np.isfinite(sb) & (sb <= hb)
        th = np.isfinite(tb) & (tb <= hb)
        adverse = sh & (~th | (sb <= tb))
        profit = th & (~sh | (tb < sb))
        den = sl * self.atr.astype(np.float64)
        ret = self.path[f'ret_{h}h'].astype(np.float64)
        r = sign * ret / den - cost / den
        r[adverse] = -1.0 - cost / den[adverse]
        r[profit] = tp / sl - cost / den[profit]
        ok = self.valid & np.isfinite(r) & np.isfinite(den) & (den > 0)
        r[~ok] = np.nan
        dur = np.full(self.n, hb, np.int16)
        dur[adverse] = sb[adverse].astype(np.int16)
        dur[profit] = tb[profit].astype(np.int16)
        dur[~ok] = 0
        z = (r.astype(np.float32), dur)
        self.base_outcomes[key] = z
        return z

    def outcome(self, g, cost=None):
        cost = float(self.spec['outcome_decoder']['fitness_cost_scenario'] if cost is None else cost)
        key = (g['side'], float(g['stop_atr']), float(g['tp_atr']), int(g['hold_h']), cost)
        if key in self.funding_outcomes:
            return self.funding_outcomes[key]
        base_r, dur = self._base_outcome(g, cost)
        r = base_r.astype(np.float64).copy()
        sums, known = self._funding_sum_for_duration(dur)
        sl = float(g['stop_atr'])
        den = sl * self.atr.astype(np.float64)
        cash = (-sums) if g['side'] == 'long' else sums
        target = self.selection_or_validation & (dur > 0)
        ok = target & known & np.isfinite(r) & np.isfinite(den) & (den > 0)
        r[ok] += cash[ok] / den[ok]
        r[target & ~known] = np.nan
        z = (r.astype(np.float32), dur)
        self.funding_outcomes[key] = z
        return z


def find_file(root: str, name: str):
    xs = list(Path(root).rglob(name))
    if len(xs) != 1:
        raise SystemExit(f'expected exactly one {name} under {root}, got {len(xs)}')
    return xs[0]


def run(args):
    fund_spec = read_json(FUND_SPEC)
    base_spec = read_json(BASE_SPEC)
    stage1 = read_json(find_file(args.stage1, 'summary.json'))
    cert = read_json(find_file(args.cert, 'summary.json'))
    null_worlds = read_json(find_file(args.cert, 'null_worlds.json'))

    assert stage1['final_holdout_read'] is False
    assert cert['final_holdout_read'] is False
    assert cert['null_certification_pass'] is True
    assert int(cert['null_worlds']) == 200
    assert len(null_worlds) == 200

    champion = fund_spec['frozen_real_champion']['genome']
    artifact_champion = stage1['best_real_world']['best_validation']['genome']
    if norm_json(champion) != norm_json(artifact_champion):
        raise SystemExit('frozen Champion genome mismatch versus locked Stage 1 artifact')

    env = FundingEnv(BASE_SPEC, fund_spec)
    assert not np.any(env.t >= core.ms(fund_spec['archive_boundary']['final_holdout_start']))

    real_sel = env.portfolio(champion, 'selection', None)
    real_val = env.portfolio(champion, 'validation', None)
    sel_pass = core.gate(real_sel, base_spec['frozen_candidate_gates']['selection'])
    val_pass = core.gate(real_val, base_spec['frozen_candidate_gates']['validation'], True)

    rescored = []
    design = read_json('research_specs/universal_factor_zoo_v14_certification_nulls_v1.json')['null_design']
    for w in sorted(null_worlds, key=lambda x: int(x['run_idx'])):
        idx = int(w['run_idx'])
        fam = w['null_family']
        bv = w.get('best_validation')
        if not bv or not bv.get('genome'):
            rescored.append({'run_idx': idx, 'null_family': fam, 'funding_aware_validation_score': None, 'had_frozen_winner': False})
            continue
        seed = int(design['seed_base']) + idx
        mp = env.nullmap(fam, seed + int(design['nullmap_seed_offset']))
        g = bv['genome']
        sm = env.portfolio(g, 'selection', mp)
        vm = env.portfolio(g, 'validation', mp)
        rescored.append({
            'run_idx': idx,
            'null_family': fam,
            'had_frozen_winner': True,
            'funding_aware_selection': sm,
            'funding_aware_validation': vm,
            'funding_aware_validation_score': float(vm['score']) if math.isfinite(float(vm['score'])) else None,
        })

    alpha = float(fund_spec['revalidation_protocol']['family_alpha'])
    obs = float(real_val['score'])
    fams = {}
    family_ps = []
    for fam, expected in fund_spec['revalidation_protocol']['null_maps']['families'].items():
        z = [x for x in rescored if x['null_family'] == fam]
        assert len(z) == int(expected) == 100
        vals = [float(x['funding_aware_validation_score']) for x in z if x['funding_aware_validation_score'] is not None and math.isfinite(float(x['funding_aware_validation_score']))]
        ge = sum(v >= obs for v in vals)
        p = (1 + ge) / (1 + len(z))
        family_ps.append(p)
        arr = np.asarray(vals, dtype=float)
        fams[fam] = {
            'worlds': len(z),
            'frozen_winners_with_finite_funding_aware_score': len(vals),
            'count_score_ge_real_champion': ge,
            'empirical_p': p,
            'family_pass': bool(p <= alpha),
            'median_score': float(np.median(arr)) if len(arr) else None,
            'p95_score': float(np.quantile(arr, .95)) if len(arr) else None,
            'max_score': float(np.max(arr)) if len(arr) else None,
        }

    binding_p = max(family_ps)
    funding_pass = bool(sel_pass and val_pass and all(p <= alpha for p in family_ps) and real_val['noise_gene_count'] == 0)
    label = fund_spec['interpretation']['pass_label'] if funding_pass else fund_spec['interpretation']['fail_label']

    old = stage1['best_real_world']['best_validation']
    summary = {
        'version': fund_spec['version'],
        'status': 'PASS_COMPUTE',
        'label': label,
        'funding_revalidation_pass': funding_pass,
        'certified_edge': False,
        'deployment_certified': False,
        'final_holdout_read': False,
        'funding_cashflow_in_outcome': True,
        'frozen_champion_genome_unchanged': True,
        'real_champion': {
            'selection_gate_pass': sel_pass,
            'validation_gate_pass': val_pass,
            'selection': real_sel,
            'validation': real_val,
            'validation_score_before_funding': float(old['validation']['score']),
            'validation_expectancy_before_funding': float(old['validation']['expectancy_r']),
            'validation_score_delta': float(real_val['score'] - old['validation']['score']),
            'validation_expectancy_delta_r': float(real_val['expectancy_r'] - old['validation']['expectancy_r']),
        },
        'frozen_null_revalidation': {
            'worlds': 200,
            'family_alpha': alpha,
            'binding_empirical_p': binding_p,
            'families': fams,
            'note': 'Frozen null winners were re-scored under funding; no post-funding null re-search was performed.'
        },
        'next_action': fund_spec['interpretation']['next_if_pass'] if funding_pass else fund_spec['interpretation']['next_if_fail'],
        'notes': [
            'Realized Binance funding-rate events are included using the preregistered entry-notional convention.',
            'No real or null genome search was rerun after observing funding effects.',
            'Missing funding archive coverage is fail-closed as missing outcome, never zero-filled.',
            'Final Holdout remains unopened.'
        ]
    }

    out = Path(args.out); out.mkdir(parents=True, exist_ok=True)
    (out / 'summary.json').write_text(json.dumps(summary, indent=2, sort_keys=True), encoding='utf-8')
    (out / 'rescored_frozen_null_winners.json').write_text(json.dumps(rescored, indent=2, sort_keys=True), encoding='utf-8')
    report = [
        '# Universal Factor Zoo v14 — Funding Revalidation v1', '',
        f"Status: **{summary['status']}**", f"Label: **{label}**",
        f"Funding revalidation pass: **{funding_pass}**",
        f"Validation gate pass: **{val_pass}**",
        f"Funding-aware Champion validation expectancy: **{real_val['expectancy_r']:.6f}R**",
        f"Funding-aware Champion validation PF: **{real_val['profit_factor']:.6f}**",
        f"Funding-aware Champion validation score: **{real_val['score']:.6f}**",
        f"Binding frozen-null empirical p: **{binding_p:.6f}**", '',
        'Final Holdout was not read.'
    ]
    (out / 'REPORT.md').write_text('\n'.join(report) + '\n', encoding='utf-8')
    print(json.dumps(summary, indent=2, sort_keys=True), flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--stage1', default='stage1')
    ap.add_argument('--cert', default='cert')
    ap.add_argument('--out', default='backtest_results/universal_factor_zoo_v14_funding_revalidation_v1')
    args = ap.parse_args()
    run(args)


if __name__ == '__main__':
    main()
