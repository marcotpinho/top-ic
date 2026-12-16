"""Run the C++ top_cc binary on a TOP-ICC JSON instance and save a comparison bundle."""

from argparse import ArgumentParser
import gzip
import hashlib
import json
import os
from pathlib import Path
import platform
import shlex
import subprocess
import sys
from time import perf_counter

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from script_paths import PROJECT_ROOT, run_readme_template


def _arguments():
    parser = ArgumentParser()
    parser.add_argument("--instance", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--topicc-root", type=Path, help="accepted and ignored (legacy)")
    parser.add_argument("--max-seconds", type=float, default=600.0)
    parser.add_argument("--max-cpu-seconds", type=float)
    parser.add_argument("--max-evaluations", type=int)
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
    parser.add_argument("--compact-artifacts", action="store_true", help="omit README and reproduction script (the result is always gzipped)")
    return parser.parse_args()


def _binary():
    path = Path(os.environ.get("TOP_CC_BIN") or PROJECT_ROOT / "cpp" / "build" / "top_cc")
    if not path.is_file() or not os.access(path, os.X_OK):
        raise SystemExit(f"top_cc binary not found or not executable: {path} (build with `make -C cpp build/top_cc` or set TOP_CC_BIN)")
    return path.resolve()


def _revision(root):
    try:
        return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def _sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _binary_command(arguments, binary, output_dir):
    command = [
        str(binary), "--instance", str(arguments.instance), "--output-dir", str(output_dir),
        "--comm-range", repr(arguments.comm_range), "--speed", repr(arguments.speed),
        "--seed", str(arguments.seed), "--max-seconds", repr(arguments.max_seconds),
        "--archive-size", str(arguments.archive_size), "--algorithm", arguments.algorithm,
        "--deadline-lead", repr(arguments.deadline_lead), "--compact-artifacts",
    ]
    if arguments.max_cpu_seconds is not None:
        command.extend(("--max-cpu-seconds", repr(arguments.max_cpu_seconds)))
    if arguments.max_evaluations is not None:
        command.extend(("--max-evaluations", str(arguments.max_evaluations)))
    for flag, enabled in (
        ("--matched", arguments.matched), ("--reward-only", arguments.reward_only),
        ("--connected-convoy-seed", arguments.connected_convoy_seed),
    ):
        if enabled:
            command.append(flag)
    return command


def _read_result(path):
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8") as stream:
        return json.load(stream)


def _reproduce(arguments, output_dir, binary):
    command = [
        sys.executable, str(Path(__file__).resolve()), "--instance", str(arguments.instance),
        "--output-dir", str(output_dir), "--max-seconds", str(arguments.max_seconds),
        "--seed", str(arguments.seed), "--speed", str(arguments.speed),
        "--comm-range", str(arguments.comm_range), "--algorithm", arguments.algorithm,
        "--archive-size", str(arguments.archive_size),
    ]
    if arguments.deadline_lead:
        command.extend(("--deadline-lead", str(arguments.deadline_lead)))
    if arguments.max_cpu_seconds is not None:
        command.extend(("--max-cpu-seconds", str(arguments.max_cpu_seconds)))
    if arguments.max_evaluations is not None:
        command.extend(("--max-evaluations", str(arguments.max_evaluations)))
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
        f"cd {shlex.quote(str(PROJECT_ROOT))}\n"
        f"TOP_CC_BIN={shlex.quote(str(binary))} {shlex.join(command)}\n"
    )
    path.chmod(0o755)


def _plot_paths(instance, best, destination):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np

    positions = np.asarray([task["position"] for task in instance["tasks"]] + [instance["end"], instance["start"]], dtype=float)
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
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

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


def _readme(arguments, output_dir, topicc_root, instance, result):
    template = run_readme_template(topicc_root).read_text()
    best = result["best_connected"]
    xs = [task["position"][0] for task in instance["tasks"]] + [instance["start"][0], instance["end"][0]]
    ys = [task["position"][1] for task in instance["tasks"]] + [instance["start"][1], instance["end"][1]]
    instance_path = arguments.instance.resolve()
    replacements = {
        "MAP_NAME": instance["name"],
        "RUN_LABEL": "TOP-CC matched reward-only baseline" if arguments.reward_only else "TOP-CC constant-connectivity baseline",
        "INSTANCE_PATH": os.path.relpath(instance_path, topicc_root),
        "INSTANCE_LINK": os.path.relpath(instance_path, output_dir),
        "INSTANCE_SHA256": hashlib.sha256(instance_path.read_bytes()).hexdigest(),
        "UNITS": "meters and seconds",
        "MAP_BOUNDS_OR_SIZE": f"x=[{min(xs):g},{max(xs):g}], y=[{min(ys):g},{max(ys):g}]",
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
        "EVALUATION_CAP": str(arguments.max_evaluations) if arguments.max_evaluations is not None else "none",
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
        "RESULT_JSON": "result.json.gz",
        "RESULT_JSON_LINK": "result.json.gz",
        "BEST_PATH_PLOT": "paths.png",
        "BEST_PATH_LINK": "paths.png",
        "PARETO_PLOT": "archive.png",
        "PARETO_LINK": "archive.png",
        "DELTA_PLOT": "not generated",
        "DELTA_LINK": "not generated",
        "PARETO_EVOLUTION_PLOT": "not generated",
        "PARETO_EVOLUTION_LINK": "not generated",
        "NEIGHBORHOOD_LOG": "result_neighborhoods.json",
        "NEIGHBORHOOD_LOG_LINK": "result_neighborhoods.json",
        "GIT_COMMIT": result["repository_revision"],
        "PATCH_OR_NONE": "C++ top_cc binary driven by run_top_cc.py",
        "PYTHON_VERSION": platform.python_version(),
        "DEPENDENCY_SOURCE_OR_LOCKFILE": "cpp/Makefile (target build/top_cc)",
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
            line = "- **Artifacts:** [result.json.gz](result.json.gz); [run-info.json](run-info.json); [run.log](run.log); [reproduce.sh](reproduce.sh)."
            if not arguments.no_plots:
                line += " Archive: [archive.png](archive.png)."
            if not arguments.no_plots and best is not None:
                line += " Best connected path: [paths.png](paths.png)."
        elif line.startswith("- **Neighborhood execution log:**"):
            line = "- **Neighborhood execution log:** [result_neighborhoods.json](result_neighborhoods.json)."
        lines.append(line)
    template = "\n".join(lines) + "\n"
    (output_dir / "README.md").write_text(template)


def main():
    arguments = _arguments()
    if arguments.reward_only and not arguments.matched:
        raise SystemExit("--reward-only requires --matched")
    if arguments.comm_range <= 0:
        raise SystemExit("Communication range must be positive")
    if arguments.topicc_root is not None:
        print("note: --topicc-root is ignored (top_cc is the C++ binary)", file=sys.stderr)
    arguments.instance = arguments.instance.resolve()
    output_dir = arguments.output_dir.resolve()
    arguments.output_dir = output_dir
    output_dir.mkdir(parents=True, exist_ok=True)
    binary = _binary()
    revision = _revision(PROJECT_ROOT)
    command = _binary_command(arguments, binary, output_dir)
    started = perf_counter()
    completed = subprocess.run(command, env={**os.environ, "TOP_CC_REVISION": revision})
    wall = perf_counter() - started
    result_file = next((output_dir / name for name in ("result.json.gz", "result.json") if (output_dir / name).is_file()), None)
    info = {
        "implementation": "cpp",
        "command": command,
        "wrapper_command": sys.argv,
        "binary": str(binary),
        "binary_sha256": _sha256(binary),
        "repository_revision": revision,
        "no_plots": arguments.no_plots,
        "result_file": result_file.name if result_file else None,
        "instance_sha256": _sha256(arguments.instance),
        "platform": platform.platform(),
        "wall_seconds": wall,
        "exit_status": completed.returncode,
    }
    (output_dir / "run-info.json").write_text(json.dumps(info, indent=2))
    if completed.returncode != 0 or result_file is None:
        raise SystemExit(completed.returncode or 1)
    result = _read_result(result_file)
    instance = json.loads(arguments.instance.read_text())
    if not arguments.no_plots:
        _plot_archive(result["solutions"], output_dir / "archive.png")
        if result["best_connected"]:
            _plot_paths(instance, result["best_connected"], output_dir / "paths.png")
    if not arguments.compact_artifacts:
        _reproduce(arguments, output_dir, binary)
        _readme(arguments, output_dir, PROJECT_ROOT, instance, result)


if __name__ == "__main__":
    main()
