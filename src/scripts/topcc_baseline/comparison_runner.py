"""Run TOP-CC on a TOP-ICC JSON instance and save a comparison bundle."""

from argparse import ArgumentParser
from datetime import datetime, timezone
import gzip
import hashlib
import json
import os
from pathlib import Path
import platform
import signal
import shlex
import subprocess
import sys
from time import perf_counter

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from script_paths import TOPCC_ROOT, run_readme_template

sys.path.insert(0, str(TOPCC_ROOT))

from topcc.archive import Archive
from topcc.config import Config, ProblemContext
from topcc.environment import Map2D
from topcc.evaluator import Evaluator
from topcc.operators import Neighborhood
from topcc.runner import Runner
from topcc.solution import Solution


class SearchDeadline(Exception):
    pass


class CountingEvaluator(Evaluator):
    def __init__(self, environment):
        super().__init__(environment)
        self.evaluations = 0
        self.history = []

    def evaluate(self, solutions):
        self.evaluations += len(solutions) if isinstance(solutions, list) else 1
        result = super().evaluate(solutions)
        items = solutions if isinstance(solutions, list) else [solutions]
        if items:
            self.history.append({"time": perf_counter(), "reward": max(float(s.score[0]) for s in items)})
        return result


class MatchedEvaluator(CountingEvaluator):
    """TOP-CC search scored by reward and geometric max route length."""

    def __init__(self, environment, radius):
        super().__init__(environment)
        self.radius = radius

    def evaluate(self, solutions):
        items = solutions if isinstance(solutions, list) else [solutions]
        super().evaluate(items)
        for solution in items:
            paths = solution.get_solution_paths()
            geometries = [_path_geometry(path, self.env.rpositions, solution.ctx.speeds[index]) for index, path in enumerate(paths)]
            connected = _constant_connectivity(geometries, self.radius)
            reward = float(solution.score[0]) if connected else 0.0
            max_length = max((geometry[2] for geometry in geometries), default=0.0)
            solution.score = (reward, -max_length)


def _arguments():
    parser = ArgumentParser()
    parser.add_argument("--instance", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--topicc-root", required=True, type=Path)
    parser.add_argument("--max-seconds", type=float, default=600.0)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--speed", type=float, default=3.0)
    parser.add_argument("--comm-range", type=float, required=True)
    parser.add_argument("--algorithm", default="unique_vis", choices=("unique_vis", "multi_vis"))
    parser.add_argument("--archive-size", type=int, default=40)
    parser.add_argument("--connected-convoy-seed", action="store_true")
    parser.add_argument("--deadline-lead", type=float, default=0.0)
    parser.add_argument("--matched", action="store_true", help="use reward/max-length objectives with continuous network feasibility")
    parser.add_argument("--reward-only", action="store_true", help="maximize reward as the sole matched search objective")
    parser.add_argument("--no-plots", action="store_true", help="save results without plots")
    parser.add_argument("--compact-artifacts", action="store_true", help="gzip results and omit README and reproduction script")
    return parser.parse_args()


def _problem(instance, speed):
    tasks = instance["tasks"]
    positions = np.asarray(
        [task["position"] for task in tasks] + [instance["end"], instance["start"]],
        dtype=float,
    )
    rewards = np.asarray([task["reward"] for task in tasks] + [0.0, 0.0])
    agents = instance["agents"]
    if instance.get("budget_unit") == "distance":
        budgets = [agent["distance_budget"] for agent in agents]
    else:
        budgets = [agent["time_budget"] * speed for agent in agents]
    speeds = [speed] * len(agents)
    return positions, rewards, budgets, speeds


def _path_geometry(path, positions, speed):
    points = positions[np.asarray(path, dtype=int)]
    lengths = np.linalg.norm(np.diff(points, axis=0), axis=1)
    times = np.concatenate(([0.0], np.cumsum(lengths / speed)))
    return points, times, float(lengths.sum())


def _position(points, times, time):
    if time >= times[-1]:
        return points[-1]
    index = max(0, min(len(times) - 2, int(np.searchsorted(times, time, side="right") - 1)))
    duration = times[index + 1] - times[index]
    if duration <= 1e-15:
        return points[index + 1]
    fraction = (time - times[index]) / duration
    return points[index] + fraction * (points[index + 1] - points[index])


def _connected(positions, radius):
    count = len(positions)
    reached = {0}
    pending = [0]
    while pending:
        source = pending.pop()
        for target in range(count):
            if target in reached:
                continue
            if np.linalg.norm(positions[source] - positions[target]) <= radius + 1e-9:
                reached.add(target)
                pending.append(target)
    return len(reached) == count


def _constant_connectivity(geometries, radius):
    horizon = max(times[-1] for _, times, _ in geometries)
    boundaries = {0.0, horizon}
    for _, times, _ in geometries:
        boundaries.update(float(time) for time in times if time <= horizon)
    base = sorted(boundaries)
    events = set(base)
    for left, right in zip(base, base[1:]):
        duration = right - left
        if duration <= 1e-12:
            continue
        starts = [_position(points, times, left) for points, times, _ in geometries]
        ends = [_position(points, times, right) for points, times, _ in geometries]
        velocities = [(end - start) / duration for start, end in zip(starts, ends)]
        for first in range(len(geometries)):
            for second in range(first + 1, len(geometries)):
                relative = starts[first] - starts[second]
                velocity = velocities[first] - velocities[second]
                coefficients = (
                    float(np.dot(velocity, velocity)),
                    float(2 * np.dot(relative, velocity)),
                    float(np.dot(relative, relative) - radius * radius),
                )
                roots = np.roots(coefficients[:2] if abs(coefficients[0]) < 1e-14 else coefficients)
                for root in roots:
                    if abs(root.imag) <= 1e-9 and 1e-10 < root.real < duration - 1e-10:
                        events.add(left + float(root.real))
    events = sorted(events)
    checks = events + [(left + right) / 2 for left, right in zip(events, events[1:])]
    for time in checks:
        current = [_position(points, times, time) for points, times, _ in geometries]
        if not _connected(current, radius):
            return False
    return True


def _metrics(solution, positions, rewards, speeds, budgets, radius):
    paths = [np.asarray(path, dtype=int) for path in solution.get_solution_paths()]
    geometries = [
        _path_geometry(path, positions, speed) for path, speed in zip(paths, speeds)
    ]
    lengths = [geometry[2] for geometry in geometries]
    completions = [length / speed for length, speed in zip(lengths, speeds)]
    task_count = len(rewards) - 2
    visited = sorted(
        {
            int(index)
            for path in paths
            for index in path
            if 0 <= int(index) < task_count
        }
    )
    return {
        "score": [float(value) for value in solution.score],
        "paths": [[int(index) for index in path] for path in paths],
        "visited_task_indices": visited,
        "reward": float(sum(rewards[index] for index in visited)),
        "path_lengths": lengths,
        "completion_times": completions,
        "mean_completion_time": float(np.mean(completions)),
        "budget_valid": all(length <= budget + 1e-9 for length, budget in zip(lengths, budgets)),
        "constant_connected": _constant_connectivity(geometries, radius),
    }


def _convoy_seed(context, distances, rewards):
    task_count = len(rewards) - 2
    route = []
    route_length = float(distances[context.begin, context.end])
    budget = min(context.budget)
    remaining = set(range(task_count))
    while remaining:
        choices = []
        for task in remaining:
            for index in range(len(route) + 1):
                previous = context.begin if index == 0 else route[index - 1]
                following = context.end if index == len(route) else route[index]
                increase = (
                    distances[previous, task]
                    + distances[task, following]
                    - distances[previous, following]
                )
                if route_length + increase <= budget + 1e-9:
                    choices.append(
                        (
                            rewards[task] / max(increase, 1e-9),
                            rewards[task],
                            -increase,
                            task,
                            index,
                            increase,
                        )
                    )
        if not choices:
            break
        _, _, _, task, index, increase = max(choices)
        route.insert(index, task)
        route_length += increase
        remaining.remove(task)
    paths = np.full((context.num_agents, task_count), -1.0)
    for agent in range(context.num_agents):
        for order, task in enumerate(route, 1):
            paths[agent, task] = float(order)
    return Solution(context, paths=paths)


def _plot_paths(instance, positions, best, destination):
    figure, axis = plt.subplots(figsize=(6.4, 4.4))
    tasks = instance["tasks"]
    visited = set(best["visited_task_indices"])
    for index, task in enumerate(tasks):
        axis.scatter(
            *task["position"],
            marker="D" if index in visited else "o",
            s=35 if index in visited else 13,
            color="#E69F00" if index in visited else "0.75",
            edgecolor="black" if index in visited else "none",
            linewidth=0.4,
            zorder=4 if index in visited else 1,
        )
    colors = ("#0072B2", "#D55E00", "#009E73", "#CC79A7")
    for agent, path in enumerate(best["paths"]):
        points = positions[np.asarray(path, dtype=int)]
        axis.plot(points[:, 0], points[:, 1], color=colors[agent], label=f"Agent {agent + 1}")
    axis.scatter(*instance["start"], marker="s", color="black", s=35, zorder=5)
    axis.scatter(*instance["end"], marker="*", color="black", s=65, zorder=5)
    axis.set(xlabel="x (m)", ylabel="y (m)", title=f"TOP-CC connected solution: reward {best['reward']:g}")
    axis.set_aspect("equal", adjustable="datalim")
    axis.grid(alpha=0.25)
    axis.legend()
    figure.tight_layout()
    figure.savefig(destination, dpi=220)
    plt.close(figure)


def _plot_archive(solutions, destination):
    figure, axis = plt.subplots(figsize=(6.0, 4.2))
    valid = [solution for solution in solutions if solution["budget_valid"]]
    axis.scatter(
        [solution["mean_completion_time"] for solution in valid],
        [solution["reward"] for solution in valid],
        s=18,
        color="0.7",
        label="Budget-valid archive",
    )
    connected = [solution for solution in valid if solution["constant_connected"]]
    if connected:
        axis.scatter(
            [solution["mean_completion_time"] for solution in connected],
            [solution["reward"] for solution in connected],
            s=26,
            color="#009E73",
            label="Continuously connected",
        )
    axis.set(xlabel="Mean completion time (s)", ylabel="Unique team reward", title="TOP-CC saved archive")
    axis.grid(alpha=0.25)
    axis.legend()
    figure.tight_layout()
    figure.savefig(destination, dpi=220)
    plt.close(figure)


def _revision(root):
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()


def _reproduce(arguments, output_dir, topcc_root, topicc_root):
    command = [
        sys.executable, str(Path(__file__).resolve()), "--instance", str(arguments.instance),
        "--output-dir", str(output_dir), "--topicc-root", str(topicc_root),
        "--max-seconds", str(arguments.max_seconds), "--seed", str(arguments.seed),
        "--speed", str(arguments.speed), "--comm-range", str(arguments.comm_range),
        "--algorithm", arguments.algorithm, "--archive-size", str(arguments.archive_size),
    ]
    if arguments.deadline_lead:
        command.extend(("--deadline-lead", str(arguments.deadline_lead)))
    for flag, enabled in (
        ("--no-plots", arguments.no_plots), ("--matched", arguments.matched),
        ("--reward-only", arguments.reward_only),
        ("--connected-convoy-seed", arguments.connected_convoy_seed),
    ):
        if enabled:
            command.append(flag)
    path = output_dir / "reproduce.sh"
    path.write_text(
        "#!/bin/sh\nset -eu\n"
        f"cd {shlex.quote(str(topcc_root))}\n"
        f"TOPCC_RERUN_ROOT={shlex.quote(str(topcc_root))} {shlex.join(command)}\n"
    )
    path.chmod(0o755)


def _readme(arguments, output_dir, topicc_root, instance, result):
    template = run_readme_template(topicc_root).read_text()
    best = result["best_connected"]
    bounds = np.asarray([task["position"] for task in instance["tasks"]] + [instance["start"], instance["end"]])
    instance_path = arguments.instance.resolve()
    replacements = {
        "MAP_NAME": instance["name"],
        "RUN_LABEL": "TOP-CC matched reward-only baseline" if arguments.reward_only else "TOP-CC constant-connectivity baseline",
        "INSTANCE_PATH": os.path.relpath(instance_path, topicc_root),
        "INSTANCE_LINK": os.path.relpath(instance_path, output_dir),
        "INSTANCE_SHA256": hashlib.sha256(instance_path.read_bytes()).hexdigest(),
        "UNITS": "meters and seconds",
        "MAP_BOUNDS_OR_SIZE": f"x=[{bounds[:,0].min():g},{bounds[:,0].max():g}], y=[{bounds[:,1].min():g},{bounds[:,1].max():g}]",
        "AGENT_COUNT": str(len(instance["agents"])),
        "START_POSITIONS": str(instance["start"]),
        "END_POSITIONS": str(instance["end"]),
        "INITIAL_VELOCITIES": "not modeled by TOP-CC",
        "VELOCITY_LIMITS": f"constant scalar speed {arguments.speed:g} m/s",
        "ACCELERATION_LIMITS": "not modeled by TOP-CC",
        "VELOCITY_HEADINGS": "piecewise-linear segment directions",
        "SPEED_FRACTIONS": "not applicable",
        "BUDGETS_SECONDS": str([agent.get("time_budget", agent.get("distance_budget")) for agent in instance["agents"]]),
        "TASK_COUNT": str(len(instance["tasks"])),
        "TOTAL_REWARD": str(sum(task["reward"] for task in instance["tasks"])),
        "REWARD_RULE": "unique visited task indices",
        "COMMUNICATION_RANGE": str(arguments.comm_range),
        "DISTANCE_UNITS": "m",
        "HANDSHAKE_TIME": "0",
        "RECURRENCE_BOUND": "0",
        "COLLISION_RULES": "collisions not modeled",
        "MOTION_RULES": "piecewise-linear constant-speed TOP-CC paths; temporal budgets converted to distance using the stated speed",
        "OTHER_ASSUMPTIONS": "final archive post-filtered by exact continuous graph connectivity and distance budgets; connected convoy seed enabled" if arguments.connected_convoy_seed else "final archive post-filtered by exact continuous graph connectivity and distance budgets",
        "ALGORITHM": f"TOP-CC MOVNS {arguments.algorithm}; maximize reward only" if arguments.reward_only else f"TOP-CC MOVNS {arguments.algorithm}",
        "SEED": str(arguments.seed),
        "TIME_CAP_SECONDS": str(arguments.max_seconds),
        "EVALUATION_CAP": "none",
        "ITERATION_CAP": "1000000000",
        "HV_THRESHOLD": "not applicable",
        "MAX_NEIGHBORHOOD_PASSES": "not applicable",
        "EPSILON_WIDTHS": "not applicable",
        "HV_REFERENCE_POINT": "not applicable",
        "HV_SCALES": "not applicable",
        "FREE_SEGMENT_RADIUS": "not applicable",
        "WAYPOINT_STEPS": "not applicable",
        "VELOCITY_SEGMENT_LENGTHS": "not applicable",
        "MAX_FREE_WAYPOINTS": "not applicable",
        "NEIGHBORHOOD_CANDIDATES": "exhaustive operator neighborhoods",
        "DISABLED_NEIGHBORHOODS": "none",
        "STATUS": result["status"],
        "ELAPSED_SECONDS": f"{result['elapsed_seconds']:.3f}",
        "EVALUATION_COUNT": str(result["statistics"]["evaluations"]),
        "OUTER_ITERATION_COUNT": str(result["statistics"]["iterations"]),
        "NEIGHBORHOOD_PASS_COUNTS": "not exposed by TOP-CC",
        "ARCHIVE_SIZE": str(len(result["solutions"])),
        "TC_FEASIBLE_ARCHIVE_SIZE": str(result["statistics"]["connected_budget_valid"]),
        "BEST_FEASIBLE_REWARD": str(best["reward"] if best else None),
        "BEST_FEASIBLE_MEAN_TIME": str(best["mean_completion_time"] if best else None),
        "BEST_FEASIBLE_DELTA": "0" if best else "not available",
        "FINAL_HYPERVOLUME": "not computed",
        "POOL_BASE_FRACTION": "not applicable",
        "POOL_TO_FRONT": "not applicable",
        "POOL_TO_FRONT_FROM_REPAIR": "not applicable",
        "REPAIR_CALLS": "not applicable",
        "REPAIR_REDUCED": "not applicable",
        "REPAIR_ZEROED": "not applicable",
        "REPAIR_FRONT_ENTRIES": "not applicable",
        "MEAN_TASK_JACCARD": "not computed",
        "CONCISE_EVIDENCE_BASED_OBSERVATIONS": "the table reports the maximum reward among budget-valid, continuously connected saved solutions; reward is the sole search objective" if arguments.reward_only else "the table reports the maximum reward among budget-valid, continuously connected saved solutions",
        "RELEVANT_LIMITATIONS_OR_NONE": "TOP-CC uses linear constant-speed motion; connectivity and budgets are enforced as constraints, while reward alone guides the matched archive" if arguments.reward_only else "TOP-CC uses linear constant-speed motion and RSSI as a search objective; connectivity and budgets are exact post-filters",
        "RESULT_JSON": "result.json",
        "RESULT_JSON_LINK": "result.json",
        "BEST_PATH_PLOT": "paths.png",
        "BEST_PATH_LINK": "paths.png",
        "PARETO_PLOT": "archive.png",
        "PARETO_LINK": "archive.png",
        "DELTA_PLOT": "not generated",
        "DELTA_LINK": "not generated",
        "PARETO_EVOLUTION_PLOT": "not generated",
        "PARETO_EVOLUTION_LINK": "not generated",
        "NEIGHBORHOOD_LOG": "not exposed by TOP-CC",
        "NEIGHBORHOOD_LOG_LINK": "not available",
        "GIT_COMMIT": result["repository_revision"],
        "PATCH_OR_NONE": "comparison_runner.py added in the isolated clone",
        "PYTHON_VERSION": platform.python_version(),
        "DEPENDENCY_SOURCE_OR_LOCKFILE": "TOP-CC pyproject.toml dependencies installed with uv",
        "OPERATING_SYSTEM": platform.platform(),
        "REPRODUCE_SCRIPT": "reproduce.sh",
        "REPRODUCE_SCRIPT_LINK": "reproduce.sh",
        "REPRODUCE_COMMAND": "./reproduce.sh",
        "PLOT_COMMAND": "# Plot generation disabled." if arguments.no_plots else "./reproduce.sh",
        "VALIDATION_COMMAND_AND_OUTCOME_OR_NOT_RUN": "continuous connectivity and distance-budget post-filters completed; unit tests not run",
        "DETERMINISM_AND_RUNTIME_VARIABILITY_NOTE": "seeded search; wall-clock stopping and machine load can change the final archive",
    }
    for key, value in replacements.items():
        template = template.replace("{" + key + "}", value)
    lines = []
    for line in template.splitlines():
        if line.startswith("- **Best Tc-feasible solution:**") and best is None:
            line = "- **Best Tc-feasible solution:** none of the saved budget-valid solutions remained continuously connected."
        elif line.startswith("- **Artifacts:**"):
            line = "- **Artifacts:** [result.json](result.json); [run-info.json](run-info.json); [run.log](run.log); [reproduce.sh](reproduce.sh)."
            if not arguments.no_plots:
                line += " Archive: [archive.png](archive.png)."
            if not arguments.no_plots and best is not None:
                line += " Best connected path: [paths.png](paths.png)."
        elif line.startswith("- **Neighborhood execution log:**"):
            line = "- **Neighborhood execution log:** not exposed by TOP-CC."
        lines.append(line)
    template = "\n".join(lines) + "\n"
    (output_dir / "README.md").write_text(template)


def main():
    arguments = _arguments()
    if arguments.reward_only and not arguments.matched:
        raise ValueError("--reward-only requires --matched")
    import random

    np.random.seed(arguments.seed)
    random.seed(arguments.seed)
    arguments.instance = arguments.instance.resolve()
    arguments.output_dir = arguments.output_dir.resolve()
    arguments.topicc_root = arguments.topicc_root.resolve()
    output_dir = arguments.output_dir
    output_dir.mkdir(parents=True, exist_ok=True)
    instance = json.loads(arguments.instance.read_text())
    if arguments.comm_range <= 0:
        raise ValueError("Communication range must be positive")
    positions, rewards, budgets, speeds = _problem(instance, arguments.speed)
    environment = Map2D(positions, rewards)
    config = Config(
        max_iterations=1_000_000_000,
        max_time=arguments.max_seconds,
        seed=arguments.seed,
        archive_size=arguments.archive_size,
        algorithm=arguments.algorithm,
    )
    context = ProblemContext(-1, -2, len(instance["agents"]), budgets, speeds)
    if arguments.matched:
        from matched_adapter import MatchedArchive

        archive = MatchedArchive(config)
        archive.reward_only = arguments.reward_only
    else:
        archive = Archive(config)
    archive_history = []
    original_update = archive.update_archive
    last_snapshot = [0.0]

    def record_archive(neighbors):
        original_update(neighbors)
        now = perf_counter()
        if now - last_snapshot[0] >= 0.5:
            eligible = []
            for solution in archive.front:
                if arguments.matched:
                    feasible = getattr(solution, "constraint_violation", float("inf")) <= 1e-13
                else:
                    metric = _metrics(solution, positions, rewards, speeds, budgets, arguments.comm_range)
                    feasible = metric["budget_valid"] and metric["constant_connected"]
                if feasible:
                    eligible.append(solution)
            archive_history.append({"time": now, "objectives": [list(solution.score) for solution in eligible], "reward": max((float(solution.score[0]) for solution in eligible), default=None)})
            last_snapshot[0] = now

    archive.update_archive = record_archive
    if arguments.matched:
        from matched_adapter import KinematicEvaluator, constraint_dominates

        Solution.dominates = constraint_dominates
        evaluator = KinematicEvaluator(arguments.topicc_root, instance, arguments.comm_range, arguments.reward_only)
    else:
        evaluator = CountingEvaluator(environment)
    runner = Runner(
        config.max_time,
        config.max_iterations,
        archive,
        Neighborhood(config.algorithm),
        environment,
        evaluator,
        context,
    )
    if arguments.connected_convoy_seed:
        seed_solution = _convoy_seed(context, environment.distmx, rewards)
        evaluator.evaluate(seed_solution)
        archive.update_archive([seed_solution])
    started = perf_counter()
    status = "ok"
    iterations = 0
    deadline_reached = False

    def deadline(_signum, _frame):
        nonlocal deadline_reached
        deadline_reached = True
        raise SearchDeadline()

    previous = signal.signal(signal.SIGALRM, deadline)
    signal.setitimer(
        signal.ITIMER_REAL, max(0.001, arguments.max_seconds - arguments.deadline_lead)
    )
    try:
        if arguments.matched:
            direct_seed = Solution(context, paths=np.full((context.num_agents, len(rewards) - 2), -1.0))
            evaluator.evaluate(direct_seed)
            if direct_seed.constraint_violation != 0.0:
                raise ValueError("Common direct seed must satisfy matched communication and resource constraints")
            archive.update_archive([direct_seed])
        log, _ = runner.run()
        iterations = len(log)
    except SearchDeadline:
        status = "time_limit"
        iterations = len(runner.log)
    except SystemError:
        if not deadline_reached:
            raise
        status = "time_limit"
        iterations = len(runner.log)
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)
    elapsed = perf_counter() - started
    saved = archive.front + archive.dominated
    evaluator.evaluate(saved)
    solutions = [
        _metrics(solution, positions, rewards, speeds, budgets, arguments.comm_range)
        for solution in saved
    ]
    if arguments.matched:
        for source, row in zip(saved, solutions):
            physical = evaluator.saved.get(repr(source.get_solution_paths()))
            physical = evaluator.serialize(physical) if physical is not None else None
            row["constant_connected"] = bool(physical and physical["feasible"])
            if physical:
                row["completion_times"] = physical["completion_times"]
                row["mean_completion_time"] = float(np.mean(physical["completion_times"]))
                row["kinematic_solution"] = physical
    eligible = [
        solution
        for solution in solutions
        if solution["budget_valid"] and solution["constant_connected"]
    ]
    best = min(eligible, key=lambda item: (-item["reward"], 0.0 if arguments.reward_only else item["mean_completion_time"]), default=None)
    result = {
        "kinematic_solutions": [row["kinematic_solution"] for row in solutions if "kinematic_solution" in row] if arguments.matched else [],
        "anytime_history": [{**row, "elapsed_seconds": max(0.0, row["time"] - started)} for row in evaluator.history],
        "archive_history": [{**row, "elapsed_seconds": max(0.0, row["time"] - started)} for row in archive_history],
        "schema_version": 1,
        "algorithm": "TOPCC-matched-reward-only" if arguments.reward_only else ("TOPCC-matched" if arguments.matched else "TOPCC-native"),
        "objective_mode": "reward_only" if arguments.reward_only else ("reward_max_length" if arguments.matched else "reward_rssi_length"),
        "matched_protocol": {"revision": 2, "feasibility_tolerance": 1e-13, "deduplicate_physical_routes": True, "common_direct_seed": True, "objective_mode": "reward_only" if arguments.reward_only else "reward_max_length"} if arguments.matched else None,
        "repository_revision": _revision(TOPCC_ROOT),
        "instance": str(arguments.instance),
        "status": status,
        "started_at": datetime.now(timezone.utc).isoformat(),
        "elapsed_seconds": elapsed,
        "seed": arguments.seed,
        "max_seconds": arguments.max_seconds,
        "speed": arguments.speed,
        "distance_budgets": budgets,
        "communication_range": arguments.comm_range,
        "connected_convoy_seed": arguments.connected_convoy_seed,
        "deadline_lead": arguments.deadline_lead,
        "statistics": {
            "evaluations": evaluator.evaluations,
            "iterations": iterations,
            "complete_search_cycles": runner.iterations_completed,
            "archive_updates_logged": len(runner.log),
            "duplicate_routes_removed": getattr(archive, "duplicates_removed", 0),
            "archive_size": len(solutions),
            "budget_valid": sum(solution["budget_valid"] for solution in solutions),
            "connected_budget_valid": len(eligible),
        },
        "best_connected": best,
        "solutions": solutions,
    }
    result_path = output_dir / "result.json"
    if arguments.compact_artifacts:
        result_path = result_path.with_suffix(".json.gz")
        temporary = result_path.with_suffix(".tmp")
        with gzip.open(temporary, "wt", encoding="utf-8", compresslevel=6) as stream:
            json.dump(result, stream, indent=2)
        temporary.replace(result_path)
    else:
        result_path.write_text(json.dumps(result, indent=2))
    (output_dir / "result_neighborhoods.json").write_text(json.dumps(runner.neighborhood_log, indent=2))
    (output_dir / "run-info.json").write_text(
        json.dumps(
            {
                "command": sys.argv,
                "topcc_revision": result["repository_revision"],
                "no_plots": arguments.no_plots,
                "result_file": result_path.name,
                "instance_sha256": hashlib.sha256(arguments.instance.read_bytes()).hexdigest(),
                "python": sys.version,
                "platform": platform.platform(),
            },
            indent=2,
        )
    )
    if not arguments.no_plots:
        _plot_archive(solutions, output_dir / "archive.png")
        if best:
            _plot_paths(instance, positions, best, output_dir / "paths.png")
    if not arguments.compact_artifacts:
        _reproduce(arguments, output_dir, TOPCC_ROOT, arguments.topicc_root)
        _readme(arguments, output_dir, arguments.topicc_root, instance, result)
    print(json.dumps({"status": status, "elapsed_seconds": elapsed, "best_connected": best, "statistics": result["statistics"]}, indent=2))


if __name__ == "__main__":
    main()
