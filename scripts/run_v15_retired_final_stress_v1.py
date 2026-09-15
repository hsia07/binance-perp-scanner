#!/usr/bin/env python3
"""One fixed primary plus diagnostic siblings; no search or fresh Final access."""
import argparse
import copy
import hashlib
import json
import math
import re
from pathlib import Path
from urllib.parse import quote, urlsplit, urlunsplit

import numpy as np
import pandas as pd
import run_universal_factor_zoo_v14_funding_aware_final_holdout_v1 as old

SPEC = Path('research_specs/v15_retired_final_stress_v1.json')
OUT = Path('stress_out')


def signature(g):
    g = copy.deepcopy(g)
    g['clauses'] = sorted(g['clauses'], key=lambda x: json.dumps(x, sort_keys=True))
    return json.dumps(g, sort_keys=True, separators=(',', ':'))


def candidate_hash(g):
    return hashlib.sha256(signature(g).encode()).hexdigest()


def verify_candidates(spec, worlds):
    expected = {'real': set(range(8)), 'random': set(range(8)), 'null': set(range(40))}
    seen = {k: set() for k in expected}
    found = {}
    for w in worlds:
        kind, idx = w['world_type'], w['run_idx']
        assert kind in expected and idx in expected[kind]
        assert idx not in seen[kind], 'duplicate world'
        seen[kind].add(idx)
        assert w['evaluation_budget'] == 1536
        if kind != 'real':
            continue
        for item in w['top']:
            if not item['validation_gate_pass']:
                continue
            assert old.gate(item['validation'], spec['stress_gate'])
            key = candidate_hash(item['genome'])
            row = found.setdefault(key, {'genome': item['genome'], 'genome_sha256': key,
                                        'validation_score': item['validation']['score'], 'source_worlds': []})
            assert row['validation_score'] == item['validation']['score']
            row['source_worlds'].append(idx)
    assert seen == expected
    ordered = sorted(found.values(), key=lambda x: (-x['validation_score'], x['genome_sha256']))
    assert ordered == spec['candidates'], 'candidate manifest changed'
    assert len(ordered) == 3
    # Legacy causal filter can ONLY be reused for this exact clause family.
    legacy_spec = old.read_json(old.SPEC_PATH)
    clause_sig = signature({'clauses': legacy_spec['frozen_candidate']['clauses']})
    for c in ordered:
        g = c['genome']
        assert signature({'clauses': g['clauses']}) == clause_sig
        assert g['side'] == 'short' and g['hold_h'] == 3
    return ordered


def bounded_url(url):
    p = urlsplit(url)
    assert p.scheme == 'https' and p.netloc == 'data.binance.vision'
    assert p.path.startswith('/data/futures/um/')
    assert any('/' + family + '/' in p.path for family in ('fundingRate', 'metrics', 'klines'))
    m = re.search(r'-(\d{4}-\d{2}(?:-\d{2})?)\.zip$', p.path)
    assert m, 'unrecognized archive date'
    key = m.group(1)
    if len(key) == 7:
        assert '/monthly/' in p.path and '2025-09' <= key <= '2026-02', 'monthly Final boundary'
    else:
        assert '/daily/' in p.path and '2025-09-01' <= key < '2026-03-13', 'daily Final boundary'
    return urlunsplit((p.scheme, p.netloc, quote(p.path, safe='/'), '', ''))


def simulate(seq, atr, sl, tp, funding_at_exit):
    if len(seq) != 12 or not math.isfinite(atr) or atr <= 0:
        return math.nan, 0, 'invalid_path_or_atr'
    for b in seq:
        if b is None or not all(math.isfinite(float(x)) and float(x) > 0 for x in b[1:5]):
            return math.nan, 0, 'invalid_ohlc'
        if b[2] < max(b[1], b[3], b[4]) or b[3] > min(b[1], b[2], b[4]):
            return math.nan, 0, 'invalid_ohlc'
    entry = seq[0][1]
    sb = tb = None
    for j, b in enumerate(seq, 1):
        if sb is None and b[2] >= entry * (1 + sl * atr):
            sb = j
        if tb is None and b[3] <= entry * (1 - tp * atr):
            tb = j
    adverse = sb is not None and (tb is None or sb <= tb)
    profit = tb is not None and (sb is None or tb < sb)
    den = sl * atr
    if adverse:
        d, price = sb, -1.0
    elif profit:
        d, price = tb, tp / sl
    else:
        d, price = 12, -(seq[-1][4] / entry - 1) / den
    fund = funding_at_exit(d)
    if not math.isfinite(fund):
        return math.nan, 0, 'missing_funding_coverage'
    r = price - 0.002 / den + fund / den
    if not math.isfinite(r):
        return math.nan, 0, 'invalid_r'
    return r, d, 'valid'


def decode(rows, g, paths, pcov, ft, fp, fcov):
    rs = np.full(len(rows), np.nan)
    dur = np.zeros(len(rows), dtype=np.int16)
    reasons = old.Counter()
    for i, row in enumerate(rows.itertuples(index=False)):
        a, s = int(row.anchor_t), str(row.symbol)
        assert old.START_MS <= a < old.END_MS
        if (s, old.path_key(a)) not in pcov:
            reasons['missing_path_archive'] += 1
            continue
        seq = [paths.get(s, {}).get(a + j * old.STEP_MS) for j in range(12)]
        get_fund = lambda d: old.funding_sum(ft, fp, fcov, s, a, a + d * old.STEP_MS, True)
        rs[i], dur[i], reason = simulate(seq, float(row.atr14_1h_pct), g['stop_atr'], g['tp_atr'], get_fund)
        reasons[reason] += 1
    return rs, dur, dict(reasons)


def main():
    spec = old.read_json(SPEC)
    assert spec['status'] == 'PREREGISTERED_BEFORE_V15_STRESS_SCORING'
    stage = old.read_json('stage1/final/summary.json')
    assert stage['continue_to_retired_final_stress'] is True
    assert stage['fresh_final_holdout_read'] is False and stage['retired_final_stress_read'] is False
    candidates = verify_candidates(spec, old.read_json('stage1/final/worlds.json'))
    assert old.START_MS == int(pd.Timestamp(spec['window']['start_utc']).timestamp() * 1000)
    assert old.END_MS == int(pd.Timestamp(spec['window']['end_utc_exclusive']).timestamp() * 1000)
    OUT.mkdir(exist_ok=False)
    # This local marker complements the workflow's first-run-only guard.
    (OUT / 'OPENING.json').write_text(json.dumps({'phase': 'retired_window_development_stress',
        'spec_sha256': hashlib.sha256(SPEC.read_bytes()).hexdigest(), 'fresh_final_read': False}))
    try:
        original_get = old.get
        def guarded_get(url, retries=7):
            return original_get(bounded_url(url), retries)
        old.get = guarded_get
        th = old.frozen_thresholds()
        neutral = pd.read_csv(old.NEUTRAL_PATH)
        assert len(neutral) == spec['data']['neutral_rows']
        assert neutral.symbol.nunique() == spec['data']['unique_symbols']
        assert not neutral.duplicated(['anchor_t', 'symbol']).any()
        assert ((neutral.anchor_t >= old.START_MS) & (neutral.anchor_t < old.END_MS)).all()
        neutral = neutral.sort_values(['anchor_t', 'symbol'], kind='mergesort').reset_index(drop=True)
        ft, fp, fcov, fdiag = old.load_funding(sorted(neutral.symbol.astype(str).unique()))
        enriched, pre = old.prefilter(neutral, th, ft, fp, fcov)
        pre_rows = enriched.loc[pre].copy()
        md, mcov, mdiag = old.load_metrics(pre_rows)
        frame = old.add_metrics(pre_rows, md)
        mask = old.fullmask(frame, np.ones(len(frame), dtype=bool), th)
        rows = frame.loc[mask].sort_values(['anchor_t', 'symbol'], kind='mergesort').reset_index(drop=True)
        rows.to_csv(OUT / 'frozen_causal_candidates.csv', index=False)
        (OUT / 'frozen_thresholds.json').write_text(json.dumps(th, indent=2))
        paths, pcov, pdiag = old.load_paths(rows)
        results = []
        for i, c in enumerate(candidates):
            rs, dur, diag = decode(rows, c['genome'], paths, pcov, ft, fp, fcov)
            missing = float((~np.isfinite(rs)).mean()) if len(rows) else 0.0
            assert missing <= spec['integrity']['max_outcome_missing_fraction'], ('missing outcomes', missing)
            assert not any(diag.get(k, 0) for k in ('invalid_path_or_atr', 'invalid_ohlc', 'invalid_r'))
            chosen = old.portfolio(rows, rs, dur)
            m = old.metrics(rows, rs, chosen)
            assert all(math.isfinite(float(v)) for v in m.values())
            result = {'candidate_hash': c['genome_sha256'], 'primary': i == 0, 'metrics': m,
                      'gate_pass': old.gate(m, spec['stress_gate']), 'outcomes': diag}
            results.append(result)
            trades = rows.iloc[chosen].copy()
            trades['r'] = rs[chosen]; trades['duration_15m_bars'] = dur[chosen]
            trades.to_csv(OUT / ('trades_' + c['genome_sha256'] + '.csv'), index=False)
        passed = results[0]['gate_pass']
        summary = {'status': 'PASS_COMPUTE', 'label': spec['gate_interpretation']['pass_label' if passed else 'fail_label'],
                   'primary_stress_gate_pass': passed, 'continue_to_null_certification': passed,
                   'fresh_final_holdout_read': False, 'certified_edge': False, 'deployment_certified': False,
                   'v14_status_unchanged': 'FINAL_HOLDOUT_FAIL_NO_DEPLOYMENT_CERTIFICATION',
                   'results': results, 'frozen_thresholds': th,
                   'data': {'causal_candidates': len(rows), 'funding': fdiag, 'metrics': mdiag, 'paths': pdiag}}
        (OUT / 'summary.json').write_text(json.dumps(summary, indent=2))
        print(json.dumps(summary, indent=2), flush=True)
    except Exception as exc:
        (OUT / 'INVALID.json').write_text(json.dumps({'label': 'V15_STRESS_RUN_INVALID_NO_DECISION',
             'error': repr(exc), 'automatic_retry_allowed': False, 'fresh_final_holdout_read': False}, indent=2))
        raise


if __name__ == '__main__':
    main()
