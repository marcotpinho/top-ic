"""Team ICC optimization and portable full-trajectory output."""

import json
from dataclasses import asdict, replace
from pathlib import Path

from ...entities.problem.Config import Config
from ...entities.problem.Problem import Problem
from ...entities.routing.Solution import Solution
from ...entities.search.Neighborhood import Neighborhood
from ...entities.search.RunResult import RunResult
from ...entities.search.Runner import Runner
from ..problem.environment import problem_to_dict


def run_optimization(problem: Problem, config: Config | None = None):
    """Run only the team ICC search with a bounded waypoint workspace."""
    config = config or Config()
    if config.waypoint_workspace is None:
        points = [
            problem.start,
            problem.end,
            *[task.position for task in problem.tasks],
        ]
        margin = max(config.comm_range, max(config.waypoint_steps))
        config = replace(
            config,
            waypoint_workspace=(
                min(point[0] for point in points) - margin,
                max(point[0] for point in points) + margin,
                min(point[1] for point in points) - margin,
                max(point[1] for point in points) + margin,
            ),
        )
    unknown = set(config.disabled) - set(Neighborhood.ICC)
    if unknown:
        raise ValueError(f"Unknown disabled neighborhoods: {sorted(unknown)}")
    return Runner(problem, config).run()


def solution_to_dict(s: Solution, problem=None, config=None) -> dict:
    from math import hypot
    from ...core.evaluation.rssi import rssi

    lengths = [
        sum(hypot(b.position[0] - a.position[0], b.position[1] - a.position[1]) for a, b in zip(route, route[1:]))
        for route in s.routes
    ]
    min_rssi = None
    if s.evaluation.trajectories:
        records = s.evaluation.communication.contacts if s.evaluation.communication else ()
        distances = []
        for record in records:
            for start, end in record.raw:
                a = s.evaluation.trajectories[record.agents[0]].state(start).position
                b = s.evaluation.trajectories[record.agents[1]].state(start).position
                distances.append(hypot(a[0] - b[0], a[1] - b[1]))
        if distances:
            min_rssi = rssi(max(distances))
    result = {
        "objectives": s.objectives,
        "reward": s.evaluation.reward,
        "feasible": (s.evaluation.valid and s.evaluation.comm_violation <= 1e-13),
        "motion_budget_valid": s.evaluation.motion_budget_valid,
        "validation_status": s.evaluation.validation_status,
        "reason": s.evaluation.reason,
        "peak_staleness": s.evaluation.peak_staleness,
        "comm_violation": s.evaluation.comm_violation,
        "route_lengths": lengths,
        "maximum_route_length": max(lengths, default=0.0),
        "minimum_pair_rssi": min_rssi,
        "completion_times": s.evaluation.completion_times,
        "visit_times": s.evaluation.visit_times,
        "reached_tasks": [sorted(x) for x in s.evaluation.reached_tasks],
        "first_visitors": s.evaluation.first_visitors,
        "routes": [[asdict(v) for v in r] for r in s.routes],
        "trajectories": [asdict(t) for t in s.evaluation.trajectories],
        "communication": asdict(s.evaluation.communication)
        if s.evaluation.communication
        else None,
    }
    if problem is not None and config is not None:
        from ..evaluation.physical_audit import audit

        physical = audit(result, problem_to_dict(problem), config.communication_rssi_threshold, config.recurrence_bound, config.rssi_tx_power, config.rssi_path_loss_exponent, config.rssi_min_distance)
        if config.recurrence_bound == float("inf"):
            physical["recurrence_bound"] = "inf"
        result["physical_metrics"] = physical
        result["minimum_pair_rssi"] = physical["minimum_pair_rssi"]
        result["minimum_network_rssi"] = physical["minimum_network_rssi"]
        result["actual_flown_lengths"] = physical["actual_flown_lengths"]
        result["mean_completion_time"] = sum(result["completion_times"]) / len(result["completion_times"])
        result["maximum_completion_time"] = max(result["completion_times"])
    return result


def _tc_slice(front: list[Solution], tc: float) -> dict:
    eligible = [
        index
        for index, solution in enumerate(front)
        if solution.evaluation.comm_violation <= 1e-13
    ]
    selected = []
    for index in eligible:
        candidate = front[index]
        dominated = any(
            other_index != index
            and all(
                front[other_index].objectives[axis] <= candidate.objectives[axis]
                for axis in (0, 1)
            )
            and (
                front[other_index].objectives[:2] != candidate.objectives[:2]
                or other_index < index
            )
            for other_index in eligible
        )
        if not dominated:
            selected.append(index)
    chosen = max(
        (front[index] for index in selected),
        key=lambda solution: (solution.evaluation.reward, -solution.objectives[1]),
        default=None,
    )
    return {
        "tc": tc,
        "front_indices": selected,
        "front_size": len(selected),
        "best_reward": chosen.evaluation.reward if chosen else None,
        "mean_time_at_best_reward": chosen.objectives[1] if chosen else None,
    }


def result_to_dict(result: RunResult) -> dict:
    from ..motion.trajectory import VERSION

    front = list(result.front)
    # Violation is defined for this run's Tc; other Tc values need independent searches.
    slice_at_tc = _tc_slice(front, result.config.recurrence_bound)
    recurrence_bound = result.config.recurrence_bound
    serialized_bound = "inf" if recurrence_bound == float("inf") else recurrence_bound
    config = asdict(result.config)
    config["recurrence_bound"] = serialized_bound
    return {
        "schema_version": 7,
        "reward_policy": "explicit_task_visits",
        "objective_policy": (
            "reward_only_feasible_archive"
            if result.config.objective_mode == "reward_only"
            else "reward_time_feasible_archive"
        ),
        "model": "box_double_integrator",
        "communication_policy": "topcc_log_distance_rssi_threshold",
        "communication_rssi_threshold": result.config.communication_rssi_threshold,
        "connector_version": VERSION,
        "problem": problem_to_dict(result.problem),
        "config": config,
        "status": result.status,
        "elapsed_seconds": result.elapsed_seconds,
        "statistics": result.statistics,
        "front": [solution_to_dict(s, result.problem, result.config) for s in front],
        "best_feasible_incumbent": (
            solution_to_dict(result.best_feasible, result.problem, result.config)
            if result.best_feasible is not None
            else None
        ),
        "tc_slices": [{**slice_at_tc, "tc": serialized_bound}],
        "feasible_front_indices": slice_at_tc["front_indices"],
        "candidate_bank": [solution_to_dict(s, result.problem, result.config) for s in result.candidate_bank],
        "dominated_archive": [solution_to_dict(s, result.problem, result.config) for s in result.dominated_archive],
    }


def campaign_statistics(statistics: dict) -> dict:
    omitted = {
        "accepted_history", "objective_history", "metrics_history", "selection_history",
        "initialization_history", "budget_repairs", "neighborhood_executions",
        "evaluation_history", "communication_repair_history",
    }
    summary = {key: value for key, value in statistics.items() if key not in omitted}
    summary["metrics_history"] = statistics.get("metrics_history", [])[-1:]
    summary["budget_repair_count"] = len(statistics.get("budget_repairs", []))
    summary["communication_repair_history_count"] = len(statistics.get("communication_repair_history", []))
    events = []
    best = float("-inf")
    last = None
    for row in statistics.get("evaluation_history", []):
        reward = row.get("archive_best_reward")
        if reward is None or not row.get("within_runtime_limit", True):
            continue
        last = row
        if reward > best:
            best = reward
            events.append(row)
    if last is not None and last is not events[-1]:
        events.append(last)
    summary["evaluation_history"] = [
        {key: row[key] for key in ("elapsed_seconds", "exact_evaluations", "archive_best_reward")}
        for row in events
    ]
    return summary


def save_result(result: RunResult, path: str | Path, *, campaign_output: bool = False) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if campaign_output:
        data = result_to_dict(result)
        data["artifact_profile"] = "campaign"
        data["statistics"] = campaign_statistics(result.statistics)
        path.write_text(json.dumps(data, separators=(",", ":"), allow_nan=False) + "\n")
        return
    neighborhood_log = path.with_name(f"{path.stem}_neighborhoods.json")
    executions = result.statistics.get("neighborhood_executions", [])
    neighborhood_log.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "result_file": path.name,
                "execution_count": len(executions),
                "executions": executions,
            },
            indent=2,
            allow_nan=False,
        )
        + "\n"
    )
    data = result_to_dict(result)
    data["neighborhood_log"] = neighborhood_log.name
    path.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n")
