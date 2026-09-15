#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import math
import statistics
from pathlib import Path

import universal_evolution_v14_core as base
from universal_evolution_v14_funding_aware_core_v2 import Env as RandomEnv
from universal_evolution_v15_breeding_core_v1 import Env, wd

BASE_SPEC = 'research_specs/universal_factor_zoo_v14_funding_aware_evolution_v2.json'
V15_SPEC = 'research_specs/universal_factor_zoo_v15_breeding_generation1.json'


def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def median(xs):
    z = [float(x) for x in xs if x is not None and math.isfinite(float(x))]
    return statistics.median(z) if z else None


def parent_pool(root='parent_stage1'):
    paths = list(Path(root).rglob('worlds.json'))
    if len(paths) != 1:
        raise RuntimeError(f'expected exactly one parent worlds.json, got {paths}')
    worlds = read_json(paths[0])
    candidates = []
    for w in worlds:
        if w.get('world_type') != 'real':
            continue
        for item in w.get('top') or []:
            g = item.get('genome')
            vm = item.get('validation') or {}
            score = vm.get('score')
            if not isinstance(g, dict) or score is None:
                continue
            if any(c.get('kind') == 'noise' for c in g.get('clauses', [])):
                continue
            try:
                score = float(score)
            except Exception:
                continue
            if math.isfinite(score):
                candidates.append((score, g))
    candidates.sort(key=lambda x: x[0], reverse=True)

    spec = read_json(V15_SPEC)
    limit = int(spec['parent_pool']['maximum_unique_parents'])
    out = []
    seen = set()
    for score, g in candidates:
        s = base.sig(g)
        if s in seen:
            continue
        seen.add(s)
        out.append(g)
        if len(out) >= limit:
            break
    if not out:
        raise RuntimeError('frozen parent pool is empty')
    return out


def write_result(out, mode, worlds, pool_size=None, bred_initial=None, extra=None):
    p = Path(out)
    p.mkdir(parents=True, exist_ok=True)
    data = {
        'version': 'universal_factor_zoo_v15_breeding_generation1',
        'mode': mode,
        'worlds': [wd(x) for x in worlds],
        'parent_pool_size': pool_size,
        'bred_initial_genomes_per_world': bred_initial,
        'funding_cashflow_in_outcome': True,
        'retired_final_stress_read': False,
        'fresh_final_holdout_read': False,
        'certified_edge': False,
        'deployment_certified': False,
    }
    if extra:
        data.update(extra)
    (p / 'results.json').write_text(json.dumps(data, indent=2, sort_keys=True), encoding='utf-8')
    summary = {
        'version': data['version'],
        'mode': mode,
        'world_count': len(worlds),
        'validation_pass_worlds': sum(int(x.validation_pass_count or 0) > 0 for x in worlds),
        'median_best_validation_score': median([x.best_validation_score for x in worlds]),
        'parent_pool_size': pool_size,
        'bred_initial_genomes_per_world': bred_initial,
        'funding_cashflow_in_outcome': True,
        'retired_final_stress_read': False,
        'fresh_final_holdout_read': False,
    }
    if extra:
        summary.update(extra)
    (p / 'summary.json').write_text(json.dumps(summary, indent=2, sort_keys=True), encoding='utf-8')
    print(json.dumps(summary, indent=2, sort_keys=True), flush=True)


def validate_spec_alignment(v15, env):
    assert v15['status'] == 'PREREGISTERED_BEFORE_GENERATION_SEARCH'
    assert v15['locked_inputs']['rows_expected'] == env.spec['locked_inputs']['rows_expected'] == 806043
    assert v15['locked_inputs']['primitive_market_genes'] == env.spec['locked_inputs']['primitive_market_genes'] == 54
    assert v15['locked_inputs']['market_template_universe'] == env.spec['locked_inputs']['market_template_universe'] == 5211
    assert v15['outcome_decoder']['funding_cashflow_in_outcome'] is True
    assert env.spec['outcome_decoder']['funding_cashflow_in_outcome'] is True
    assert v15['evolution']['evaluations_per_world'] == env.spec['evolution']['evaluations_per_world'] == 1536
    assert v15['evolution']['islands'] == env.spec['evolution']['islands'] == 8
    assert v15['evolution']['population_per_island'] == env.spec['evolution']['population_per_island'] == 16
    assert v15['evolution']['generations'] == env.spec['evolution']['generations'] == 12
    assert v15['initial_population_breeding']['bred_descendants_per_island'] == 4
    assert v15['initial_population_breeding']['fresh_random_per_island'] == 12
    assert v15['fresh_final_holdout']['read_during_this_stage1_generation'] is False


def run_mode(args):
    v15 = read_json(V15_SPEC)
    seed_base = int(v15['evolution']['base_seed'])

    if args.mode == 'random':
        env = RandomEnv(BASE_SPEC)
        validate_spec_alignment(v15, env)
        worlds = []
        start = args.group * 4
        stop = min(start + 4, int(v15['controls']['random_search']['seed_count']))
        for i in range(start, stop):
            print(f'V15 RANDOM world {i}', flush=True)
            worlds.append(env.random_world(i, seed_base + 50000 + i))
        write_result(args.out, 'random', worlds, pool_size=None, bred_initial=0, extra={
            'group': args.group,
            'parent_seeding_used': False,
            'market_templates': 5211,
            'primitive_genes': 54,
        })
        return

    env = Env(BASE_SPEC)
    validate_spec_alignment(v15, env)
    pool = parent_pool(args.parent_stage1)
    expected_bred = 32

    if args.mode == 'smoke':
        w, bred = env.evolve_bred(0, seed_base, pool, None, 'smoke', None, True)
        write_result(args.out, 'smoke', [w], len(pool), bred, {
            'smoke_only': True,
            'parent_seeding_used': True,
            'market_templates': 5211,
            'primitive_genes': 54,
        })
        return

    worlds = []
    bred_counts = []
    if args.mode == 'real':
        start = args.group * 4
        stop = min(start + 4, int(v15['evolution']['real_seed_count']))
        for i in range(start, stop):
            print(f'V15 BRED REAL world {i}', flush=True)
            w, bred = env.evolve_bred(i, seed_base + i, pool, None, 'real')
            worlds.append(w); bred_counts.append(bred)
    elif args.mode == 'null':
        total = int(v15['controls']['discovery_nulls']['world_count'])
        start = args.group * 10
        stop = min(start + 10, total)
        for i in range(start, stop):
            fam = 'symbolwise_circular_outcome_shift' if i < 20 else 'within_month_outcome_permutation'
            seed = seed_base + 100000 + i
            print(f'V15 BRED NULL world {i} family={fam}', flush=True)
            mp = env.nullmap(fam, seed + 777777)
            w, bred = env.evolve_bred(i, seed, pool, mp, 'null', fam)
            worlds.append(w); bred_counts.append(bred)
    else:
        raise SystemExit(args.mode)

    if any(x != expected_bred for x in bred_counts):
        raise AssertionError(('unexpected initial bred counts', bred_counts))
    write_result(args.out, args.mode, worlds, len(pool), expected_bred, {
        'group': args.group,
        'parent_seeding_used': True,
        'market_templates': 5211,
        'primitive_genes': 54,
    })


def aggregate(args):
    root = Path(args.parts)
    worlds = []
    pool_sizes = set()
    for p in root.rglob('results.json'):
        d = read_json(p)
        if d.get('version') != 'universal_factor_zoo_v15_breeding_generation1':
            continue
        if d.get('mode') == 'smoke':
            continue
        worlds.extend(d.get('worlds', []))
        if d.get('parent_pool_size') is not None:
            pool_sizes.add(int(d['parent_pool_size']))

    real = [x for x in worlds if x.get('world_type') == 'real']
    rnd = [x for x in worlds if x.get('world_type') == 'random']
    nul = [x for x in worlds if x.get('world_type') == 'null']
    if (len(real), len(rnd), len(nul)) != (8, 8, 40):
        raise SystemExit(f'incomplete v15 parts real={len(real)} random={len(rnd)} null={len(nul)}')
    if len(pool_sizes) != 1:
        raise SystemExit(f'inconsistent parent pool sizes: {pool_sizes}')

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
        'version': 'universal_factor_zoo_v15_breeding_generation1',
        'status': 'PASS_STAGE1_COMPUTE',
        'label': 'V15_BREEDING_DISCOVERY_DIAGNOSTIC',
        'certified_edge': False,
        'deployment_certified': False,
        'funding_cashflow_in_outcome': True,
        'parent_pool_size': next(iter(pool_sizes)),
        'bred_fraction_generation0': 0.25,
        'bred_initial_genomes_per_real_or_null_world': 32,
        'retired_final_stress_read': False,
        'fresh_final_holdout_read': False,
        'real': {
            'worlds': len(real),
            'median_best_validation_score': rmed,
            'validation_pass_worlds': len(pass_real),
        },
        'random': {
            'worlds': len(rnd),
            'median_best_validation_score': qmed,
            'validation_pass_worlds': sum(int(x.get('validation_pass_count') or 0) > 0 for x in rnd),
        },
        'null': {
            'worlds': len(nul),
            'median_best_validation_score': nmed,
            'validation_pass_worlds': sum(int(x.get('validation_pass_count') or 0) > 0 for x in nul),
            'families': fams,
        },
        'continue_to_retired_final_stress': continue_ok,
        'best_real_world': best,
        'next_action': 'FREEZE_CANDIDATES_AND_RUN_RETIRED_FINAL_STRESS_WITHOUT_MUTATION' if continue_ok else 'STOP_GENERATION_NO_GATE_CHANGES',
        'notes': [
            'Generation-0 real/null populations are 25% mutated descendants from the frozen pre-Final parent pool and 75% fresh random genomes.',
            'Equal-budget Random Search receives no inherited parents.',
            'The retired v14 Final window is not read by this Stage1 search.',
            'The fresh 2026-03-13..2026-09-01 holdout is not read.',
            'This stage is discovery only and cannot certify an edge.'
        ],
    }

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / 'summary.json').write_text(json.dumps(summary, indent=2, sort_keys=True), encoding='utf-8')
    (out / 'worlds.json').write_text(json.dumps(worlds, indent=2, sort_keys=True), encoding='utf-8')
    report = [
        '# Universal Factor Zoo v15 — Breeding Generation 1',
        '',
        f"Status: **{summary['status']}**",
        f"Parent pool: **{summary['parent_pool_size']}** unique frozen genomes",
        f"Real median: **{rmed}**",
        f"Random median: **{qmed}**",
        f"Discovery-null median: **{nmed}**",
        f"Real fixed-gate validation pass worlds: **{len(pass_real)}/8**",
        f"Advance to retired-Final stress: **{continue_ok}**",
        '',
        'No retired-Final outcomes and no fresh Final data were read during generation search.'
    ]
    (out / 'REPORT.md').write_text('\n'.join(report) + '\n', encoding='utf-8')
    print(json.dumps(summary, indent=2, sort_keys=True), flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--mode', choices=['smoke', 'real', 'random', 'null', 'aggregate'], required=True)
    ap.add_argument('--group', type=int, default=0)
    ap.add_argument('--out', default='backtest_results/universal_factor_zoo_v15_breeding_generation1')
    ap.add_argument('--parts', default='parts')
    ap.add_argument('--parent-stage1', default='parent_stage1')
    args = ap.parse_args()
    aggregate(args) if args.mode == 'aggregate' else run_mode(args)


if __name__ == '__main__':
    main()
