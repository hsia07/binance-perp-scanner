#!/usr/bin/env python3
"""v17 fixed-budget search and world accounting.

This module contains no artifact download, Final access, or optional stopping.
The environment supplies point-in-time factors and outcome mappings.  Every
world gets a fresh RNG and population, then follows the same Train -> Selection
freeze -> Validation path.
"""
from __future__ import annotations

import copy
import heapq
import hashlib
import json
import math
import random
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable


def canonical(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def digest(value) -> str:
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def transform_digest(request, mapping) -> str:
    h = hashlib.sha256()
    h.update(canonical({"transform": request.transform, "seed": request.transform_seed}).encode())
    if mapping is not None:
        h.update(mapping.tobytes() if hasattr(mapping, "tobytes") else canonical(mapping).encode())
    return h.hexdigest()


def passes_gate(metric: dict, gate: dict) -> bool:
    ok = bool(
        metric["n"] >= gate["minimum_trades"]
        and metric["effective_anchor_count"] >= gate["minimum_effective_anchors"]
        and metric["expectancy_r"] >= gate["minimum_expectancy_r"]
        and metric["profit_factor"] >= gate["minimum_profit_factor"]
        and metric["max_drawdown_r"] <= gate["maximum_drawdown_r"]
        and metric["positive_month_fraction"] >= gate["minimum_positive_month_fraction"]
    )
    if "maximum_symbol_trade_share" in gate:
        ok = ok and metric["max_symbol_trade_share"] <= gate["maximum_symbol_trade_share"]
    if "noise_gene_count" in gate:
        ok = ok and metric["noise_gene_count"] == gate["noise_gene_count"]
    return bool(ok)


PARETO_OBJECTIVES = (
    ("lcb_expectancy_r", 1),
    ("effective_anchor_count", 1),
    ("positive_month_fraction", 1),
    ("max_drawdown_r", -1),
    ("max_symbol_trade_share", -1),
    ("complexity", -1),
)


def pareto_objective_labels() -> list[str]:
    return [f"{field}:{'max' if direction > 0 else 'min'}"
            for field, direction in PARETO_OBJECTIVES]


def sample_constraint(metric: dict, gate: dict) -> tuple[bool, float]:
    """Return sample qualification and normalized distance from qualification.

    These are evidence constraints, not edge gates. Expectancy and PF remain
    out-of-sample Selection checks and cannot compensate for sparse evidence.
    """
    minimum_trades = int(gate["minimum_trades"])
    minimum_anchors = int(gate["minimum_effective_anchors"])
    trade_deficit = max(0, minimum_trades - int(metric["n"])) / minimum_trades
    anchor_deficit = max(0, minimum_anchors - int(metric["effective_anchor_count"])) / minimum_anchors
    violation = trade_deficit + anchor_deficit
    return violation == 0, float(violation)


def metric_snapshot(metric: dict, gate: dict) -> dict:
    result = dict(metric)
    qualified, violation = sample_constraint(metric, gate)
    result["sample_qualified"] = qualified
    result["sample_constraint_violation"] = violation
    result["profit_factor_is_capped"] = bool(float(metric["profit_factor"]) >= 999.0)
    return result


def _dominates(left: dict, right: dict) -> bool:
    better = False
    for field, direction in PARETO_OBJECTIVES:
        a = direction * float(left[field]); b = direction * float(right[field])
        if a < b:
            return False
        better = better or a > b
    return better


def _pareto_front(items: list[tuple[dict, dict]]) -> list[tuple[dict, dict]]:
    """Incrementally construct one non-dominated front deterministically."""
    front = []
    for item in items:
        metric = item[1]
        if any(_dominates(existing[1], metric) for existing in front):
            continue
        front = [existing for existing in front if not _dominates(metric, existing[1])]
        front.append(item)
    return front


def _crowding(front: list[tuple[dict, dict]]) -> dict[str, float]:
    distances = {digest(item[0]["genome"]): 0.0 for item in front}
    if len(front) <= 2:
        return {key: math.inf for key in distances}
    for field, direction in PARETO_OBJECTIVES:
        ordered = sorted(front, key=lambda item: (direction * float(item[1][field]),
                                                   digest(item[0]["genome"])))
        low = direction * float(ordered[0][1][field]); high = direction * float(ordered[-1][1][field])
        distances[digest(ordered[0][0]["genome"])] = math.inf
        distances[digest(ordered[-1][0]["genome"])] = math.inf
        if high == low:
            continue
        for index in range(1, len(ordered) - 1):
            key = digest(ordered[index][0]["genome"])
            if not math.isinf(distances[key]):
                before = direction * float(ordered[index - 1][1][field])
                after = direction * float(ordered[index + 1][1][field])
                distances[key] += (after - before) / (high - low)
    return distances


def constrained_pareto_rank(evaluated: list[tuple[dict, dict]], gate: dict,
                            limit: int | None = None) -> list[tuple[dict, dict]]:
    """Constraint-domination followed by Pareto fronts and crowding distance."""
    qualified, sparse = [], []
    for item in evaluated:
        ok, violation = sample_constraint(item[1], gate)
        (qualified if ok else sparse).append(item if ok else (item, violation))
    remaining = sorted(qualified, key=lambda item: digest(item[0]["genome"]))
    ranked = []
    while remaining and (limit is None or len(ranked) < limit):
        front = _pareto_front(remaining)
        distance = _crowding(front)
        front.sort(key=lambda item: (-distance[digest(item[0]["genome"])],
                                     -float(item[1]["score"]), digest(item[0]["genome"])))
        ranked.extend(front)
        members = {digest(item[0]["genome"]) for item in front}
        remaining = [item for item in remaining if digest(item[0]["genome"]) not in members]
    sparse.sort(key=lambda wrapped: (wrapped[1], -float(wrapped[0][1]["score"]),
                                     digest(wrapped[0][0]["genome"])))
    ranked.extend(item for item, _ in sparse)
    return ranked if limit is None else ranked[:limit]


def phenotype_deduplicate(evaluated: list[tuple[dict, dict]], gate: dict) -> list[tuple[dict, dict]]:
    """Keep one deterministic representative for an identical trade phenotype."""
    representatives = {}
    for item in evaluated:
        organism, metric = item
        key = metric.get("phenotype_hash") or digest(organism["genome"])
        old = representatives.get(key)
        if old is None:
            representatives[key] = item
            continue
        def representative_key(candidate):
            ok, violation = sample_constraint(candidate[1], gate)
            return (not ok, violation, -float(candidate[1]["score"]),
                    digest(candidate[0]["genome"]))
        if representative_key(item) < representative_key(old):
            representatives[key] = item
    return list(representatives.values())


@dataclass(frozen=True)
class WorldRequest:
    world_id: str
    kind: str
    index: int
    search_seed: int
    transform_seed: int | None
    transform: str


def make_world_plan(spec: dict) -> list[WorldRequest]:
    """Expand the preregistered counts without consulting any result."""
    base = int(spec["execution"]["base_seed"])
    definitions = [
        ("real", "real", "identity", 0),
        ("random", "random_baseline", "identity", 10_000),
        ("circular", "null_symbolwise_circular", "symbolwise_circular_outcome_shift", 100_000),
        ("month", "null_within_month", "within_month_outcome_permutation", 200_000),
        ("fake", "no_edge_fake", "partitionwise_independent_outcome_permutation", 300_000),
    ]
    plan = []
    for prefix, key, transform, offset in definitions:
        count = int(spec["worlds"][key]["count"])
        for index in range(count):
            plan.append(WorldRequest(
                f"{prefix}:{index:04d}", prefix, index, base + offset + index,
                None if transform == "identity" else base + 900_000 + offset + index,
                transform,
            ))
    if len({x.world_id for x in plan}) != len(plan):
        raise ValueError("duplicate world id")
    return plan


class JsonlTelemetry:
    """Append-only side channel.  Search never reads it."""
    def __init__(self, path: Path | None):
        self.path = path
        self.sequence = 0
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)

    def __call__(self, event: dict) -> None:
        if self.path is None:
            return
        self.sequence += 1
        detached = dict(event)
        detached["telemetry_sequence"] = self.sequence
        detached["emitted_at_ns"] = time.time_ns()
        payload = canonical(detached)
        with self.path.open("a", encoding="utf-8", buffering=1) as stream:
            stream.write(payload + "\n")


class SearchEngine:
    """Independent v17 evolutionary policy over the locked development Env API."""
    def __init__(self, env, spec: dict, emit: Callable[[dict], None] | None = None):
        self.env = env
        self.spec = spec
        locked_objectives = spec.get("execution", {}).get("pareto_objectives")
        if locked_objectives is not None and locked_objectives != pareto_objective_labels():
            raise ValueError("locked Pareto objectives do not match executable engine")
        self.emit = emit or (lambda event: None)
        self._next_id = 0
        self._world_id = None

    def _organism(self, genome: dict, parents: list[int], operation: str, island: int,
                  generation: int) -> dict:
        self._next_id += 1
        organism = {"id": self._next_id, "genome": copy.deepcopy(genome),
                    "parents": list(parents), "operation": operation}
        common = {"world_id": self._world_id, "organism_id": organism["id"],
                   "island": island, "generation": generation, "parent_ids": parents,
                   "operation": operation, "genome_hash": digest(genome)}
        self.emit({"event": "organism_birth", **common, "genome": genome})
        if operation in ("mutation", "crossover_mutation"):
            if operation == "crossover_mutation": self.emit({"event": "crossover", **common})
            self.emit({"event": "mutation", **common})
        return organism

    def _rank(self, evaluated: list[tuple[dict, dict]]) -> list[tuple[dict, dict]]:
        # Evidence constraints dominate performance. Among sample-qualified
        # organisms, Pareto survival preserves different robust niches; the old
        # scalar score is only a deterministic tie-break inside a front.
        return constrained_pareto_rank(
            evaluated, self.spec["candidate_gates"]["selection"])

    def _finalize(self, hall: dict, request: WorldRequest, mapping, evaluations: int) -> dict:
        cfg = self.spec["execution"]
        gate = self.spec["candidate_gates"]["selection"]
        evaluated = [({"genome": genome}, metric) for genome, metric in hall.values()]
        phenotypes = phenotype_deduplicate(evaluated, gate)
        ranked = constrained_pareto_rank(
            phenotypes, gate, int(cfg["train_hall_of_fame_size"]))
        candidates = [(organism["genome"], metric) for organism, metric in ranked]
        qualified_count = sum(sample_constraint(metric, gate)[0] for _, metric in phenotypes)
        certification_archive_count = sum(sample_constraint(metric, gate)[0]
                                          for _, metric in candidates)
        selection = []
        for genome, train_metric in candidates:
            metric = self.env.portfolio(genome, "selection", mapping)
            if passes_gate(metric, self.spec["candidate_gates"]["selection"]):
                selection.append((genome, train_metric, metric))
        # The candidate is frozen using Selection only. Validation never chooses it.
        selection.sort(key=lambda x: (-x[2]["score"], digest(x[0])))
        chosen = selection[0] if selection else None
        validation = None
        validation_pass = False
        if chosen is not None:
            validation = self.env.portfolio(chosen[0], "validation", mapping)
            validation_pass = passes_gate(validation, self.spec["candidate_gates"]["validation"])
        trade_sample = [] if chosen is None else self._trade_sample(chosen[0], "validation", mapping)
        record = {
            "schema": 1, "world": asdict(request), "status": "COMPLETED",
            "evaluation_budget": int(cfg["evaluations_per_world"]),
            "actual_train_metric_calls": evaluations,
            "unique_train_genomes": len(hall),
            "unique_train_phenotypes": len(phenotypes),
            "train_sample_qualified_count": qualified_count,
            "certification_archive_count": certification_archive_count,
            "diagnostic_archive_count": len(candidates) - certification_archive_count,
            "transform_hash": transform_digest(request, mapping),
            "selection_pass_count": len(selection),
            "selected_genome": None if chosen is None else chosen[0],
            "selected_genome_hash": None if chosen is None else digest(chosen[0]),
            "train": None if chosen is None else chosen[1],
            "selection": None if chosen is None else chosen[2],
            "validation": validation,
            "validation_trade_sample": trade_sample,
            "validation_gate_pass": validation_pass,
            "world_statistic": None if validation is None else validation["score"],
        }
        if chosen is not None:
            self.emit({"event": "candidate_frozen", "world_id": request.world_id,
                       "genome": chosen[0], "genome_hash": digest(chosen[0]),
                       "selection": chosen[2], "validation": validation,
                       "validation_gate_pass": validation_pass,
                       "trade_simulation": trade_sample})
        self.emit({"event": "world_end", "world_id": request.world_id,
                   "status": "COMPLETED", "evaluations": evaluations,
                   "budget": int(cfg["evaluations_per_world"]),
                   "selected_genome_hash": record["selected_genome_hash"],
                   "validation_gate_pass": validation_pass})
        return record

    def _trade_sample(self, genome: dict, part: str, mapping, limit: int = 100) -> list[dict]:
        """Replay the environment's portfolio admission rule for inspectable trades."""
        required = ("gmask", "porder", "part", "outcome", "t", "sym", "symnames", "acode")
        if not all(hasattr(self.env, name) for name in required):
            return []
        mask = self.env.gmask(genome) & self.env.part[part]
        order = self.env.porder[part]
        candidates = order[mask[order]]
        returns, duration = self.env.outcome(genome)
        max_positions = int(self.env.spec["search_execution"]["maximum_concurrent_positions_for_frozen_validation"])
        max_entries = int(self.env.spec["search_execution"]["maximum_new_entries_per_anchor"])
        active, exits, selected = set(), [], []
        i = 0
        while i < len(candidates):
            anchor = int(self.env.t[candidates[i]])
            while exits and exits[0][0] <= anchor:
                _, symbol_code = heapq.heappop(exits); active.discard(symbol_code)
            j = i + 1
            while j < len(candidates) and self.env.t[candidates[j]] == anchor:
                j += 1
            capacity = min(max_entries, max(0, max_positions - len(exits)))
            added = 0
            for row_value in candidates[i:j]:
                if added >= capacity:
                    break
                row = int(row_value); source = row if mapping is None else int(mapping[row])
                symbol_code = int(self.env.sym[row])
                value, bars = float(returns[source]), int(duration[source])
                if symbol_code in active or not math.isfinite(value) or bars <= 0:
                    continue
                exit_ms = anchor + bars * 15 * 60 * 1000
                selected.append({"symbol": self.env.symnames[symbol_code], "side": genome.get("side"),
                                 "anchor_ms": anchor, "exit_ms": exit_ms,
                                 "return_r": value, "duration_bars_15m": bars})
                heapq.heappush(exits, (exit_ms, symbol_code)); active.add(symbol_code); added += 1
            i = j
        return selected[:limit]

    def evolve(self, request: WorldRequest, mapping=None) -> dict:
        cfg = self.spec["execution"]
        islands, pop_size, generations = (int(cfg[x]) for x in
                                          ("islands", "population_per_island", "generations"))
        budget = islands * pop_size * generations
        if budget != int(cfg["evaluations_per_world"]):
            raise ValueError("evaluation budget does not equal islands * population * generations")
        rng = random.Random(request.search_seed)
        self._next_id = 0
        self._world_id = request.world_id
        populations = []
        self.emit({"event": "world_start", "world_id": request.world_id,
                   "world_kind": request.kind, "search_seed": request.search_seed,
                   "transform_hash": transform_digest(request, mapping),
                   "budget": budget})
        for island in range(islands):
            populations.append([self._organism(self.env.random_g(rng), [], "random_birth",
                                                island, 0) for _ in range(pop_size)])
        hall, evaluations = {}, 0
        elite_count = max(2, int(math.ceil(pop_size * float(cfg["elite_fraction"]))))
        for generation in range(generations):
            ranked = []
            for island, population in enumerate(populations):
                evaluated = []
                for organism in population:
                    metric = self.env.fast(organism["genome"], "train", mapping)
                    evaluations += 1
                    key = digest(organism["genome"])
                    old = hall.get(key)
                    if old is None or metric["score"] > old[1]["score"]:
                        hall[key] = (copy.deepcopy(organism["genome"]), dict(metric))
                    evaluated.append((organism, metric))
                ranked.append(self._rank(evaluated))
                champion = ranked[island][0]
                self.emit({"event": "generation_summary", "world_id": request.world_id,
                           "island": island, "generation": generation,
                           "evaluations": evaluations, "budget": budget,
                           "champion_id": champion[0]["id"],
                           "champion_genome_hash": digest(champion[0]["genome"]),
                           "fitness_snapshot": metric_snapshot(
                               champion[1], self.spec["candidate_gates"]["selection"])})
                self.emit({"event": "champion_update", "world_id": request.world_id,
                           "island": island, "generation": generation,
                           "organism_id": champion[0]["id"],
                           "genome_hash": digest(champion[0]["genome"]),
                           "fitness_snapshot": metric_snapshot(
                               champion[1], self.spec["candidate_gates"]["selection"])})
            if generation + 1 == generations:
                break
            next_populations = []
            for island, ordered in enumerate(ranked):
                elites = ordered[:elite_count]
                children = []
                seen = set()
                for organism, _ in elites:
                    clone = self._organism(organism["genome"], [organism["id"]], "elite",
                                           island, generation + 1)
                    children.append(clone); seen.add(digest(clone["genome"]))
                attempts = 0
                while len(children) < pop_size:
                    attempts += 1
                    if attempts > pop_size * 200:
                        genome, parents, operation = self.env.random_g(rng), [], "random_injection"
                    elif rng.random() < float(cfg["crossover_probability"]):
                        a, b = rng.sample(elites, 2)
                        genome = self.env.cross(a[0]["genome"], b[0]["genome"], rng)
                        genome = self.env.mutate(genome, rng)
                        parents, operation = [a[0]["id"], b[0]["id"]], "crossover_mutation"
                    else:
                        parent = rng.choice(elites)[0]
                        genome = self.env.mutate(parent["genome"], rng)
                        parents, operation = [parent["id"]], "mutation"
                    key = digest(genome)
                    if key in seen:
                        continue
                    seen.add(key)
                    children.append(self._organism(genome, parents, operation, island,
                                                   generation + 1))
                survivors = {x[0]["id"] for x in elites}
                for organism, _ in ordered:
                    self.emit({"event": "death", "world_id": request.world_id,
                               "island": island, "generation": generation,
                               "organism_id": organism["id"],
                               "reason": "reproduced" if organism["id"] in survivors else "selection"})
                next_populations.append(children)
            every = int(cfg["migration_every_generations"])
            if (generation + 1) % every == 0 and islands > 1:
                migrants = [copy.deepcopy(ranked[i][0][0]["genome"]) for i in range(islands)]
                for source, genome in enumerate(migrants):
                    target = (source + 1) % islands
                    replaced = next_populations[target][-1]
                    self.emit({"event": "death", "world_id": request.world_id,
                               "island": target, "generation": generation + 1,
                               "organism_id": replaced["id"], "reason": "migration_replacement"})
                    next_populations[target][-1] = self._organism(
                        genome, [ranked[source][0][0]["id"]], "migration", target, generation + 1)
                    self.emit({"event": "migration", "world_id": request.world_id,
                               "generation": generation + 1, "source_island": source,
                               "target_island": target, "replaced_organism_id": replaced["id"],
                               "organism_id": next_populations[target][-1]["id"]})
            populations = next_populations
        if evaluations != budget:
            raise AssertionError(f"charged {evaluations}, expected {budget}")
        return self._finalize(hall, request, mapping, evaluations)

    def random_search(self, request: WorldRequest, mapping=None) -> dict:
        cfg = self.spec["execution"]
        budget = int(cfg["evaluations_per_world"])
        rng = random.Random(request.search_seed)
        hall = {}
        self.emit({"event": "world_start", "world_id": request.world_id,
                   "world_kind": request.kind, "search_seed": request.search_seed,
                   "transform_hash": transform_digest(request, mapping), "budget": budget})
        for index in range(budget):
            genome = self.env.random_g(rng)
            metric = self.env.fast(genome, "train", mapping)
            key = digest(genome)
            old = hall.get(key)
            if old is None or metric["score"] > old[1]["score"]:
                hall[key] = (copy.deepcopy(genome), dict(metric))
            if (index + 1) % int(cfg["population_per_island"]) == 0:
                self.emit({"event": "generation_summary", "world_id": request.world_id,
                           "island": 0, "generation": index // int(cfg["population_per_island"]),
                           "evaluations": index + 1, "budget": budget})
        return self._finalize(hall, request, mapping, budget)


def empirical_p(observed: float | None, nulls: list[float | None]) -> float:
    if observed is None:
        return 1.0
    scores = [-math.inf if x is None else float(x) for x in nulls]
    return (1 + sum(x >= observed for x in scores)) / (1 + len(scores))


def wilson_upper(successes: int, trials: int, z: float = 1.6448536269514722) -> float:
    """One-sided 95% Wilson upper bound for a binomial false-positive rate."""
    if trials <= 0 or successes < 0 or successes > trials:
        raise ValueError("invalid binomial counts")
    rate = successes / trials
    denominator = 1 + z * z / trials
    center = rate + z * z / (2 * trials)
    radius = z * math.sqrt(rate * (1 - rate) / trials + z * z / (4 * trials * trials))
    return (center + radius) / denominator


def aggregate(records: list[dict], spec: dict) -> dict:
    expected = make_world_plan(spec)
    by_id = {x["world"]["world_id"]: x for x in records}
    if set(by_id) != {x.world_id for x in expected} or len(by_id) != len(records):
        raise ValueError("results do not exactly match the locked world plan")
    budget = int(spec["execution"]["evaluations_per_world"])
    for item in records:
        if item["status"] != "COMPLETED" or item["actual_train_metric_calls"] != budget:
            raise ValueError("incomplete world or evaluation budget")
    primary = by_id["real:0000"]
    observed = primary["world_statistic"]
    circular = [by_id[x.world_id]["world_statistic"] for x in expected if x.kind == "circular"]
    month = [by_id[x.world_id]["world_statistic"] for x in expected if x.kind == "month"]
    p_circular, p_month = empirical_p(observed, circular), empirical_p(observed, month)
    fake_kings = []
    for req in (x for x in expected if x.kind == "fake"):
        item = by_id[req.world_id]
        fake_kings.append(bool(item["validation_gate_pass"] and
                               empirical_p(item["world_statistic"], circular) < spec["statistics"]["alpha"] and
                               empirical_p(item["world_statistic"], month) < spec["statistics"]["alpha"]))
    false_king_count = sum(fake_kings)
    false_king_rate = false_king_count / len(fake_kings)
    false_king_rate_upper95 = wilson_upper(false_king_count, len(fake_kings))
    passed = bool(primary["validation_gate_pass"] and
                  max(p_circular, p_month) < spec["statistics"]["alpha"] and
                  false_king_rate_upper95 <= spec["statistics"]["maximum_false_king_rate"])
    return {"status": "PASS" if passed else "FAIL", "certified_edge": passed,
            "primary_real_world": "real:0000", "primary_validation_gate_pass": primary["validation_gate_pass"],
            "p_circular": p_circular, "p_within_month": p_month,
            "binding_p": max(p_circular, p_month),
            "false_king_count": false_king_count,
            "false_king_rate": false_king_rate,
            "false_king_rate_upper95": false_king_rate_upper95,
            "world_count": len(records), "fixed_plan_hash": digest([asdict(x) for x in expected])}
