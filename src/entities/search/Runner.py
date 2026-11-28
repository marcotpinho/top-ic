"""TOP-CC-shaped orchestration of the rebuilt seeded MOVNS search."""

from collections import Counter
from random import Random
from statistics import median
from time import perf_counter

from ..problem.Config import Config
from ..problem.Problem import Problem
from ...core.routing.solution import direct_solution
from ...core.search.archive_updates import evaluate_candidate
from ...core.search.hypervolume import hypervolume_2d
from ...core.search.profiling import profiling
from ...core.search.search_loop import run_iterations
from ...core.search.seed_construction import (
    construct_reward_seed,
    cooperative_seeds,
    density_seeds,
    partition_seeds,
)
from ...core.search.statistics import finish
from ..evaluation.BatchEvaluator import BatchEvaluator
from ..evaluation.ParallelEvaluation import ParallelEvaluation
from ..evaluation.Evaluator import Evaluator
from ..routing.Solution import Solution
from .Archive import Archive
from .Neighborhood import Neighborhood
from .RunResult import RunResult
from .SearchProfile import SearchProfile


TIME_CHECKPOINTS = (1, 10, 30, 60, 120, 300, 600, 1800, 3600)


class Runner:
    """Own one RNG and pass it through all stochastic search components."""

    def __init__(self, problem: Problem, config: Config) -> None:
        self.problem = problem
        self.config = config
        self.rng = Random(config.seed)
        self.evaluator = (
            BatchEvaluator(problem, config)
            if config.batch_eval
            else Evaluator(problem, config)
        )
        self.neighborhood = Neighborhood(problem, config, self.rng)
        self.profile = SearchProfile.for_neighborhoods(self.neighborhood.names)
        self.archive = Archive(config, self.rng, self.profile)
        self.counts: Counter[str] = Counter()
        self.by_family: dict[str, Counter[str]] = {}
        self.seen: set[object] = set()
        self.history: list[dict] = []
        self.objective_history: list[dict] = []
        self.budget_repairs: list[dict] = []
        self.active_base: Solution | None = None
        self.active_base_source: str | None = None
        self.repair_history: list[dict] = []
        self.metrics_history: list[dict] = []
        self.initialization_history: list[dict] = []
        self.first_feasible: dict | None = None
        self.best_feasible: Solution | None = None
        self.best_feasible_history: list[dict] = []
        self.time_checkpoints: list[dict] = []
        self.next_time_checkpoint = 0
        self.started = 0.0
        self.iterations = 0
        self.reserved_evaluations = 0
        self.parallel_evaluation = ParallelEvaluation(self)

    def exhausted(self) -> bool:
        """Stop after the evaluation or elapsed-time allowance."""
        return (
            self.counts["exact_evaluations"] + self.reserved_evaluations
            >= self.config.max_evaluations
            or perf_counter() - self.started >= self.config.max_seconds
        )

    def initialization_exhausted(self) -> bool:
        """Reserve most wall time and exact evaluations for repair and VND."""
        fraction = self.config.initialization_budget_fraction
        return self.exhausted() or (
            self.counts["exact_evaluations"] >= self.config.max_evaluations * fraction
            or perf_counter() - self.started >= self.config.max_seconds * fraction
        )

    def evaluate(
        self, solution: Solution, family: str, parent: Solution | None = None
    ) -> Solution | None:
        """Evaluate one complete decision and update archive/pool (eqs. 1–16)."""
        with profiling(self.profile, "evaluation_seconds"):
            scored = evaluate_candidate(self, solution, family, parent)
        self.record_time_checkpoints()
        return scored

    def evaluate_batch(self, candidates, family: str, parent: Solution):
        with profiling(self.profile, "evaluation_seconds"):
            scored = self.parallel_evaluation.evaluate_batch(candidates, family, parent)
        self.record_time_checkpoints()
        return scored

    def observe_solution(self, solution: Solution) -> None:
        evaluation = solution.evaluation
        if (
            evaluation is not None
            and evaluation.valid
            and evaluation.comm_violation <= self.config.numerical_tolerance
        ):
            elapsed = perf_counter() - self.started
            record = {
                "elapsed_seconds": elapsed,
                "exact_evaluations": self.counts["exact_evaluations"],
                "evaluated_candidates": self.counts["evaluated"],
                "reward": evaluation.reward,
                "mean_completion_time": sum(evaluation.completion_times)
                / len(evaluation.completion_times),
            }
            if self.first_feasible is None:
                self.first_feasible = dict(record)
            if (
                self.best_feasible is None
                or evaluation.reward > self.best_feasible.evaluation.reward
            ):
                self.best_feasible = solution
                self.best_feasible_history.append(dict(record))
        self.record_time_checkpoints()

    def record_time_checkpoints(self, final: bool = False) -> None:
        if self.started <= 0:
            return
        elapsed = perf_counter() - self.started
        while self.next_time_checkpoint < len(TIME_CHECKPOINTS):
            target = TIME_CHECKPOINTS[self.next_time_checkpoint]
            if target > self.config.max_seconds or target > elapsed:
                break
            self.time_checkpoints.append(self._time_checkpoint(target, elapsed, "time"))
            self.next_time_checkpoint += 1
        if final:
            self.time_checkpoints.append(self._time_checkpoint(None, elapsed, "final"))

    def _time_checkpoint(self, target: float | None, observed: float, kind: str) -> dict:
        best = self.best_feasible
        return {
            "kind": kind,
            "target_elapsed_seconds": target,
            "observed_elapsed_seconds": observed,
            "exact_evaluations": self.counts["exact_evaluations"],
            "evaluated_candidates": self.counts["evaluated"],
            "best_feasible_reward": (
                best.evaluation.reward if best is not None else None
            ),
            "best_feasible_elapsed_seconds": (
                self.best_feasible_history[-1]["elapsed_seconds"]
                if self.best_feasible_history
                else None
            ),
            "first_feasible_elapsed_seconds": (
                self.first_feasible["elapsed_seconds"]
                if self.first_feasible is not None
                else None
            ),
        }

    def run(self) -> RunResult:
        try:
            status = self._run_search()
        finally:
            self.parallel_evaluation.close()
        return finish(self, status)

    def _run_search(self) -> str:
        """Construct seeds, then run independent sampled family searches."""
        self.started = perf_counter()
        self.time_checkpoints.append(self._time_checkpoint(0.0, 0.0, "initial"))
        direct = self.evaluate(direct_solution(self.problem), "initialization")
        if direct is None:
            return "no_known_feasible_seed"
        for dense in density_seeds(direct, self.problem):
            if self.initialization_exhausted():
                break
            self.evaluate(dense, "density_seed")
        for seed in partition_seeds(direct, self.problem, self.rng):
            if self.initialization_exhausted():
                break
            self.evaluate(seed, "partition_seed")
        for cooperative in cooperative_seeds(direct, self.problem):
            if self.initialization_exhausted():
                break
            self.evaluate(cooperative, "cooperative_seed")
        construct_reward_seed(self, direct)
        self.record_archive_objectives(0)
        self.record_metrics(0)
        run_iterations(self)
        status = "ok" if self.archive.front else "no_physically_feasible_solution"
        return status

    def record_archive_objectives(self, iteration: int) -> None:
        """Save every current archive objective vector at an iteration boundary."""
        with profiling(self.profile, "recording_seconds"):
            scales = self.hypervolume_scales()
            objective_vectors = []
            for solution in self.archive.front:
                objectives = solution.objectives
                if objectives is not None:
                    objective_vectors.append(objectives)
            self.objective_history.append(
                {
                    "iteration": iteration,
                    "elapsed_seconds": perf_counter() - self.started,
                    "exact_evaluations": self.counts["exact_evaluations"],
                    "maximum_reward": max(
                        (
                            solution.evaluation.reward
                            for solution in self.archive.front
                        ),
                        default=0.0,
                    ),
                    "objectives": [
                        list(objectives) for objectives in objective_vectors
                    ],
                    "hypervolume": hypervolume_2d(
                        self._normalize_objectives(objectives, scales)
                        for objectives in objective_vectors
                    ),
                }
            )

    def record_metrics(self, iteration: int) -> None:
        """Record archive health, CV, cache, and quality against exact evaluations."""
        with profiling(self.profile, "recording_seconds"):
            pool_cvs = [item.evaluation.comm_violation for item in self.archive.pool]
            requests = self.counts["cache_hits"] + self.counts["exact_evaluations"]
            selections = self.archive.selection_history
            pool_selections = sum(row["source"] == "pool" for row in selections)
            diagnostics = self.archive.pareto_pool.diagnostics()
            last_selection = selections[-1] if selections else {}
            self.metrics_history.append(
                {
                    "iteration": iteration,
                    "exact_evaluations": self.counts["exact_evaluations"],
                    "front_size": len(self.archive.front),
                    "pool_size": len(self.archive.pool),
                    "pool_min_cv": min(pool_cvs, default=None),
                    "pool_median_cv": median(pool_cvs) if pool_cvs else None,
                    "pool_mean_age": (
                        sum(diagnostics["ages"]) / len(diagnostics["ages"])
                        if diagnostics["ages"]
                        else 0.0
                    ),
                    "pool_age_discards": diagnostics["age_discards"],
                    "pool_capacity_discards": diagnostics["capacity_discards"],
                    "pool_dominance_discards": diagnostics["dominance_discards"],
                    "pool_base_fraction": pool_selections / len(selections)
                    if selections
                    else 0.0,
                    "rho_front": last_selection.get("rho_front"),
                    "rho_pool": last_selection.get("rho_pool"),
                    "nd_front_size": last_selection.get("nd_front_size"),
                    "nd_pool_size": last_selection.get("nd_pool_size"),
                    "cache_hit_rate": self.counts["cache_hits"] / requests
                    if requests
                    else 0.0,
                    "hypervolume": self.archive_hypervolume(),
                    "maximum_reward": max(
                        (item.evaluation.reward for item in self.archive.front),
                        default=0.0,
                    ),
                }
            )

    def archive_hypervolume(self) -> float:
        """Return normalized feasible-front hypervolume against reference (1, 1)."""
        scales = self.hypervolume_scales()
        objective_vectors = []
        for solution in self.archive.front:
            objectives = solution.objectives
            if objectives is not None:
                objective_vectors.append(objectives)
        return hypervolume_2d(
            self._normalize_objectives(objectives, scales)
            for objectives in objective_vectors
        )

    def hypervolume_scales(self) -> tuple[float, float]:
        """Return fixed reward and time scales for normalized hypervolume."""
        reward_scale = sum(task.reward for task in self.problem.tasks) or 1.0
        time_scale = max(self.problem.budget_limits)
        return reward_scale, time_scale

    def _normalize_objectives(
        self,
        objectives: tuple[float, ...],
        scales: tuple[float, float],
    ) -> tuple[float, float]:
        """Scale negative reward and completion time into the unit square."""
        reward_scale, time_scale = scales
        return (
            (objectives[0] + reward_scale) / reward_scale,
            objectives[1] / time_scale,
        )
