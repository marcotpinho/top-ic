"""TOP-CC-shaped orchestration of the rebuilt seeded MOVNS search."""

from collections import Counter
from dataclasses import asdict
from random import Random
from statistics import median
from time import perf_counter

from ..problem.Config import Config
from ..problem.Problem import Problem
from ...core.routing.solution import direct_solution
from ...core.search.archive_updates import evaluate_candidate
from ...core.search.hypervolume import hypervolume_2d, normalize_objective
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
HYPERVOLUME_REFERENCE_SPEED = 3.0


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
        self.incumbent_route_snapshots: list[dict] = []
        self.incumbent_snapshot_ids: dict[object, str] = {}
        self.evaluation_history: list[dict] = []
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

    def observe_solution(self, solution: Solution, elapsed: float) -> None:
        evaluation = solution.evaluation
        if (
            elapsed <= self.config.max_seconds
            and evaluation is not None
            and evaluation.valid
            and evaluation.comm_violation <= self.config.numerical_tolerance
        ):
            record = {
                "elapsed_seconds": elapsed,
                "exact_evaluations": self.counts["exact_evaluations"],
                "evaluated_candidates": self.counts["evaluated"],
                "reward": evaluation.reward,
                "mean_completion_time": sum(evaluation.completion_times)
                / len(evaluation.completion_times),
                "maximum_route_length": max(
                    self.problem.route_lengths(solution.routes), default=0.0
                ),
            }
            if self.first_feasible is None:
                self.first_feasible = dict(record)
            current_quality = (
                -record["reward"],
                record["mean_completion_time"],
                record["maximum_route_length"],
            )
            best_quality = (
                (
                    -self.best_feasible.evaluation.reward,
                    sum(self.best_feasible.evaluation.completion_times)
                    / len(self.best_feasible.evaluation.completion_times),
                    max(
                        self.problem.route_lengths(self.best_feasible.routes),
                        default=0.0,
                    ),
                )
                if self.best_feasible is not None
                else None
            )
            if best_quality is None or current_quality < best_quality:
                self.best_feasible = solution
                snapshot_id = self._snapshot_incumbent(solution, record)
                if (
                    self.first_feasible is not None
                    and self.first_feasible["elapsed_seconds"] == elapsed
                ):
                    self.first_feasible["route_snapshot_id"] = snapshot_id
                self.best_feasible_history.append(
                    {**record, "route_snapshot_id": snapshot_id}
                )

    def _snapshot_incumbent(self, solution: Solution, record: dict) -> str:
        existing = self.incumbent_snapshot_ids.get(solution.key)
        if existing is not None:
            return existing
        snapshot_id = f"incumbent-{len(self.incumbent_route_snapshots) + 1:06d}"
        self.incumbent_snapshot_ids[solution.key] = snapshot_id
        self.incumbent_route_snapshots.append(
            {
                "snapshot_id": snapshot_id,
                "elapsed_seconds": record["elapsed_seconds"],
                "exact_evaluations": record["exact_evaluations"],
                "reward": record["reward"],
                "mean_completion_time": record["mean_completion_time"],
                "maximum_route_length": record["maximum_route_length"],
                "routes": [
                    [asdict(visit) for visit in route] for route in solution.routes
                ],
            }
        )
        return snapshot_id

    def record_evaluation_event(self, solution: Solution, elapsed: float) -> None:
        evaluation = solution.evaluation
        self.evaluation_history.append(
            {
                "elapsed_seconds": elapsed,
                "within_runtime_limit": elapsed <= self.config.max_seconds,
                "exact_evaluations": self.counts["exact_evaluations"],
                "evaluated_candidates": self.counts["evaluated"],
                "candidate_reward": evaluation.reward if evaluation.valid else None,
                "candidate_feasible": bool(
                    evaluation.valid
                    and evaluation.comm_violation <= self.config.numerical_tolerance
                ),
                "archive_front_size": len(self.archive.front),
                "archive_best_reward": max(
                    (item.evaluation.reward for item in self.archive.front),
                    default=None,
                ),
            }
        )
        self.record_time_checkpoints()

    def record_time_checkpoints(self, final: bool = False, status: str = "") -> None:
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
            if elapsed >= self.config.max_seconds:
                kind = "runtime_limit"
                target = self.config.max_seconds
            elif self.counts["exact_evaluations"] >= self.config.max_evaluations:
                kind = "evaluation_limit"
                target = elapsed
            elif self.iterations >= self.config.max_iterations:
                kind = "iteration_limit"
                target = elapsed
            else:
                kind = "natural_completion"
                target = elapsed
            self.time_checkpoints.append(
                self._time_checkpoint(target, elapsed, kind, status)
            )

    def _time_checkpoint(
        self, target: float | None, observed: float, kind: str, status: str = ""
    ) -> dict:
        events = [
            row
            for row in self.evaluation_history
            if target is not None and row["elapsed_seconds"] <= target
        ]
        incumbents = [
            row
            for row in self.best_feasible_history
            if target is not None and row["elapsed_seconds"] <= target
        ]
        first_feasible = (
            self.first_feasible
            if self.first_feasible is not None
            and target is not None
            and self.first_feasible["elapsed_seconds"] <= target
            else None
        )
        last_event = events[-1] if events else None
        best = incumbents[-1] if incumbents else None
        return {
            "kind": kind,
            "status": status or None,
            "target_elapsed_seconds": target,
            "observed_elapsed_seconds": observed,
            "exact_evaluations": last_event["exact_evaluations"] if last_event else 0,
            "evaluated_candidates": last_event["evaluated_candidates"] if last_event else 0,
            "archive_front_size": last_event["archive_front_size"] if last_event else 0,
            "archive_best_reward": last_event["archive_best_reward"] if last_event else None,
            "best_feasible_reward": best["reward"] if best else None,
            "best_feasible_elapsed_seconds": (
                best["elapsed_seconds"] if best else None
            ),
            "best_feasible_route_snapshot_id": (
                best["route_snapshot_id"] if best else None
            ),
            "first_feasible_elapsed_seconds": (
                first_feasible["elapsed_seconds"] if first_feasible else None
            ),
            "first_feasible_route_snapshot_id": (
                first_feasible.get("route_snapshot_id") if first_feasible else None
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
        if not self.config.route_only:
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
                    "hypervolume": self.archive_hypervolume(),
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
                    "elapsed_seconds": perf_counter() - self.started,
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
        if self.config.objective_mode == "reward_only":
            reward_scale = self.hypervolume_scales()[0]
            return max(
                (solution.evaluation.reward / reward_scale for solution in self.archive.front),
                default=0.0,
            )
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
        """Return fixed reward and characteristic time scales for hypervolume."""
        reward_scale = sum(task.reward for task in self.problem.tasks) or 1.0
        mean_budget = sum(self.problem.budget_limits) / len(self.problem.budget_limits)
        if self.config.objective_mode == "reward_length":
            objective_scale = (
                max(self.problem.budget_limits)
                if self.problem.budget_unit == "distance"
                else mean_budget * HYPERVOLUME_REFERENCE_SPEED
            )
        else:
            objective_scale = (
                mean_budget
                if self.problem.budget_unit == "seconds"
                else mean_budget / HYPERVOLUME_REFERENCE_SPEED
            )
        if objective_scale <= 0.0:
            raise ValueError("Hypervolume objective reference must be positive")
        return reward_scale, objective_scale

    def _normalize_objectives(
        self,
        objectives: tuple[float, ...],
        scales: tuple[float, float],
    ) -> tuple[float, float]:
        """Map reward and second objective monotonically below (1, 1)."""
        reward_scale, time_scale = scales
        second_objective = (
            objectives[1] / time_scale
            if self.config.objective_mode == "reward_length"
            and self.problem.budget_unit == "distance"
            else normalize_objective(objectives[1], time_scale)
        )
        return (
            (objectives[0] + reward_scale) / reward_scale,
            second_objective,
        )
