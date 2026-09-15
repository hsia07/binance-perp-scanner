import copy
import random
import unittest

from scripts.v17_certification_engine import (SearchEngine, WorldRequest, aggregate,
                                               empirical_p, make_world_plan, wilson_upper)


def metric(score):
    return {"n": 200, "effective_anchor_count": 100, "expectancy_r": score,
            "profit_factor": 1.5, "max_drawdown_r": 2.0,
            "positive_month_fraction": .8, "max_symbol_trade_share": .1,
            "noise_gene_count": 0, "score": score}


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
    def test_plan_is_fixed_and_seeded_by_kind(self):
        one = make_world_plan(tiny_spec(2)); two = make_world_plan(tiny_spec(2))
        self.assertEqual(one, two)
        self.assertEqual(len(one), 10)
        self.assertEqual(len({x.search_seed for x in one}), 10)

    def test_repository_spec_locks_exactly_1124_worlds(self):
        import json
        from pathlib import Path
        spec = json.loads(Path('research_specs/universal_factor_zoo_v17_certification_framework_v2.json').read_text())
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
