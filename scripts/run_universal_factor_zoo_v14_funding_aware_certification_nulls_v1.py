#!/usr/bin/env python3
from __future__ import annotations

import argparse
import glob
import json
import math
from pathlib import Path

import numpy as np

from universal_evolution_v14_funding_aware_core_v2 import Env, wd

BASE_SPEC = 'research_specs/universal_factor_zoo_v14_funding_aware_evolution_v2.json'
CERT_SPEC = 'research_specs/universal_factor_zoo_v14_funding_aware_certification_nulls_v1.json'


def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def finite_scores(worlds):
    out = []
    for w in worlds:
        x = w.get('best_validation_score')
        if x is not None and math.isfinite(float(x)):
            out.append(float(x))
    return out


def run_group(args):
    cert = read_json(CERT_SPEC)
    env = Env(BASE_SPEC)
    design = cert['null_design']
    groups = int(design['groups'])
    per = int(design['worlds_per_group'])
    total = int(design['world_count'])
    assert groups * per == total == 200
    assert int(env.spec['evolution']['evaluations_per_world']) == int(design['evaluations_per_world']) == 1536
    assert env.spec['outcome_decoder']['funding_cashflow_in_outcome'] is True
    assert 0 <= args.group < groups

    start = args.group * per
    stop = min(start + per, total)
    base = int(design['seed_base'])
    off = int(design['nullmap_seed_offset'])
    worlds = []

    for i in range(start, stop):
        fam = 'symbolwise_circular_outcome_shift' if i < 100 else 'within_month_outcome_permutation'
        seed = base + i
        print(f'FUNDING-AWARE CERT NULL world {i} family={fam} seed={seed}', flush=True)
        mp = env.nullmap(fam, seed + off)
        worlds.append(env.evolve(i, seed, mp, 'null_cert', fam))

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    payload = {
        'version': cert['version'],
        'mode': 'null_cert',
        'group': args.group,
        'worlds': [wd(w) for w in worlds],
        'funding_cashflow_in_outcome': True,
        'final_holdout_read': False,
        'stage1_rules_changed': False,
        'evaluations_per_world': 1536,
    }
    (out / 'results.json').write_text(json.dumps(payload, indent=2, sort_keys=True), encoding='utf-8')
    scores = finite_scores(payload['worlds'])
    summary = {
        'mode': 'null_cert',
        'group': args.group,
        'world_count': len(worlds),
        'families': sorted(set(w.null_family for w in worlds)),
        'validation_pass_worlds': sum(int(w.validation_pass_count or 0) > 0 for w in worlds),
        'median_best_validation_score': float(np.median(scores)) if scores else None,
        'funding_cashflow_in_outcome': True,
        'final_holdout_read': False,
    }
    (out / 'summary.json').write_text(json.dumps(summary, indent=2, sort_keys=True), encoding='utf-8')
    print(json.dumps(summary, indent=2, sort_keys=True), flush=True)


def aggregate(args):
    cert = read_json(CERT_SPEC)
    observed = cert['locked_observed_stage1_statistics']

    parent_paths = glob.glob(str(Path(args.stage1) / '**' / 'summary.json'), recursive=True)
    if len(parent_paths) != 1:
        raise SystemExit(f'expected exactly one frozen Stage 1 summary, got {parent_paths}')
    stage1 = read_json(parent_paths[0])
    assert stage1['final_holdout_read'] is False
    assert stage1['funding_cashflow_in_outcome'] is True
    assert stage1['continue_to_200_plus_nulls'] is True
    assert int(stage1['real']['worlds']) == int(observed['real_worlds']) == 8
    assert int(stage1['real']['validation_pass_worlds']) == int(observed['real_validation_pass_worlds']) == 1
    assert abs(float(stage1['real']['median_best_validation_score']) - float(observed['real_median_best_validation_score'])) < 1e-12
    assert abs(float(stage1['best_real_world']['best_validation_score']) - float(observed['best_real_validation_score'])) < 1e-12

    worlds = []
    for p in Path(args.parts).rglob('results.json'):
        d = read_json(p)
        if d.get('mode') == 'null_cert':
            assert d.get('funding_cashflow_in_outcome') is True
            worlds.extend(d.get('worlds', []))

    if len(worlds) != 200:
        raise SystemExit(f'incomplete certification null parts: {len(worlds)} != 200')
    ids = [int(w['run_idx']) for w in worlds]
    if len(set(ids)) != 200 or set(ids) != set(range(200)):
        raise SystemExit('certification null run_idx coverage is not exactly 0..199')

    obs = float(observed['best_real_validation_score'])
    alpha = float(cert['certification_test']['family_alpha'])
    fam_summary = {}
    family_ps = []

    for fam, expected in cert['null_design']['families'].items():
        z = [w for w in worlds if w.get('null_family') == fam]
        if len(z) != int(expected):
            raise SystemExit(f'{fam} count {len(z)} != {expected}')
        scores = finite_scores(z)
        ge = sum((w.get('best_validation_score') is not None and math.isfinite(float(w['best_validation_score'])) and float(w['best_validation_score']) >= obs) for w in z)
        p = (1 + ge) / (1 + len(z))
        family_ps.append(p)
        arr = np.asarray(scores, dtype=float)
        fam_summary[fam] = {
            'worlds': len(z),
            'worlds_with_finite_best_score': len(scores),
            'validation_pass_worlds': sum(int(w.get('validation_pass_count') or 0) > 0 for w in z),
            'count_best_score_ge_observed': ge,
            'empirical_p': p,
            'median_best_validation_score': float(np.median(arr)) if len(arr) else None,
            'p95_best_validation_score': float(np.quantile(arr, 0.95)) if len(arr) else None,
            'p99_best_validation_score': float(np.quantile(arr, 0.99)) if len(arr) else None,
            'max_best_validation_score': float(np.max(arr)) if len(arr) else None,
            'family_pass': bool(p <= alpha),
        }

    binding_p = max(family_ps)
    passed = all(x <= alpha for x in family_ps)
    label = cert['interpretation']['pass_label'] if passed else cert['interpretation']['fail_label']

    all_ge = sum((w.get('best_validation_score') is not None and math.isfinite(float(w['best_validation_score'])) and float(w['best_validation_score']) >= obs) for w in worlds)
    overall_p = (1 + all_ge) / (1 + len(worlds))

    summary = {
        'version': cert['version'],
        'status': 'PASS_COMPUTE',
        'label': label,
        'null_certification_pass': passed,
        'null_certified_candidate': passed,
        'certified_edge': False,
        'deployment_certified': False,
        'funding_cashflow_in_outcome': True,
        'final_holdout_read': False,
        'observed_stage1_best_real_validation_score': obs,
        'observed_stage1_real_median_best_validation_score': float(observed['real_median_best_validation_score']),
        'null_worlds': 200,
        'evaluations_per_null_world': 1536,
        'family_alpha': alpha,
        'binding_empirical_p': binding_p,
        'overall_empirical_p_diagnostic': overall_p,
        'overall_count_best_score_ge_observed': all_ge,
        'families': fam_summary,
        'next_action': 'PREREGISTER_AND_OPEN_FINAL_HOLDOUT_ONCE' if passed else 'PAUSE_OR_START_A_NEW_PREREGISTERED_DISCOVERY_CYCLE_WITHOUT_OPENING_FINAL',
        'notes': [
            'Hardest preregistered null family is binding.',
            'Realized funding cashflow is included from generation 1 in all null searches.',
            'Passing this stage yields only a null-certified research candidate; deployment remains uncertified until one untouched Final Holdout test passes.',
            'Final Holdout remains unopened in this workflow.'
        ],
    }

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / 'summary.json').write_text(json.dumps(summary, indent=2, sort_keys=True), encoding='utf-8')
    (out / 'null_worlds.json').write_text(json.dumps(worlds, indent=2, sort_keys=True), encoding='utf-8')
    report = [
        '# Universal Factor Zoo v14 — Funding-Aware 200 Null Certification',
        '',
        f"Status: **{summary['status']}**",
        f"Label: **{summary['label']}**",
        f"Observed best real validation score: **{obs:.9f}**",
        f"Binding empirical p: **{binding_p:.6f}**",
        f"Null certification pass: **{passed}**",
        '',
    ]
    for fam, x in fam_summary.items():
        report += [
            f'## {fam}',
            f"- worlds: {x['worlds']}",
            f"- empirical p: {x['empirical_p']:.6f}",
            f"- count >= observed: {x['count_best_score_ge_observed']}",
            f"- median: {x['median_best_validation_score']}",
            f"- p95: {x['p95_best_validation_score']}",
            f"- p99: {x['p99_best_validation_score']}",
            f"- max: {x['max_best_validation_score']}",
            '',
        ]
    report += [
        'Realized funding is included in every outcome.',
        'Final Holdout was not read.',
        'This is a null-search certification step, not deployment certification.'
    ]
    (out / 'REPORT.md').write_text('\n'.join(report) + '\n', encoding='utf-8')
    print(json.dumps(summary, indent=2, sort_keys=True), flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--mode', choices=['group', 'aggregate'], required=True)
    ap.add_argument('--group', type=int, default=0)
    ap.add_argument('--out', default='backtest_results/universal_factor_zoo_v14_funding_aware_certification_nulls_v1')
    ap.add_argument('--parts', default='parts')
    ap.add_argument('--stage1', default='stage1')
    args = ap.parse_args()
    if args.mode == 'group':
        run_group(args)
    else:
        aggregate(args)


if __name__ == '__main__':
    main()
