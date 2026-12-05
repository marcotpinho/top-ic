"""Run result and stable search diagnostics."""

from dataclasses import asdict
from time import perf_counter
from typing import TYPE_CHECKING

from ...entities.search.RunResult import RunResult

if TYPE_CHECKING:
    from ...entities.search.Runner import Runner


def _mean_task_jaccard(runner: "Runner") -> float:
    values = []
    for solution in runner.archive.front:
        reached = solution.evaluation.reached_tasks
        pair_values = []
        for first in range(len(reached)):
            for second in range(first + 1, len(reached)):
                union = reached[first] | reached[second]
                pair_values.append(
                    len(reached[first] & reached[second]) / len(union) if union else 0.0
                )
        if pair_values:
            values.append(sum(pair_values) / len(pair_values))
    return sum(values) / len(values) if values else 0.0


def finish(runner: "Runner", status: str) -> RunResult:
    """Package the current archive, pool, and counters for serialization."""
    runner.record_time_checkpoints(final=True, status=status)
    statistics = dict(runner.counts)
    front_entries = sum(
        row.get("accepted_front", 0) for row in runner.by_family.values()
    )
    maximum_reward = max(
        (solution.evaluation.reward for solution in runner.archive.front), default=0.0
    )
    best_reward_times = [
        solution.objectives[1]
        for solution in runner.archive.front
        if solution.evaluation.reward == maximum_reward
    ]
    incremental_metrics = dict(runner.evaluator.incremental_metrics)
    rebuilt = incremental_metrics.get("connectors_rebuilt", 0)
    incremental_metrics["estimated_connector_seconds_saved"] = (
        incremental_metrics.get("connectors_reused", 0)
        * incremental_metrics.get("connector_reconstruction_seconds", 0.0)
        / rebuilt
        if rebuilt
        else 0.0
    )
    statistics.update(
        {
            "iterations": runner.iterations,
            "operator_counts": {
                name: dict(counts) for name, counts in runner.by_family.items()
            },
            "effective_epsilon": runner.archive.epsilon.epsilon,
            "epsilon_coarsenings": runner.archive.epsilon.coarsenings,
            "archive_hypervolume": runner.archive_hypervolume(),
            "hypervolume_reference_point": (
                [1.0]
                if runner.config.objective_mode == "reward_only"
                else [1.0, 1.0]
            ),
            "hypervolume_scales": {
                "total_task_reward": runner.hypervolume_scales()[0],
                "second_objective_reference": runner.hypervolume_scales()[1],
                "second_objective": (
                    "maximum_route_length"
                    if runner.config.objective_mode == "reward_length"
                    else "mean_completion_time_seconds"
                ),
                **(
                    {"time_reference_seconds": runner.hypervolume_scales()[1]}
                    if runner.config.objective_mode != "reward_length"
                    else {}
                ),
            },
            "neighborhood_hv_tau": runner.config.neighborhood_hv_tau,
            "neighborhood_max_passes": runner.config.neighborhood_max_passes,
            "accepted_history": runner.history,
            "objective_history": runner.objective_history,
            "metrics_history": runner.metrics_history,
            "selection_history": runner.archive.selection_history,
            "selection_source_stats": runner.archive.selection_source_stats,
            "communication_repair_history": runner.repair_history,
            "initialization_history": runner.initialization_history,
            "first_feasible": runner.first_feasible,
            "best_feasible_history": runner.best_feasible_history,
            "incumbent_route_snapshots": runner.incumbent_route_snapshots,
            "evaluation_history": runner.evaluation_history,
            "time_checkpoints": runner.time_checkpoints,
            "stopping_limits": {
                "max_seconds": runner.config.max_seconds,
                "max_evaluations": runner.config.max_evaluations,
                "elapsed_seconds": perf_counter() - runner.started,
                "exact_evaluations": runner.counts["exact_evaluations"],
            },
            "neighborhood_execution_count": len(runner.neighborhood.executions),
            "neighborhood_executions": list(runner.neighborhood.executions),
            "budget_repairs": list(runner.budget_repairs),
            "pool_size": len(runner.archive.pool),
            "pool": runner.archive.pareto_pool.diagnostics(),
            "pool_base_fraction": (
                sum(row["source"] == "pool" for row in runner.archive.selection_history)
                / len(runner.archive.selection_history)
                if runner.archive.selection_history
                else 0.0
            ),
            "elite_base_fraction": (
                sum(
                    row["source"] == "elite" for row in runner.archive.selection_history
                )
                / len(runner.archive.selection_history)
                if runner.archive.selection_history
                else 0.0
            ),
            "evaluations_per_new_front_member": (
                runner.counts["exact_evaluations"] / front_entries
                if front_entries
                else None
            ),
            "maximum_reward": maximum_reward,
            "minimum_mean_time_at_maximum_reward": min(best_reward_times, default=None),
            "mean_front_task_jaccard": _mean_task_jaccard(runner),
            "rng_seed": runner.config.seed,
            "profiling": asdict(runner.profile),
            "incremental_evaluation": {
                "oracle_evaluations": 0,
                "oracle_divergences": 0,
                **incremental_metrics,
                "divergences": list(runner.evaluator.incremental_divergences),
            },
            "batch_evaluation": {
                "enabled": runner.config.batch_eval,
                "batch_neighborhoods": runner.config.batch_neighborhoods,
                "verify_all": runner.config.verify_batch_eval,
                "verify_fraction": runner.config.batch_verify_fraction,
                **dict(getattr(runner.evaluator, "batch_metrics", {})),
            },
            "parallel_evaluation": {
                "workers": runner.config.evaluation_workers,
                "effective_workers": (
                    1 if runner.config.batch_eval else runner.config.evaluation_workers
                ),
                "batch_size": runner.config.evaluation_batch_size,
                "submitted": 0,
                "completed": 0,
                "cancelled": 0,
                "discarded": 0,
                "worker_cache_hits": 0,
                "worker_cache_misses": 0,
                "worker_cache_evictions": 0,
                "worker_cache_peak_entries": 0,
                "worker_peak_rss_bytes": None,
                "worker_rss_unavailable": 0,
                "coordinator_cache_entries": len(runner.evaluator.cache),
                "max_pending": 0,
                **dict(runner.parallel_evaluation.metrics),
            },
        }
    )
    if perf_counter() - runner.started >= runner.config.max_seconds:
        statistics["objective_history"] = [
            row
            for row in runner.objective_history
            if row["elapsed_seconds"] <= runner.config.max_seconds
        ]
        statistics["metrics_history"] = [
            row
            for row in runner.metrics_history
            if row["elapsed_seconds"] <= runner.config.max_seconds
        ]
    return RunResult(
        runner.problem,
        runner.config,
        list(runner.archive.front),
        statistics,
        perf_counter() - runner.started,
        status,
        (),
        (),
        runner.best_feasible,
    )
