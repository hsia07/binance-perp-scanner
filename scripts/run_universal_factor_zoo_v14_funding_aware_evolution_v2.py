#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import statistics
from pathlib import Path

from universal_evolution_v14_funding_aware_core_v2 import Env, wd

SPEC = 'research_specs/universal_factor_zoo_v14_funding_aware_evolution_v2.json'


def median(xs):
    z = [float(x) for x in xs if x is not None]
    return statistics.median(z) if z else None


def write_result(out, mode, worlds, extra=None):
    p = Path(out)
    p.mkdir(parents=True, exist_ok=True)
    data = {
        'version': 'universal_factor_zoo_v14_funding_aware_evolution_v2',
        'mode': mode,
        'worlds': [wd(x) for x in worlds],
        'funding_cashflow_in_outcome': True,
        'final_holdout_read': False,
        'strategy_selection_only_inside_preregistered_protocol': True,
    }
    if extra:
        data.update(extra)
    (p / 'results.json').write_text(json.dumps(data, indent=2, sort_keys=True), encoding='utf-8')
    summary = {
        'version': data['version'],
        'mode': mode,
        'world_count': len(worlds),
        'validation_pass_worlds': sum(x.validation_pass_count > 0 for x in worlds),
        'median_best_validation_score': median([x.best_validation_score for x in worlds]),
        'funding_cashflow_in_outcome': True,
        'final_holdout_read': False,
    }
    if extra:
        summary.update(extra)
    (p / 'summary.json').write_text(json.dumps(summary, indent=2, sort_keys=True), encoding='utf-8')
    print(json.dumps(summary, indent=2, sort_keys=True), flush=True)


def run_mode(args):
    env = Env(SPEC)
    sp = env.spec
    base = int(sp['evolution']['base_seed'])
    assert len(env.unary) + len(env.thresh) + len(env.pair) == int(sp['locked_inputs']['market_template_universe']) == 5211
    assert sp['outcome_decoder']['funding_cashflow_in_outcome'] is True

    if args.mode == 'smoke':
        w = env.evolve(0, base, None, 'smoke', None, True)
        write_result(args.out, 'smoke', [w], {
            'market_templates': 5211,
            'primitive_genes': 54,
            'smoke_only': True,
        })
        return

    worlds = []
    if args.mode == 'real':
        start = args.group * 4
        stop = min(start + 4, int(sp['evolution']['real_seed_count']))
        for i in range(start, stop):
            print(f'FUNDING-AWARE REAL world {i}', flush=True)
            worlds.append(env.evolve(i, base + i, None, 'real'))
    elif args.mode == 'random':
        start = args.group * 4
        stop = min(start + 4, int(sp['controls']['random_search']['seed_count']))
        for i in range(start, stop):
            print(f'FUNDING-AWARE RANDOM world {i}', flush=True)
            worlds.append(env.random_world(i, base + 50000 + i))
    elif args.mode == 'null':
        total = int(sp['controls']['discovery_nulls']['world_count'])
        start = args.group * 10
        stop = min(start + 10, total)
        for i in range(start, stop):
            fam = 'symbolwise_circular_outcome_shift' if i < 20 else 'within_month_outcome_permutation'
            seed = base + 100000 + i
            print(f'FUNDING-AWARE NULL world {i} family={fam}', flush=True)
            mp = env.nullmap(fam, seed + 777777)
            worlds.append(env.evolve(i, seed, mp, 'null', fam))
    else:
        raise SystemExit(args.mode)

    write_result(args.out, args.mode, worlds, {
        'group': args.group,
        'market_templates': 5211,
        'primitive_genes': 54,
    })


def aggregate(args):
    root = Path(args.parts)
    worlds = []
    for p in root.rglob('results.json'):
        try:
            d = json.loads(p.read_text())
        except Exception:
            continue
        if d.get('mode') == 'smoke':
            continue
        worlds.extend(d.get('worlds', []))

    real = [x for x in worlds if x.get('world_type') == 'real']
    rnd = [x for x in worlds if x.get('world_type') == 'random']
    nul = [x for x in worlds if x.get('world_type') == 'null']
    if (len(real), len(rnd), len(nul)) != (8, 8, 40):
        raise SystemExit(f'incomplete parts real={len(real)} random={len(rnd)} null={len(nul)}')

    rmed = median([x.get('best_validation_score') for x in real])
    qmed = median([x.get('best_validation_score') for x in rnd])
    nmed = median([x.get('best_validation_score') for x in nul])
    pass_real = [x for x in real if int(x.get('validation_pass_count') or 0) > 0]
    continue_ok = bool(pass_real and rmed is not None and qmed is not None and nmed is not None and rmed > qmed and rmed > nmed)
    best = max((x for x in real if x.get('best_validation_score') is not None), key=lambda x: x['best_validation_score'], default=None)

    fams = {}
    for fam in ('symbolwise_circular_outcome_shift', 'within_month_outcome_permutation'):
        z = [x for x in nul if x.get('null_family') == fam]
        fams[fam] = {
            'worlds': len(z),
            'median_best_validation_score': median([x.get('best_validation_score') for x in z]),
            'validation_pass_worlds': sum(int(x.get('validation_pass_count') or 0) > 0 for x in z),
        }

    summary = {
        'version': 'universal_factor_zoo_v14_funding_aware_evolution_v2',
        'status': 'PASS_STAGE1_COMPUTE',
        'label': 'FUNDING_AWARE_DISCOVERY_DIAGNOSTIC',
        'certified_edge': False,
        'deployment_certified': False,
        'funding_cashflow_in_outcome': True,
        'final_holdout_read': False,
        'market_template_universe': 5211,
        'primitive_market_genes': 54,
        'real': {'worlds': len(real), 'median_best_validation_score': rmed, 'validation_pass_worlds': len(pass_real)},
        'random': {'worlds': len(rnd), 'median_best_validation_score': qmed, 'validation_pass_worlds': sum(int(x.get('validation_pass_count') or 0) > 0 for x in rnd)},
        'null': {
            'worlds': len(nul),
            'median_best_validation_score': nmed,
            'validation_pass_worlds': sum(int(x.get('validation_pass_count') or 0) > 0 for x in nul),
            'families': fams,
        },
        'continue_to_200_plus_nulls': continue_ok,
        'best_real_world': best,
        'notes': [
            'Realized funding is included from generation 1 in every outcome.',
            '40 discovery nulls are diagnostic only.',
            'At least 200 preregistered certification null worlds are still required before any certified-edge claim.',
            'Final Holdout remains unopened.'
        ],
    }

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / 'summary.json').write_text(json.dumps(summary, indent=2, sort_keys=True), encoding='utf-8')
    (out / 'worlds.json').write_text(json.dumps(worlds, indent=2, sort_keys=True), encoding='utf-8')
    report = [
        '# Universal Factor Zoo v14 — Funding-Aware Evolution v2',
        '',
        f"Status: **{summary['status']}**",
        f"Real median: **{rmed}**",
        f"Random median: **{qmed}**",
        f"Discovery-null median: **{nmed}**",
        f"Real fixed-gate validation pass worlds: **{len(pass_real)}/8**",
        f"Continue to 200+ null certification: **{continue_ok}**",
        '',
        'Funding cashflow is included in all outcomes. Final Holdout was not read.'
    ]
    (out / 'REPORT.md').write_text('\n'.join(report) + '\n', encoding='utf-8')
    print(json.dumps(summary, indent=2, sort_keys=True), flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--mode', choices=['smoke', 'real', 'random', 'null', 'aggregate'], required=True)
    ap.add_argument('--group', type=int, default=0)
    ap.add_argument('--out', default='backtest_results/universal_factor_zoo_v14_funding_aware_evolution_v2')
    ap.add_argument('--parts', default='parts')
    a = ap.parse_args()
    aggregate(a) if a.mode == 'aggregate' else run_mode(a)


if __name__ == '__main__':
    main()
