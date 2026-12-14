"""Run one TOP-ICC experiment with the C++ solver and save its record (minimal) or full bundle."""

import argparse
import hashlib
import json
import math
import os
import platform
import shlex
import subprocess
import sys
from contextlib import contextmanager
from datetime import UTC, datetime
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from threading import Event, Thread
from time import perf_counter

from topcc.core.application.result_io import compress_result, read_result

from script_paths import TOPICC_ROOT as ROOT, SCRIPT_DIR, run_readme_template


@contextmanager
def _search_progress(max_seconds: float):
    """Display the search's elapsed-time budget until its process finishes."""
    stopped = Event()
    started = perf_counter()
    interactive = sys.stderr.isatty()

    def render(finished: bool = False, status: str = "") -> None:
        elapsed = perf_counter() - started
        fraction = min(elapsed / max_seconds, 0.99) if max_seconds > 0 else 0.0
        if finished:
            fraction = 1.0
        width = 24
        filled = int(width * fraction)
        bar = "#" * filled + "-" * (width - filled)
        line = (
            f"[{bar}] {fraction:6.1%} | TOP-ICC search "
            f"| {elapsed:.1f}/{max_seconds:g}s (time budget) {status}"
        )
        print(
            f"\r{line}\033[K" if interactive else line,
            end="" if interactive else "\n",
            file=sys.stderr,
            flush=True,
        )

    def refresh() -> None:
        while not stopped.wait(0.2 if interactive else 5.0):
            render()

    render()
    worker = Thread(target=refresh, daemon=True)
    worker.start()
    succeeded = False
    try:
        yield
        succeeded = True
    finally:
        stopped.set()
        worker.join()
        render(succeeded, "done" if succeeded else "failed")
        if interactive:
            print(file=sys.stderr, flush=True)


def _parse_arguments() -> tuple[argparse.Namespace, list[str]]:
    """Parse the launcher options and preserve remaining arguments for topcc."""
    parser = argparse.ArgumentParser(
        description=(
            "Run one TOP-ICC search with the C++ solver and save its record under results/. "
            "Pass topcc options after --."
        )
    )
    parser.add_argument(
        "--output-dir", required=True, help="destination under results/"
    )
    parser.add_argument(
        "--record-mode",
        choices=("minimal", "full"),
        default="minimal",
        help="minimal: only <output-dir>/record.json.gz (default); full: result JSON, plots, README and run info",
    )
    parser.add_argument(
        "--meta",
        help="JSON object (or @path to a JSON file) merged into the record identification (minimal mode)",
    )
    parser.add_argument("--no-plots", action="store_true", help="full mode: save results without plots or animation")
    parser.add_argument("--compact-artifacts", action="store_true", help="full mode: gzip results and omit README and reproduction script")
    arguments, topcc_arguments = parser.parse_known_args()
    if topcc_arguments and topcc_arguments[0] == "--":
        topcc_arguments = topcc_arguments[1:]
    return arguments, topcc_arguments


def _relative_to_root(path: Path) -> str:
    """Return a repository relative path for generated commands and metadata."""
    return path.resolve().relative_to(ROOT).as_posix()


def _reproduction_script(output_dir: Path, arguments: list[str], *, no_plots: bool = False) -> str:
    """Build a shell script that repeats this run with the same arguments."""
    root_relative = os.path.relpath(ROOT, output_dir)
    command = [
        ".venv/bin/python",
        str(SCRIPT_DIR / "run_experiment.py"),
        "--output-dir",
        _relative_to_root(output_dir),
        "--record-mode",
        "full",
        *(["--no-plots"] if no_plots else []),
        "--",
        *arguments,
    ]
    return (
        "#!/bin/sh\nset -eu\n"
        f'cd "$(dirname "$0")/{root_relative}"\n' + 'TOPICC_CHECKOUT="$PWD" ' + shlex.join(command) + "\n"
    )


def _git_revision() -> str | None:
    """Return the current Git revision when this checkout has Git metadata."""
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True, stderr=subprocess.DEVNULL
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def _instance_hash(arguments: list[str]) -> dict[str, str] | None:
    """Hash the selected instance file when the CLI arguments name one."""
    try:
        index = arguments.index("--instance")
        instance_path = Path(arguments[index + 1])
    except (ValueError, IndexError):
        return None
    if not instance_path.is_absolute():
        instance_path = ROOT / instance_path
    digest = hashlib.sha256(instance_path.read_bytes()).hexdigest()
    return {"path": os.path.relpath(instance_path, ROOT), "sha256": digest}


def _generate_plots(
    result_path: Path, output_dir: Path, elapsed_seconds: float
) -> list[str]:
    """Generate plots, the path animation, and the best saved Tc-feasible path."""
    from topcc.core.visualization.viz import draw_solution_paths, plot_execution_time, plot_result

    data = read_result(result_path)
    plot_execution_time(data, output_dir, elapsed_seconds)
    plot_result(data, output_dir)
    serialized_bound = data["config"]["recurrence_bound"]
    recurrence_bound = math.inf if serialized_bound == "inf" else serialized_bound
    slice_row = next(
        (row for row in data.get("tc_slices", []) if row["tc"] == serialized_bound),
        None,
    )
    if slice_row is not None and slice_row["front_indices"]:
        best = max(
            (data["front"][index] for index in slice_row["front_indices"]),
            key=lambda solution: (
                solution["reward"],
                -solution["objectives"][1],
            ),
        )
        path = output_dir / "best-path-under-Tc.png"
        draw_solution_paths(
            data["problem"],
            best,
            f"Best archive path satisfying Tc={recurrence_bound:g} s",
            path,
            communication_rssi_threshold=data.get("communication_rssi_threshold"),
        )
    return sorted(
        path.name
        for path in output_dir.iterdir()
        if path.suffix.lower() in {".png", ".svg", ".pdf", ".gif"}
    )


def _format(value: object) -> str:
    """Render JSON values compactly for the result README."""
    return json.dumps(value, ensure_ascii=False, separators=(",", ": "))


def _dependency_versions() -> str:
    """Describe the installed numerical and plotting dependencies."""
    packages = []
    for package in ("numpy", "scipy", "matplotlib"):
        try:
            packages.append(f"{package} {version(package)}")
        except PackageNotFoundError:
            packages.append(f"{package} unavailable")
    return ", ".join(packages)


def _instance_replacements(
    problem: dict, run_info: dict, output_dir: Path
) -> dict[str, str]:
    """Describe the instance name, frame, and checksum for the README."""
    positions = [problem["start"], problem["end"]]
    positions.extend(task["position"] for task in problem["tasks"])
    bounds = [
        [
            min(point[axis] for point in positions),
            max(point[axis] for point in positions),
        ]
        for axis in range(2)
    ]
    instance = run_info.get("instance")
    path = instance["path"] if instance else "built-in smoke instance"
    link = os.path.relpath(ROOT / path, output_dir) if instance else "../../README.md"
    return {
        "{MAP_NAME}": str(problem["name"]),
        "{INSTANCE_PATH}": path,
        "{INSTANCE_LINK}": link,
        "{INSTANCE_SHA256}": instance["sha256"] if instance else "built-in",
        "{UNITS}": "meters and seconds",
        "{MAP_BOUNDS_OR_SIZE}": _format({"x": bounds[0], "y": bounds[1]}),
    }


def _problem_replacements(problem: dict) -> dict[str, str]:
    """Describe agents, tasks, motion limits, and model constraints."""
    agents = problem["agents"]
    return {
        "{AGENT_COUNT}": str(len(agents)),
        "{START_POSITIONS}": _format(problem["start"]),
        "{END_POSITIONS}": _format(problem["end"]),
        "{INITIAL_VELOCITIES}": _format(
            [agent["initial_velocity"] for agent in agents]
        ),
        "{VELOCITY_LIMITS}": _format(
            [agent["velocity_axis_limit"] for agent in agents]
        ),
        "{ACCELERATION_LIMITS}": _format(
            [agent["acceleration_axis_limit"] for agent in agents]
        ),
        "{BUDGETS_SECONDS}": _format([
            agent.get("time_budget", agent.get("distance_budget")) for agent in agents
        ]),
        "{TASK_COUNT}": str(len(problem["tasks"])),
        "{TOTAL_REWARD}": _format(sum(task["reward"] for task in problem["tasks"])),
        "{REWARD_RULE}": "rewards are collected by explicit TASK visits",
        "{COLLISION_RULES}": "collisions are ignored",
        "{MOTION_RULES}": "visits have coincident arrival and departure; no pauses before final arrival",
        "{OTHER_ASSUMPTIONS}": "continuous box double-integrator motion; nonzero visit velocities; intermediate connector velocities may pass through zero; stationary terminal presence only after completion",
    }


def _search_replacements(config: dict, stats: dict) -> dict[str, str]:
    """Describe the ICC constraints and limits used by this run."""
    passes = {
        name: row["calls"] for name, row in stats["profiling"]["neighborhoods"].items()
    }
    return {
        "{ALGORITHM}": "team_kop_icc movns",
        "{SEED}": str(config["seed"]),
        "{TIME_CAP_SECONDS}": _format(config["max_seconds"]),
        "{EVALUATION_CAP}": str(config["max_evaluations"]),
        "{ITERATION_CAP}": str(config["max_iterations"]),
        "{COMMUNICATION_RANGE}": _format(config["comm_range"]),
        "{DISTANCE_UNITS}": "m",
        "{RECURRENCE_BOUND}": _format(config["recurrence_bound"]),
        "{HV_THRESHOLD}": _format(config["neighborhood_hv_tau"]),
        "{MAX_NEIGHBORHOOD_PASSES}": str(config["neighborhood_max_passes"]),
        "{EPSILON_WIDTHS}": _format(
            {
                "reward": config["eps_reward"],
                "time": config["eps_time"],
            }
        ),
        "{HV_REFERENCE_POINT}": _format(stats["hypervolume_reference_point"]),
        "{HV_SCALES}": _format(stats["hypervolume_scales"]),
        "{WAYPOINT_STEPS}": _format(config["waypoint_steps"]),
        "{VELOCITY_HEADINGS}": str(config["headings"]),
        "{SPEED_FRACTIONS}": _format(config["speed_fractions"]),
        "{VELOCITY_SEGMENT_LENGTHS}": _format(config["velocity_segment_lengths"]),
        "{MAX_FREE_WAYPOINTS}": "unlimited",
        "{NEIGHBORHOOD_CANDIDATES}": str(config["neighborhood_candidates"]),
        "{DISABLED_NEIGHBORHOODS}": _format(config["disabled"]),
        "{FREE_SEGMENT_RADIUS}": _format(
            config["free_segment_radius"] or config["comm_range"]
        ),
        "{NEIGHBORHOOD_PASS_COUNTS}": _format(passes),
    }


def _outcome_replacements(data: dict) -> dict[str, str]:
    """Summarize the final archive and the best configured-Tc solution."""
    stats = data["statistics"]
    feasible = [
        data["front"][index] for index in data.get("feasible_front_indices", [])
    ]
    best = max(
        feasible,
        key=lambda solution: (solution["reward"], -solution["objectives"][1]),
        default=None,
    )
    metrics_history = stats.get("metrics_history", [])
    final_metrics = metrics_history[-1] if metrics_history else {}
    repair_calls = stats.get("communication_repair_calls", 0)
    repair_reduced = stats.get("communication_repair_reduced", 0)
    repair_zeroed = stats.get("communication_repair_zeroed", 0)
    repair_front_entries = (
        stats.get("operator_counts", {})
        .get("communication_repair", {})
        .get("accepted_front", 0)
    )
    return {
        "{STATUS}": data["status"],
        "{ELAPSED_SECONDS}": f"{data['elapsed_seconds']:.3f}",
        "{EVALUATION_COUNT}": str(stats.get("exact_evaluations", 0)),
        "{OUTER_ITERATION_COUNT}": str(stats.get("iterations", 0)),
        "{ARCHIVE_SIZE}": str(len(data["front"])),
        "{TC_FEASIBLE_ARCHIVE_SIZE}": str(len(feasible)),
        "{BEST_FEASIBLE_REWARD}": _format(best["reward"] if best else None),
        "{BEST_FEASIBLE_MEAN_TIME}": _format(best["objectives"][1] if best else None),
        "{BEST_FEASIBLE_DELTA}": _format(best["peak_staleness"] if best else None),
        "{FINAL_HYPERVOLUME}": _format(stats["archive_hypervolume"]),
        "{POOL_BASE_FRACTION}": _format(stats.get("pool_base_fraction", 0.0)),
        "{POOL_TO_FRONT}": str(stats.get("pool_to_front", 0)),
        "{POOL_TO_FRONT_FROM_REPAIR}": str(stats.get("pool_to_front_from_repair", 0)),
        "{REPAIR_CALLS}": str(repair_calls),
        "{REPAIR_REDUCED}": str(repair_reduced),
        "{REPAIR_ZEROED}": str(repair_zeroed),
        "{REPAIR_FRONT_ENTRIES}": str(repair_front_entries),
        "{MEAN_TASK_JACCARD}": _format(stats.get("mean_front_task_jaccard", 0.0)),
        "{CONCISE_EVIDENCE_BASED_OBSERVATIONS}": (
            f"F contains {len(data['front'])} feasible points and reaches reward "
            f"{stats.get('maximum_reward', 0)}. P supplied "
            f"{stats.get('pool_base_fraction', 0):.1%} of bases; repair reduced "
            f"CV in {repair_reduced}/{repair_calls} calls and reached CV=0 in "
            f"{repair_zeroed}. The final cache-hit rate was "
            f"{final_metrics.get('cache_hit_rate', 0):.1%}, and mean task-set "
            f"Jaccard in F was {stats.get('mean_front_task_jaccard', 0):.3f}"
        ),
        "{RELEVANT_LIMITATIONS_OR_NONE}": (
            "wall-clock stopping can change the final candidate count under different CPU load"
        ),
    }


def _artifact_replacements() -> dict[str, str]:
    """Link standard artifacts and neighborhood execution history."""
    files = {
        "{RESULT_JSON}": "result.json",
        "{RESULT_JSON_LINK}": "result.json",
        "{BEST_PATH_PLOT}": "best-path-under-Tc.png",
        "{BEST_PATH_LINK}": "best-path-under-Tc.png",
        "{PARETO_PLOT}": "pareto-frontier.png",
        "{PARETO_LINK}": "pareto-frontier.png",
        "{DELTA_PLOT}": "delta-tradeoff.png",
        "{DELTA_LINK}": "delta-tradeoff.png",
        "{PARETO_EVOLUTION_PLOT}": "pareto-evolution.png",
        "{PARETO_EVOLUTION_LINK}": "pareto-evolution.png",
        "{NEIGHBORHOOD_LOG}": "result_neighborhoods.json",
        "{NEIGHBORHOOD_LOG_LINK}": "result_neighborhoods.json",
    }
    return files


def _write_metrics(result_path: Path, output_dir: Path) -> None:
    """Save mechanism, search health, front quality, cost, and convoy metrics."""
    data = read_result(result_path)
    stats = data["statistics"]
    calls = stats.get("communication_repair_calls", 0)
    exact = stats.get("exact_evaluations", 0)
    accepted = sum(
        row.get("accepted_front", 0)
        for row in stats.get("operator_counts", {}).values()
    )
    repair_front_entries = (
        stats.get("operator_counts", {})
        .get("communication_repair", {})
        .get("accepted_front", 0)
    )
    metrics = {
        "schema_version": 1,
        "mechanism": {
            "history": stats.get("metrics_history", []),
            "pool_to_front": stats.get("pool_to_front", 0),
            "pool_to_front_from_repair": stats.get("pool_to_front_from_repair", 0),
            "repair_calls": calls,
            "repair_reduced_cv": stats.get("communication_repair_reduced", 0),
            "repair_zeroed_cv": stats.get("communication_repair_zeroed", 0),
            "repair_front_entries": repair_front_entries,
            "repair_reduction_rate": stats.get("communication_repair_reduced", 0)
            / calls
            if calls
            else 0,
            "repair_zero_rate": stats.get("communication_repair_zeroed", 0) / calls
            if calls
            else 0,
            "pool_base_fraction": stats.get("pool_base_fraction", 0),
            "selection_history": stats.get("selection_history", []),
        },
        "search_health": {
            "history": stats.get("metrics_history", []),
            "operator_counts": stats.get("operator_counts", {}),
            "pool": stats.get("pool", {}),
            "cache_hits": stats.get("cache_hits", 0),
            "exact_evaluations": exact,
            "initialization_history": stats.get("initialization_history", []),
        },
        "front_quality": {
            "hypervolume": stats.get("archive_hypervolume", 0),
            "history": [
                {
                    "exact_evaluations": row.get("exact_evaluations", 0),
                    "hypervolume": row.get("hypervolume", 0),
                    "front_size": row.get("front_size", 0),
                    "maximum_reward": row.get("maximum_reward", 0),
                }
                for row in stats.get("metrics_history", [])
            ],
            "front_size": len(data.get("front", [])),
            "maximum_reward": stats.get("maximum_reward", 0),
            "minimum_mean_time_at_maximum_reward": stats.get(
                "minimum_mean_time_at_maximum_reward"
            ),
        },
        "cost_and_convoy": {
            "elapsed_seconds": data.get("elapsed_seconds"),
            "exact_evaluations": exact,
            "new_front_members": accepted,
            "evaluations_per_new_front_member": stats.get(
                "evaluations_per_new_front_member"
            ),
            "mean_front_task_jaccard": stats.get("mean_front_task_jaccard", 0),
        },
    }
    (output_dir / "metrics.json").write_text(
        json.dumps(metrics, indent=2, allow_nan=False) + "\n"
    )


def _reproduction_replacements(run_info: dict, output_dir: Path) -> dict[str, str]:
    """Describe the saved reproduction and local runtime environment."""
    command = f"./{_relative_to_root(output_dir)}/reproduce.sh"
    return {
        "{GIT_COMMIT}": run_info.get("repository_revision") or "unknown",
        "{PATCH_OR_NONE}": "working tree state is not embedded in this run",
        "{PYTHON_VERSION}": sys.version.split()[0],
        "{DEPENDENCY_SOURCE_OR_LOCKFILE}": _dependency_versions(),
        "{OPERATING_SYSTEM}": platform.platform(),
        "{REPRODUCE_SCRIPT}": "reproduce.sh",
        "{REPRODUCE_SCRIPT_LINK}": "reproduce.sh",
        "{REPRODUCE_COMMAND}": command,
        "{PLOT_COMMAND}": "# Plot generation disabled." if run_info.get("no_plots") else command,
        "{VALIDATION_COMMAND_AND_OUTCOME_OR_NOT_RUN}": "not run; unit tests are disabled by repository instructions",
        "{DETERMINISM_AND_RUNTIME_VARIABILITY_NOTE}": (
            "the seed fixes search randomness; wall-clock stopping can vary with machine load"
        ),
    }


def _write_readme(output_dir: Path, run_info: dict) -> None:
    """Fill the repository results template with facts from the saved run."""
    data = json.loads((output_dir / "result.json").read_text())
    replacements = {
        "{MAP_NAME}": str(data["problem"]["name"]),
        "{RUN_LABEL}": output_dir.name,
        **_instance_replacements(data["problem"], run_info, output_dir),
        **_problem_replacements(data["problem"]),
        **_search_replacements(data["config"], data["statistics"]),
        **_outcome_replacements(data),
        **_artifact_replacements(),
        **_reproduction_replacements(run_info, output_dir),
    }
    execution = data["config"]
    incremental = data["statistics"].get("incremental_evaluation", {})
    if execution.get("verify_incremental"):
        replacements["{VALIDATION_COMMAND_AND_OUTCOME_OR_NOT_RUN}"] = (
            f"complete-evaluation oracle: {incremental.get('oracle_evaluations', 0)} "
            f"comparisons, {incremental.get('oracle_divergences', 0)} divergences; "
            "unit tests were not run"
        )
    template = (run_readme_template(ROOT)).read_text()
    readme = template.replace(
        "handshake delta = `{HANDSHAKE_TIME}` s", "instantaneous in-range communication"
    )
    for placeholder, value in replacements.items():
        readme = readme.replace(placeholder, value)
    if data["problem"].get("budget_unit") == "distance":
        readme = readme.replace("Flight-time budgets:", "Geometric distance budgets (m):")
    readme += (
        "\n## Evaluation execution\n\n"
        f"- Workers: `{execution.get('evaluation_workers', 1)}`; "
        f"batch limit: `{execution.get('evaluation_batch_size', 8)}`.\n"
        f"- Parent reuse: `{execution.get('incremental_evaluation', False)}`; "
        f"complete-evaluation oracle: `{execution.get('verify_incremental', False)}`.\n"
        "- Archive updates and search randomness remain sequential. "
        "Worker time sums overlap coordinator wall time; do not add them.\n"
    )
    artifact_names = [
        "result.json",
        "result_neighborhoods.json",
        "metrics.json",
        "run-info.json",
        "run.log",
        "reproduce.sh",
        *run_info["plot_files"],
    ]
    artifact_links = _artifact_links(output_dir, artifact_names)
    readme = _replace_artifact_line(readme, artifact_links)
    (output_dir / "README.md").write_text(readme)


def _artifact_links(output_dir: Path, names: list[str]) -> str:
    """Return links for the artifacts that were actually generated."""
    return "; ".join(
        f"[{name}]({name})" for name in names if (output_dir / name).exists()
    )


def _replace_artifact_line(readme: str, artifact_links: str) -> str:
    """Replace the template's generic artifact list with saved files."""
    lines = readme.splitlines()
    updated = [
        f"- **Artifacts:** {artifact_links}."
        if line.startswith("- **Artifacts:**")
        else line
        for line in lines
    ]
    return "\n".join(updated) + "\n"


def _validate_output_dir(output_dir: Path) -> None:
    """Require every experiment bundle to be stored below results/."""
    results_dir = (ROOT / "results").resolve()
    if not output_dir.is_relative_to(results_dir) or output_dir == results_dir:
        raise SystemExit("--output-dir must name a subdirectory under results/")


def _solver_binary() -> Path:
    """Locate the compiled TOP-ICC solver (override with TOPCC_BIN)."""
    binary = Path(os.environ.get("TOPCC_BIN", ROOT / "cpp" / "build" / "topcc"))
    if not binary.is_file():
        raise SystemExit(f"TOP-ICC solver binary not found: {binary}; build it with `make -C cpp`")
    return binary


def _max_seconds(arguments: list[str]) -> float:
    """Read --max-seconds from the CLI arguments (solver default: 30 s)."""
    for index, argument in enumerate(arguments):
        if argument == "--max-seconds" and index + 1 < len(arguments):
            return float(arguments[index + 1])
        if argument.startswith("--max-seconds="):
            return float(argument.split("=", 1)[1])
    return 30.0


def _execute_search(
    output_dir: Path, arguments: list[str], *, no_plots: bool = False, compact: bool = False
) -> tuple[Path, list[str], float]:
    """Save the reproduction command and execute the TOP-ICC CLI."""
    max_seconds = _max_seconds(arguments)
    if not compact:
        reproduction_path = output_dir / "reproduce.sh"
        reproduction_path.write_text(_reproduction_script(output_dir, arguments, no_plots=no_plots))
        reproduction_path.chmod(0o755)
    result_path = output_dir / "result.json"
    command = [
        str(_solver_binary()),
        *arguments,
        "--output",
        _relative_to_root(result_path),
    ]
    started = perf_counter()
    with _search_progress(max_seconds):
        process = subprocess.run(
            command,
            check=False,
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        elapsed_seconds = perf_counter() - started
        (output_dir / "run.log").write_text(process.stdout + process.stderr)
        if process.returncode != 0:
            raise SystemExit(
                f"TOP-ICC exited with status {process.returncode}; see "
                f"{_relative_to_root(output_dir / 'run.log')}"
            )
    if compact:
        result_path = compress_result(result_path)
    return result_path, command, elapsed_seconds


def _complete_run(
    output_dir: Path,
    result_path: Path,
    command: list[str],
    elapsed_seconds: float,
    started_utc: str,
    *,
    no_plots: bool = False,
    compact: bool = False,
) -> dict:
    """Save diagnostics, metadata, and the completed results README."""
    _write_metrics(result_path, output_dir)
    if no_plots:
        from topcc.core.visualization.viz_sweep import save_tc_sweep

        save_tc_sweep(read_result(result_path), output_dir)
        plot_files = []
    else:
        plot_files = _generate_plots(result_path, output_dir, elapsed_seconds)
    run_info = {
        "schema_version": 1,
        "started_utc": started_utc,
        "finished_utc": datetime.now(UTC).isoformat(),
        "elapsed_seconds": elapsed_seconds,
        "command": command,
        "reproduction_script": None if compact else "reproduce.sh",
        "repository_revision": _git_revision(),
        "python_version": sys.version,
        "solver_binary": command[0],
        "solver_binary_sha256": hashlib.sha256(Path(command[0]).read_bytes()).hexdigest(),
        "platform": platform.platform(),
        "instance": _instance_hash(command[1:]),
        "result_file": result_path.name,
        "neighborhood_log": f"{result_path.name.removesuffix('.gz').removesuffix('.json')}_neighborhoods.json",
        "plot_files": plot_files,
        "no_plots": no_plots,
        "exit_status": 0,
    }
    (output_dir / "run-info.json").write_text(
        json.dumps(run_info, indent=2, allow_nan=False) + "\n"
    )
    if not compact:
        _write_readme(output_dir, run_info)
    print(json.dumps(run_info, indent=2))
    return run_info


def _run_experiment(
    output_dir: Path, arguments: list[str], *, no_plots: bool = False, compact: bool = False
) -> None:
    """Run the optimizer and assemble its reproducibility bundle."""
    output_dir.mkdir(parents=True, exist_ok=True)
    started_utc = datetime.now(UTC).isoformat()
    result_path, command, elapsed_seconds = _execute_search(output_dir, arguments, no_plots=no_plots, compact=compact)
    _complete_run(output_dir, result_path, command, elapsed_seconds, started_utc, no_plots=no_plots, compact=compact)


def _load_meta(value: str | None) -> dict:
    """Read the --meta JSON object, inline or from an @file."""
    if not value:
        return {}
    text = Path(value[1:]).read_text() if value.startswith("@") else value
    try:
        meta = json.loads(text)
    except json.JSONDecodeError as error:
        raise SystemExit(f"--meta is not valid JSON: {error}")
    if not isinstance(meta, dict):
        raise SystemExit("--meta must be a JSON object")
    return meta


def _safe_instance_sha256(arguments: list[str]) -> str | None:
    """Hash the instance file named in the arguments, or None when unreadable."""
    try:
        return _instance_hash(arguments)["sha256"]
    except (TypeError, OSError):
        return None


def _run_minimal(output_dir: Path, arguments: list[str], meta: dict) -> int:
    """Run the solver in minimal mode and write only <output-dir>/record.json.gz."""
    from run_record import merge_minimal, parse_time_output, write_record

    target = output_dir / "record.json.gz"
    if target.exists():
        raise SystemExit(f"{_relative_to_root(target)} already exists; refusing to overwrite it")
    binary = _solver_binary()
    output_dir.mkdir(parents=True, exist_ok=True)
    temp = output_dir / ".solver-record.json"
    command = [str(binary), *arguments, "--record-mode", "minimal"]
    timer = ["/usr/bin/time", "-l"] if sys.platform == "darwin" else (
        ["/usr/bin/time", "-v"] if Path("/usr/bin/time").exists() else []
    )
    meta = {"job_id": output_dir.name, **meta, "instance_sha256": _safe_instance_sha256(arguments)}
    started = perf_counter()
    try:
        with _search_progress(_max_seconds(arguments)):
            process = subprocess.run(
                [*timer, *command, "--output", str(temp)],
                check=False,
                cwd=ROOT,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
            )
        wall = perf_counter() - started
        run_info = {
            "commit": _git_revision(),
            "binary_sha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
            "command": command,
            "exit_code": process.returncode,
            **parse_time_output(process.stderr),
        }
        run_info.setdefault("wall_seconds", wall)
        if process.returncode == 0 and temp.is_file():
            record = merge_minimal(json.loads(temp.read_text()), meta, run_info)
        else:
            record = {
                "identification": {
                    **meta,
                    "solver": "topcc",
                    **{key: run_info[key] for key in ("commit", "binary_sha256", "command")},
                },
                "effort": {
                    key: value
                    for key, value in run_info.items()
                    if key not in ("commit", "binary_sha256", "command")
                }
                | {"stderr_tail": process.stderr[-2000:]},
            }
        write_record(target, record)
    finally:
        temp.unlink(missing_ok=True)
    info = record["effort"]
    print(
        f"{output_dir.name} rc={process.returncode} wall={info.get('wall_seconds')} cpu={info.get('cpu_seconds')} "
        f"rss={info.get('max_rss_mb')}MB size={target.stat().st_size} B -> {_relative_to_root(target)}"
    )
    return 0 if process.returncode == 0 and "counters" in record else 1


def main() -> int:
    """Run topcc and save a minimal record (default) or the full reproducibility bundle."""
    arguments, topcc_arguments = _parse_arguments()
    output_dir = (ROOT / arguments.output_dir).resolve()
    _validate_output_dir(output_dir)
    if not topcc_arguments:
        raise SystemExit("Pass topcc parameters after --, for example -- --seed 42")
    if arguments.record_mode == "minimal":
        if arguments.no_plots or arguments.compact_artifacts:
            raise SystemExit("--no-plots and --compact-artifacts apply only to --record-mode full")
        return _run_minimal(output_dir, topcc_arguments, _load_meta(arguments.meta))
    _run_experiment(output_dir, topcc_arguments, no_plots=arguments.no_plots, compact=arguments.compact_artifacts)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
