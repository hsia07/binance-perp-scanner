#!/usr/bin/env python3
from __future__ import annotations

import copy
import random

import universal_evolution_v14_core as base
from universal_evolution_v14_funding_aware_core_v2 import Env as FundingEnv


class Env(FundingEnv):
    """v15 generation wrapper around the frozen v14 funding-aware engine.

    Search grammar, factor inputs, outcome decoding, gates, fitness, portfolio rules,
    mutation, crossover and migration are inherited unchanged. The only search
    change is the preregistered composition of generation-0 populations: 25% are
    mutated descendants of a frozen parent pool and 75% are fresh random genomes.
    """

    def _descendant(self, parent, rng):
        parent_sig = base.sig(parent)
        for _ in range(200):
            child = self.mutate(parent, rng)
            if base.sig(child) != parent_sig:
                return child
        raise RuntimeError('could not produce a non-clone parent descendant')

    def _initial_population(self, rng, parent_pool, islands, popn, smoke=False):
        if not parent_pool:
            raise RuntimeError('v15 breeding requires a non-empty frozen parent pool')

        if smoke:
            bred = max(1, int(round(popn * 0.25)))
        else:
            bred = 4
            if popn != 16:
                raise AssertionError(('unexpected preregistered population size', popn))

        pops = []
        parent_cursor = 0
        for _island in range(islands):
            pop = []
            seen = set()
            made = 0
            attempts = 0
            while made < bred:
                attempts += 1
                if attempts > 5000:
                    raise RuntimeError('failed to create unique bred initial population')
                parent = parent_pool[parent_cursor % len(parent_pool)]
                parent_cursor += 1
                child = self._descendant(parent, rng)
                s = base.sig(child)
                if s in seen:
                    continue
                seen.add(s)
                pop.append(child)
                made += 1

            while len(pop) < popn:
                child = self.random_g(rng)
                s = base.sig(child)
                if s in seen:
                    continue
                seen.add(s)
                pop.append(child)
            pops.append(pop)
        return pops, bred * islands

    def evolve_bred(self, idx, seed, parent_pool, mp=None, typ='real', fam=None, smoke=False):
        rng = random.Random(seed)
        ev = self.spec['evolution']
        islands = 2 if smoke else int(ev['islands'])
        popn = 6 if smoke else int(ev['population_per_island'])
        gens = 2 if smoke else int(ev['generations'])
        elite = max(1, int(round(popn * float(ev['elite_fraction_per_island']))))

        pops, bred_initial = self._initial_population(rng, parent_pool, islands, popn, smoke)
        cache = {}
        hall = {}
        budget = 0

        for gen in range(gens):
            ranked_by_island = []
            for pop in pops:
                items = []
                for g in pop:
                    s = base.sig(g)
                    if s not in cache:
                        cache[s] = self.fast(g, 'train', mp)
                    items.append((g, cache[s]))
                    budget += 1
                    if s not in hall or cache[s]['score'] > hall[s][1]['score']:
                        hall[s] = (copy.deepcopy(g), dict(cache[s]))
                ranks = self.prank(items)
                ranked = [(g, m, z) for (g, m), z in zip(items, ranks)]
                ranked.sort(key=lambda q: (q[2], -q[1]['score']))
                ranked_by_island.append(ranked)

            next_pops = []
            for ranked in ranked_by_island:
                elites = []
                phenotype_seen = set()
                for g, m, _ in ranked:
                    h = m.get('phenotype_hash')
                    if h in phenotype_seen:
                        continue
                    phenotype_seen.add(h)
                    elites.append(copy.deepcopy(g))
                    if len(elites) >= elite:
                        break
                if not elites:
                    elites = [self.random_g(rng)]

                children = elites[:]
                seen = {base.sig(x) for x in children}
                tries = 0
                while len(children) < popn and tries < popn * 100:
                    tries += 1
                    if rng.random() < float(ev['crossover_probability']) and len(elites) >= 2:
                        child = self.cross(*rng.sample(elites, 2), rng)
                    else:
                        child = copy.deepcopy(rng.choice(elites))
                    child = self.mutate(child, rng)
                    s = base.sig(child)
                    if s not in seen:
                        seen.add(s)
                        children.append(child)
                while len(children) < popn:
                    child = self.random_g(rng)
                    s = base.sig(child)
                    if s not in seen:
                        seen.add(s)
                        children.append(child)
                next_pops.append(children)

            if (gen + 1) % int(ev['migration_every_generations']) == 0 and islands > 1:
                best = [copy.deepcopy(r[0][0]) for r in ranked_by_island]
                for i in range(islands):
                    next_pops[(i + 1) % islands][-1] = best[i]
            pops = next_pops

        expected = islands * popn * gens
        assert budget == expected
        world = self.finalize(hall, mp, typ, idx, seed, fam, budget)
        return world, bred_initial


wd = base.wd
