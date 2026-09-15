import copy
import random
import unittest

from scripts.v17_certification_engine import (SearchEngine, WorldRequest, aggregate,
                                               constrained_pareto_rank, empirical_p,
                                               make_world_plan, phenotype_deduplicate,
                                               pareto_objective_labels, sample_constraint,
                                               wilson_upper)


def metric(score, n=200, anchors=100, phenotype=None, **changes):
    result = {"n": n, "effective_anchor_count": anchors, "expectancy_r": score,
            "lcb_expectancy_r": score,
            "profit_factor": 1.5, "max_drawdown_r": 2.0,
            "positive_month_fraction": .8, "max_symbol_trade_share": .1,
            "noise_gene_count": 0, "complexity": 2, "score": score,
            "phenotype_hash": phenotype or f"p-{score}-{n}-{anchors}"}
    result.update(changes)
    return result


class FakeEnv:
    def __init__(self):
        self.calls = {"train": 0, "selection": 0, "validation": 0}

    def random_g(self, rng):
        return {"x": rng.randrange(1_000_000), "clauses": []}

    def mutate(self, genome, rng):
        result = copy.deepcopy(genome); result["x"] = (result["x"] + rng.randrange(1, 1000)) % 1_000_000
        return result

    def cross(self, left, right, rng):
        return {"x": (left["x"] + right["x"]) // 2, "clauses": []}

    def fast(self, genome, part="train", mapping=None):
        self.calls[part] += 1
        return metric((genome["x"] % 1000) / 1000)

    def portfolio(self, genome, part, mapping=None):
        self.calls[part] += 1
        # Selection and validation rank oppositely. This proves Validation cannot
        # silently replace the Selection-frozen candidate.
        value = (genome["x"] % 1000) / 1000
        return metric(value if part == "selection" else 1 - value)


def tiny_spec(count=1):
    gate = {"minimum_trades": 1, "minimum_effective_anchors": 1,
            "minimum_expectancy_r": -2, "minimum_profit_factor": 0,
            "maximum_drawdown_r": 99, "minimum_positive_month_fraction": 0}
    return {
        "execution": {"base_seed": 17, "evaluations_per_world": 24, "islands": 2,
                      "population_per_island": 4, "generations": 3, "elite_fraction": .5,
                      "migration_every_generations": 2, "crossover_probability": .5,
                      "train_hall_of_fame_size": 8},
        "worlds": {"real": {"count": count}, "random_baseline": {"count": count},
                   "null_symbolwise_circular": {"count": count},
                   "null_within_month": {"count": count}, "no_edge_fake": {"count": count}},
        "candidate_gates": {"selection": gate, "validation": gate},
        "statistics": {"alpha": .5, "maximum_false_king_rate": 1.0},
    }


class EngineTests(unittest.TestCase):
    def test_sparse_perfect_pf_cannot_outrank_sample_qualified_genome(self):
        gate = tiny_spec()["candidate_gates"]["selection"]
        gate.update(minimum_trades=100, minimum_effective_anchors=60)
        sparse = ({"genome": {"x": 1}}, metric(50, n=3, anchors=3,
                  profit_factor=999.0, lcb_expectancy_r=10.0))
        qualified = ({"genome": {"x": 2}}, metric(.1, n=100, anchors=60))
        ranked = constrained_pareto_rank([sparse, qualified], gate)
        self.assertEqual(ranked[0][0]["genome"]["x"], 2)
        self.assertFalse(sample_constraint(sparse[1], gate)[0])
        self.assertTrue(sample_constraint(qualified[1], gate)[0])

    def test_sparse_ranking_uses_distance_to_sample_threshold(self):
        gate = tiny_spec()["candidate_gates"]["selection"]
        gate.update(minimum_trades=100, minimum_effective_anchors=60)
        far = ({"genome": {"x": 1}}, metric(99, n=3, anchors=3, profit_factor=999.0))
        near = ({"genome": {"x": 2}}, metric(-1, n=99, anchors=60))
        self.assertEqual(constrained_pareto_rank([far, near], gate)[0][0]["genome"]["x"], 2)

    def test_phenotype_deduplication_keeps_one_deterministic_representative(self):
        gate = tiny_spec()["candidate_gates"]["selection"]
        low = ({"genome": {"x": 1}}, metric(.1, phenotype="same"))
        high = ({"genome": {"x": 2}}, metric(.2, phenotype="same"))
        unique = phenotype_deduplicate([low, high], gate)
        self.assertEqual(len(unique), 1)
        self.assertEqual(unique[0][0]["genome"]["x"], 2)

    def test_dominated_candidate_is_in_a_later_pareto_front(self):
        gate = tiny_spec()["candidate_gates"]["selection"]
        dominant = ({"genome": {"x": 1}}, metric(
            .4, n=250, anchors=180, lcb_expectancy_r=.3,
            positive_month_fraction=.9, max_drawdown_r=1,
            max_symbol_trade_share=.05, complexity=1))
        dominated = ({"genome": {"x": 2}}, metric(
            .2, n=200, anchors=100, lcb_expectancy_r=.1,
            positive_month_fraction=.7, max_drawdown_r=3,
            max_symbol_trade_share=.1, complexity=2))
        ranked = constrained_pareto_rank([dominated, dominant], gate)
        self.assertEqual([x[0]["genome"]["x"] for x in ranked], [1, 2])

    def test_qualified_archive_excludes_sparse_when_capacity_is_filled(self):
        gate = tiny_spec()["candidate_gates"]["selection"]
        gate.update(minimum_trades=100, minimum_effective_anchors=60)
        qualified = [({"genome": {"x": i}}, metric(.01 * i, n=100 + i, anchors=60 + i))
                     for i in range(4)]
        sparse = [({"genome": {"x": 100 + i}}, metric(100, n=2, anchors=2,
                  profit_factor=999.0)) for i in range(4)]
        archive = constrained_pareto_rank(sparse + qualified, gate, limit=4)
        self.assertTrue(all(sample_constraint(item[1], gate)[0] for item in archive))

    def test_formal_pareto_objective_lock_must_match_engine(self):
        spec = tiny_spec()
        spec["execution"]["pareto_objectives"] = pareto_objective_labels()
        SearchEngine(FakeEnv(), spec)
        spec["execution"]["pareto_objectives"][0] = "score:max"
        with self.assertRaisesRegex(ValueError, "Pareto objectives"):
            SearchEngine(FakeEnv(), spec)

    def test_plan_is_fixed_and_seeded_by_kind(self):
        one = make_world_plan(tiny_spec(2)); two = make_world_plan(tiny_spec(2))
        self.assertEqual(one, two)
        self.assertEqual(len(one), 10)
        self.assertEqual(len({x.search_seed for x in one}), 10)

    def test_repository_spec_locks_exactly_1124_worlds(self):
        import json
        from pathlib import Path
        spec = json.loads(Path('research_specs/universal_factor_zoo_v17_certification_framework_v3.json').read_text())
        plan = make_world_plan(spec)
        self.assertEqual(len(plan), 1124)
        self.assertEqual(sum(x.kind == 'circular' for x in plan), 500)
        self.assertEqual(sum(x.kind == 'month' for x in plan), 500)
        self.assertEqual(spec['execution']['evaluations_per_world'], 3840)
        self.assertFalse(spec['execution']['validation_may_select_candidate'])

    def test_full_budget_and_selection_freeze(self):
        env, events = FakeEnv(), []
        request = WorldRequest("real:0000", "real", 0, 123, None, "identity")
        result = SearchEngine(env, tiny_spec(), events.append).evolve(request)
        self.assertEqual(result["actual_train_metric_calls"], 24)
        self.assertEqual(env.calls["train"], 24)
        self.assertEqual(env.calls["validation"], 1)
        self.assertAlmostEqual(result["validation"]["score"],
                               1 - result["selection"]["score"])
        self.assertEqual(events[0]["event"], "world_start")
        self.assertEqual(events[-1]["event"], "world_end")
        self.assertTrue(any(x["event"] == "migration" for x in events))
        self.assertTrue(any(x["event"] == "death" for x in events))
        summaries = [x for x in events if x["event"] == "generation_summary"]
        self.assertTrue(summaries)
        self.assertEqual(summaries[0]["fitness_snapshot"]["n"], 200)
        self.assertIn("effective_anchor_count", summaries[0]["fitness_snapshot"])

    def test_new_world_restarts_population(self):
        spec = tiny_spec(); env = FakeEnv()
        a, b = [], []
        SearchEngine(env, spec, a.append).evolve(WorldRequest("circular:0000", "circular", 0, 10, 20, "c"))
        SearchEngine(env, spec, b.append).evolve(WorldRequest("circular:0001", "circular", 1, 11, 21, "c"))
        births_a = [x["genome_hash"] for x in a if x["event"] == "organism_birth"][:8]
        births_b = [x["genome_hash"] for x in b if x["event"] == "organism_birth"][:8]
        self.assertNotEqual(births_a, births_b)

    def test_telemetry_on_off_is_result_and_rng_equivalent(self):
        request = WorldRequest("real:0000", "real", 0, 123, None, "identity")
        events = []
        with_telemetry = SearchEngine(FakeEnv(), tiny_spec(), events.append).evolve(request)
        without_telemetry = SearchEngine(FakeEnv(), tiny_spec()).evolve(request)
        self.assertEqual(with_telemetry, without_telemetry)
        self.assertTrue(events)

    def test_empirical_p_includes_plus_one(self):
        self.assertEqual(empirical_p(3, [1, 2, 3, 4]), 3 / 5)
        self.assertEqual(empirical_p(None, [1]), 1)

    def test_false_king_gate_uses_one_sided_wilson_upper_bound(self):
        self.assertLess(wilson_upper(1, 100), .05)
        self.assertGreater(wilson_upper(2, 100), .05)

    def test_aggregate_refuses_missing_or_short_world(self):
        spec = tiny_spec()
        with self.assertRaisesRegex(ValueError, "locked world plan"):
            aggregate([], spec)
        records = []
        for request in make_world_plan(spec):
            records.append({"world": request.__dict__, "status": "COMPLETED",
                            "actual_train_metric_calls": 24, "world_statistic": 1,
                            "validation_gate_pass": True})
        self.assertEqual(aggregate(records, spec)["world_count"], 5)
        records[0]["actual_train_metric_calls"] = 23
        with self.assertRaisesRegex(ValueError, "evaluation budget"):
            aggregate(records, spec)


if __name__ == "__main__":
    unittest.main()
