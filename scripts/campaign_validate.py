"""Independent physical validation of registered campaign results."""

import json
import math
import sys
from pathlib import Path

from top_icc.core.application.result_io import read_result, result_path

from campaign_physics import audit

from top_icc.core.routing.headings import _speed_fraction, geometric_velocity
from top_icc.core.search.hypervolume import REFERENCE_SPEED_DISTANCE_PER_SECOND
from top_icc.core.problem.environment import problem_from_dict
from top_icc.entities.routing.Visit import Visit


def native_solution(row, problem):
    points = [task["position"] for task in problem["tasks"]] + [problem["end"], problem["start"]]
    routes, trajectories = [], []
    for agent, path in enumerate(row["paths"]):
        route, pieces, elapsed = [], [], 0.0
        total = row["completion_times"][agent]
        speed = row["path_lengths"][agent] / total if total > 0 else 3
        for index, node in enumerate(path):
            kind = "START" if index == 0 else "END" if index == len(path) - 1 else "TASK"
            route.append({"kind": kind, "task_id": problem["tasks"][node]["id"] if kind == "TASK" else None, "position": points[node]})
        for start, end in zip(route, route[1:]):
            delta = [b - a for a, b in zip(start["position"], end["position"])]
            duration = math.hypot(*delta) / speed
            velocity = [value / duration for value in delta] if duration > 0 else [0, 0]
            pieces.append({"position": start["position"], "velocity": velocity, "acceleration": [0, 0], "duration": duration, "start_time": elapsed})
            elapsed += duration
        trajectories.append({"pieces": pieces, "completion_time": elapsed, "start": {"position": route[0]["position"], "velocity": [0, 0]}, "end": {"position": route[-1]["position"], "velocity": [0, 0]}})
        routes.append(route)
    return {"routes": routes, "trajectories": trajectories}


def _heading_alignment(solutions, problem_data, algorithm, config):
    structural_decoder = bool(config.get("structural_decoder") or config.get("route_only"))
    optimize_velocities = bool(config.get("optimize_velocities", True))
    required = algorithm == "TOP-ICC" and (structural_decoder or optimize_velocities)
    if not required:
        return {"required": False, "valid": True, "checked_visits": 0, "max_error": 0.0, "errors": []}
    problem = problem_from_dict(problem_data)
    errors = []
    checked = 0
    maximum = 0.0
    for solution_index, solution in enumerate(solutions):
        for agent, serialized_route in enumerate(solution.get("routes", [])):
            route = [Visit(**visit) for visit in serialized_route]
            for index in range(1, len(route) - 1):
                checked += 1
                expected = geometric_velocity(
                    route,
                    index,
                    problem.limits[agent],
                    0.5
                    if structural_decoder
                    else _speed_fraction(route[index].velocity, problem.limits[agent]),
                )
                error = max(abs(actual - target) for actual, target in zip(route[index].velocity, expected))
                maximum = max(maximum, error)
                if error > 1e-8:
                    errors.append({"solution": solution_index, "agent": agent, "visit": index, "error": error})
    return {"required": True, "valid": not errors, "checked_visits": checked, "max_error": maximum, "errors": errors}


def _hypervolume_metadata(data, problem_data, algorithm):
    if algorithm != "TOP-ICC":
        return {"required": False, "valid": True}
    config = data.get("config", {})
    statistics = data.get("statistics", {})
    scales = statistics.get("hypervolume_scales", {})
    budget_unit = problem_data.get("budget_unit", "seconds")
    budgets = [
        float(agent.get("distance_budget" if budget_unit == "distance" else "time_budget", 0.0))
        for agent in problem_data.get("agents", [])
    ]
    mode = config.get("objective_mode", "reward_time")
    objective = scales.get("second_objective")
    transform = scales.get("second_objective_normalization")
    ref_point = statistics.get("hypervolume_reference_point")
    if not budgets or any(value <= 0.0 or not math.isfinite(value) for value in budgets):
        return {"required": True, "valid": False, "reason": "missing or invalid resource budgets"}
    mean_budget = sum(budgets) / len(budgets)
    if mode == "reward_length":
        if budget_unit == "distance":
            expected = max(budgets)
            valid = objective == "maximum_route_length" and transform == "linear_ratio"
        else:
            expected = mean_budget * REFERENCE_SPEED_DISTANCE_PER_SECOND
            valid = objective == "maximum_route_length" and transform == "bounded_monotone_v_over_reference_plus_v"
    elif mode == "reward_only":
        expected = None
        valid = ref_point == [1.0]
    else:
        expected = mean_budget if budget_unit == "seconds" else mean_budget / REFERENCE_SPEED_DISTANCE_PER_SECOND
        valid = (
            objective == "mean_completion_time_seconds"
            and transform == "bounded_monotone_v_over_reference_plus_v"
            and ref_point == [1.0, 1.0]
            and scales.get("time_reference_seconds") is not None
            and math.isclose(float(scales["time_reference_seconds"]), expected, rel_tol=1e-12, abs_tol=1e-12)
            and scales.get("reference_speed_distance_per_second") == (
                REFERENCE_SPEED_DISTANCE_PER_SECOND if budget_unit == "distance" else None
            )
        )
    if expected is not None:
        valid = valid and scales.get("second_objective_reference") is not None and math.isclose(
            float(scales["second_objective_reference"]), expected, rel_tol=1e-12, abs_tol=1e-12
        )
    return {"required": True, "valid": bool(valid), "objective_mode": mode, "budget_unit": budget_unit, "reference": expected, "normalization": transform, "reference_point": ref_point}


def validate(path):
    data = read_result(path)
    algorithm = data.get("algorithm", "TOP-ICC")
    matched = algorithm in {"TOPCC-matched", "TOPCC-matched-reward-only"}
    native = algorithm.startswith("TOPCC") and not matched
    problem = json.loads(Path(data["instance"]).read_text()) if "instance" in data else data["problem"]
    solutions = data.get("kinematic_solutions", []) if matched else data.get("solutions", []) if native else data.get("front", [])
    gamma = data.get("communication_rssi_threshold", -30 - 20 * math.log10(data.get("communication_range", 18)))
    tc = data.get("config", {}).get("recurrence_bound", 0)
    if tc in ("inf", "infinity"):
        tc = math.inf
    relay_policy = data.get("config", {}).get("relay_policy", "full")
    heading_alignment = _heading_alignment(solutions, problem, algorithm, data.get("config", {}))
    hypervolume_metadata = _hypervolume_metadata(data, problem, algorithm)
    reports = []
    for index, solution in enumerate(solutions):
        row = audit(native_solution(solution, problem) if native else solution, problem, gamma, tc, allow_velocity_jumps=native, relay_policy=relay_policy)
        if tc == math.inf:
            row["recurrence_bound"] = "inf"
        row.update(index=index, feasible=row["motion_valid"] and row["budget_valid"] and row["cv"] <= 1e-7)
        reports.append(row)
    output = {"algorithm": algorithm, "relay_policy": relay_policy, "reports": reports, "validated_count": len(reports), "feasible_count": sum(row["feasible"] for row in reports), "heading_alignment": heading_alignment, "heading_alignment_valid": heading_alignment["valid"], "hypervolume_metadata": hypervolume_metadata, "hypervolume_metadata_valid": hypervolume_metadata["valid"]}
    (path.parent / "independent-validation.json").write_text(json.dumps(output, indent=2))
    return output


if __name__ == "__main__":
    target = Path(sys.argv[1])
    if target.is_dir():
        output_dirs = {path.parent for name in ("result.json", "result.json.gz") for path in target.rglob(name)}
        targets = [result_path(output / "result.json") for output in sorted(output_dirs)]
    else:
        targets = [target]
    for path in targets:
        report = validate(path)
        print(path, report["validated_count"], report["feasible_count"], flush=True)
