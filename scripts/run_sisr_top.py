"""Run the pinned original SISR-TOP solver on one native Chao instance."""

import argparse
import hashlib
import json
import math
import os
import re
import shlex
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

from top_icc.core.application.result_io import compress_result

from prepare_sisr_top import COMMIT, prepare


from script_paths import TOPICC_ROOT as ROOT, SCRIPT_DIR, run_readme_template


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def native_text(data):
    budgets = {float(agent["distance_budget"]) for agent in data["agents"]}
    if len(budgets) != 1:
        raise ValueError("SISR-TOP accepts one shared route-distance limit; agent budgets differ")
    if any(not float(task["reward"]).is_integer() for task in data["tasks"]):
        raise ValueError("upstream SISR-TOP stores integer rewards; non-integral reward adapter is unsupported")
    points = [(data["start"][0], data["start"][1], 0)]
    points.extend((task["position"][0], task["position"][1], int(task["reward"])) for task in data["tasks"])
    points.append((data["end"][0], data["end"][1], 0))
    lines = [f"n {len(points)}", f"m {len(data['agents'])}", f"tmax {next(iter(budgets))}"]
    lines.extend(f"{x:.17g} {y:.17g} {reward}" for x, y, reward in points)
    return "\n".join(lines) + "\n", points


def validate_result(data, points, result):
    if result.get("status") not in ("completed", "trivial_optimum_reward_zero"):
        return {"status": result.get("status", "missing_result"), "verified": False}
    budget = float(data["agents"][0]["distance_budget"])
    expected = sum(int(task["reward"]) for task in data["tasks"])
    seen = set()
    route_metrics = []
    for route in result.get("Routes", []):
        stops = [stop["Location"] for stop in route["Stops"]]
        if not stops or stops[0] != 0 or stops[-1] != len(points) - 1:
            raise ValueError("SISR route endpoints do not match the original Chao input")
        length = sum(math.dist(points[a][:2], points[b][:2]) for a, b in zip(stops, stops[1:]))
        route_tasks = [node for node in stops[1:-1]]
        if any(node <= 0 or node >= len(points) - 1 for node in route_tasks):
            raise ValueError("SISR route contains a non-task internal location")
        if seen.intersection(route_tasks):
            raise ValueError("SISR route set collects a task more than once")
        seen.update(route_tasks)
        score = sum(points[node][2] for node in route_tasks)
        if length > budget + 1e-8:
            raise ValueError(f"SISR route exceeds distance budget: {length} > {budget}")
        if score != route["Score"] or abs(length - route["Distance"]) > 1e-7:
            raise ValueError("SISR reported route statistics do not match original coordinates")
        route_metrics.append({"distance": length, "reward": score, "task_ids": route_tasks})
    reward = sum(item["reward"] for item in route_metrics)
    if reward != result["SolutionStats"]["TotalScore"]:
        raise ValueError("SISR total reward does not match route-level reward")
    return {"status": "passed", "verified": True, "reward": reward, "available_reward": expected, "routes": route_metrics, "distance_budget": budget, "route_count": len(route_metrics), "communication_or_kinematic_check": "not applicable to geometric SISR-TOP; no KOP applied"}


def write_plot(data, points, result, output):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    figure, axis = plt.subplots(figsize=(8, 6), constrained_layout=True)
    for index, route in enumerate(result.get("Routes", [])):
        ids = [stop["Location"] for stop in route["Stops"]]
        axis.plot([points[i][0] for i in ids], [points[i][1] for i in ids], marker="o", linewidth=1.5, label=f"Route {index + 1}")
    task_x = [task["position"][0] for task in data["tasks"]]
    task_y = [task["position"][1] for task in data["tasks"]]
    axis.scatter(task_x, task_y, c="#9ca3af", marker=".", label="Unselected tasks")
    axis.scatter([data["start"][0]], [data["start"][1]], marker="s", c="black", label="Start")
    axis.scatter([data["end"][0]], [data["end"][1]], marker="X", c="#111827", label="End")
    axis.set_title("SISR-TOP geometric routes")
    axis.set_xlabel("x (source units)")
    axis.set_ylabel("y (source units)")
    axis.grid(alpha=0.2)
    axis.legend(loc="best", fontsize="small")
    figure.savefig(output, dpi=160)
    plt.close(figure)


def write_animation(points, result, output):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.animation import FuncAnimation, PillowWriter

    routes = [[stop["Location"] for stop in route["Stops"]] for route in result.get("Routes", [])]
    figure, axis = plt.subplots(figsize=(8, 6), constrained_layout=True)
    all_ids = sorted({node for route in routes for node in route})
    axis.scatter([points[i][0] for i in all_ids], [points[i][1] for i in all_ids], c="#9ca3af", s=14)
    lines = [axis.plot([], [], marker="o", linewidth=1.5, label=f"Route {i + 1}")[0] for i in range(len(routes))]
    axis.scatter([points[0][0]], [points[0][1]], marker="s", c="black", label="Start")
    axis.scatter([points[-1][0]], [points[-1][1]], marker="X", c="#111827", label="End")
    axis.set_title("SISR-TOP route order (frame timing is illustrative only)")
    axis.set_xlabel("x (source units)")
    axis.set_ylabel("y (source units)")
    axis.grid(alpha=0.2)
    axis.legend(loc="best", fontsize="small")
    axis.set_xlim(min(point[0] for point in points) - 1, max(point[0] for point in points) + 1)
    axis.set_ylim(min(point[1] for point in points) - 1, max(point[1] for point in points) + 1)
    frame_count = max((len(route) for route in routes), default=1)

    def update(frame):
        for line, route in zip(lines, routes):
            visible = route[: min(frame + 1, len(route))]
            line.set_data([points[node][0] for node in visible], [points[node][1] for node in visible])
        return lines

    animation = FuncAnimation(figure, update, frames=frame_count, interval=250, blit=False, repeat=False)
    animation.save(output, writer=PillowWriter(fps=4))
    plt.close(figure)


def make_readme(data, result, run_info, output_dir, instance_path):
    template = (run_readme_template(ROOT)).read_text()
    replacements = {
        "{MAP_NAME}": data["name"], "{RUN_LABEL}": "SISR-TOP upstream baseline",
        "{INSTANCE_PATH}": str(instance_path.relative_to(ROOT)), "{INSTANCE_LINK}": os.path.relpath(instance_path, output_dir), "{INSTANCE_SHA256}": sha256(instance_path),
        "{UNITS}": "Chao coordinates and geometric distance; Euclidean double precision, no rounding", "{MAP_BOUNDS_OR_SIZE}": "see input JSON", "{AGENT_COUNT}": str(len(data["agents"])),
        "{START_POSITIONS}": str(data["start"]), "{END_POSITIONS}": str(data["end"]), "{INITIAL_VELOCITIES}": "not modeled by geometric TOP", "{VELOCITY_LIMITS}": "not modeled", "{ACCELERATION_LIMITS}": "not modeled",
        "{VELOCITY_HEADINGS}": "not modeled", "{SPEED_FRACTIONS}": "not modeled", "{BUDGETS_SECONDS}": "not applicable; geometric per-route Tmax=" + str(data["agents"][0]["distance_budget"]), "{TASK_COUNT}": str(len(data["tasks"])),
        "{TOTAL_REWARD}": str(sum(task["reward"] for task in data["tasks"])), "{REWARD_RULE}": "unique visited Chao task rewards", "{COMMUNICATION_RANGE}": "not modeled", "{DISTANCE_UNITS}": "source units", "{HANDSHAKE_TIME}": "not modeled", "{RECURRENCE_BOUND}": "not modeled",
        "{COLLISION_RULES}": "not modeled", "{MOTION_RULES}": "geometric Euclidean routes", "{OTHER_ASSUMPTIONS}": "original SISR-TOP objective and geometric budget; no KOP or trajectory reconstruction",
        "{ALGORITHM}": "upstream Slack Induction by String Removals for TOP", "{SEED}": str(run_info["seed"]), "{TIME_CAP_SECONDS}": str(run_info["time_limit_seconds"]), "{EVALUATION_CAP}": "upstream fixed iteration count", "{ITERATION_CAP}": "upstream configuration",
        "{HV_THRESHOLD}": "not applicable", "{MAX_NEIGHBORHOOD_PASSES}": "not applicable", "{FREE_SEGMENT_RADIUS}": "not applicable", "{EPSILON_WIDTHS}": "not applicable", "{HV_REFERENCE_POINT}": "not applicable", "{HV_SCALES}": "not applicable", "{WAYPOINT_STEPS}": "not applicable", "{VELOCITY_SEGMENT_LENGTHS}": "not applicable", "{MAX_FREE_WAYPOINTS}": "not applicable", "{NEIGHBORHOOD_CANDIDATES}": "not applicable", "{DISABLED_NEIGHBORHOODS}": "not applicable",
        "{STATUS}": run_info["status"], "{ELAPSED_SECONDS}": f"{run_info['elapsed_seconds']:.6f}", "{EVALUATION_COUNT}": "not emitted upstream", "{OUTER_ITERATION_COUNT}": str(run_info.get("iterations_completed", "not emitted")), "{NEIGHBORHOOD_PASS_COUNTS}": "not applicable", "{ARCHIVE_SIZE}": "not applicable", "{TC_FEASIBLE_ARCHIVE_SIZE}": "not applicable",
        "{BEST_FEASIBLE_REWARD}": str(result.get("SolutionStats", {}).get("TotalScore", "NA")), "{BEST_FEASIBLE_MEAN_TIME}": "not modeled", "{BEST_FEASIBLE_DELTA}": "not modeled", "{FINAL_HYPERVOLUME}": "not applicable", "{POOL_BASE_FRACTION}": "not applicable", "{POOL_TO_FRONT}": "not applicable", "{POOL_TO_FRONT_FROM_REPAIR}": "not applicable", "{REPAIR_CALLS}": "not applicable", "{REPAIR_REDUCED}": "not applicable", "{REPAIR_ZEROED}": "not applicable", "{REPAIR_FRONT_ENTRIES}": "not applicable", "{MEAN_TASK_JACCARD}": "not applicable",
        "{CONCISE_EVIDENCE_BASED_OBSERVATIONS}": f"reward {result.get('SolutionStats', {}).get('TotalScore', 'NA')}; status {run_info['status']}; independent geometric route validation {run_info.get('validation', {}).get('status', 'not run')}.", "{RELEVANT_LIMITATIONS_OR_NONE}": "Upstream progress reports only reward improvements; the campaign patch adds timestamped incumbent/checkpoint route snapshots. Native iteration evaluations are not exposed; a run ending by iteration limit retains natural termination.",
        "{RESULT_JSON}": "result.json", "{RESULT_JSON_LINK}": "result.json", "{BEST_PATH_PLOT}": "paths.png", "{BEST_PATH_LINK}": "paths.png", "{PARETO_PLOT}": "not applicable", "{PARETO_LINK}": "#", "{DELTA_PLOT}": "not applicable", "{DELTA_PLOT_LINK}": "#", "{PARETO_EVOLUTION_PLOT}": "not applicable", "{PARETO_EVOLUTION_LINK}": "#", "{NEIGHBORHOOD_LOG}": "neighborhood.log", "{NEIGHBORHOOD_LOG_LINK}": "neighborhood.log",
        "{GIT_COMMIT}": run_info["campaign_repository_commit"], "{PATCH_OR_NONE}": "baselines/sisr-top/campaign.patch; upstream commit " + run_info["repository_commit"] + "; only runtime instrumentation and defensive undefined-behavior fixes", "{PYTHON_VERSION}": sys.version.split()[0], "{DEPENDENCY_SOURCE_OR_LOCKFILE}": "C++20 clang++ and upstream bundled headers", "{OPERATING_SYSTEM}": run_info["platform"], "{REPRODUCE_SCRIPT}": "reproduce.sh", "{REPRODUCE_SCRIPT_LINK}": "reproduce.sh", "{REPRODUCE_COMMAND}": run_info["reproduction_command"], "{PLOT_COMMAND}": "# Plot generation disabled." if run_info.get("no_plots") else run_info["reproduction_command"], "{VALIDATION_COMMAND_AND_OUTCOME_OR_NOT_RUN}": "Independent route score and Euclidean distance recomputation; " + run_info.get("validation", {}).get("status", "not run"), "{DETERMINISM_AND_RUNTIME_VARIABILITY_NOTE}": "Seed is fixed; wall-clock cutoff and OS scheduling can vary the last completed SISR iteration. The native cooling schedule is not extended when stopped.",
    }
    for old, new in replacements.items():
        template = template.replace(old, new)
    template = re.sub(r"- \*\*Communication violation:.*\n", "", template)
    template = re.sub(r"- \*\*Segment FREE moves:.*\n", "", template)
    template = re.sub(r"- \*\*Visit velocities:.*\n", "", template)
    template = re.sub(r"- \*\*Neighborhood repetition:.*\n", "", template)
    template = re.sub(r"- \*\*Archive:.*\n", "", template)
    template = re.sub(r"- \*\*Archive hypervolume:.*\n", "", template)
    template = re.sub(r"- \*\*Pool and repair:.*\n", "", template)
    template = re.sub(r"- \*\*Convoy diagnostic:.*\n", "", template)
    template = re.sub(r"- \*\*Best Tc-feasible solution:.*\n", f"- **Best SISR solution:** reward `{result.get('SolutionStats', {}).get('TotalScore', 'NA')}` of `{sum(task['reward'] for task in data['tasks'])}`.\n", template)
    artifacts = "upstream result JSON [`result.json`](result.json), status and command output [`run.log`](run.log), and preflight/solver event record [`events.jsonl`](events.jsonl)."
    if not run_info.get("no_plots") and result.get("status") in ("completed", "trivial_optimum_reward_zero"):
        artifacts += " Static geometric routes [`paths.png`](paths.png) and route-order animation [`paths-animation.gif`](paths-animation.gif); animation frame timing has no physical time semantics."
    template = re.sub(r"- \*\*Artifacts:.*\n", "- **Artifacts:** " + artifacts + "\n", template)
    template = re.sub(r"- \*\*Neighborhood execution log:.*\n", "- **Neighborhood execution log:** not applicable; upstream SISR-TOP does not emit TOP-ICC neighborhood-call events. See [`neighborhood.log`](neighborhood.log).\n", template)
    template += "\n\nSISR-specific artifacts: [`run-info.json`](run-info.json), [`events.jsonl`](events.jsonl), [`input.txt`](input.txt), and [`run.log`](run.log). The neighborhood log states why TOP-ICC neighborhood data are not applicable.\n"
    (output_dir / "README.md").write_text(template)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--instance", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--source-dir", type=Path, default=None)
    parser.add_argument("--configuration", type=Path, default=None)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--time-limit-seconds", type=float, default=600)
    parser.add_argument("--no-plots", action="store_true", help="save results without plots or animation")
    parser.add_argument("--compact-artifacts", action="store_true", help="gzip results and omit README and reproduction script")
    args = parser.parse_args()
    instance_path = args.instance if args.instance.is_absolute() else ROOT / args.instance
    output_dir = args.output_dir if args.output_dir.is_absolute() else ROOT / args.output_dir
    output_dir.mkdir(parents=True, exist_ok=True)
    data = json.loads(instance_path.read_text())
    native, points = native_text(data)
    native_path = output_dir / "input.txt"
    native_path.write_text(native)
    source_dir = args.source_dir or Path(os.environ.get("TMPDIR", "/tmp")) / f"sisr-top-{COMMIT[:12]}"
    source_dir = source_dir.resolve()
    direct_distance = math.dist(data["start"], data["end"])
    budget = float(data["agents"][0]["distance_budget"])
    eligible = [task for task in data["tasks"] if math.dist(data["start"], task["position"]) + math.dist(task["position"], data["end"]) <= budget + 1e-9]
    result_path = output_dir / "result.json"
    event_path = output_dir / "events.jsonl"
    if event_path.exists():
        event_path.unlink()
    started_at_utc = datetime.now(UTC).isoformat()
    started = time.perf_counter()
    build_seconds = 0.0
    if direct_distance > budget + 1e-9:
        result = {"status": "infeasible_direct_depot_path", "reason": "the direct start-to-end distance exceeds Tmax", "distance": direct_distance, "Tmax": budget, "Seed": args.seed}
        command = []
        completed = subprocess.CompletedProcess([], 0, "Certified infeasible: direct depot path exceeds Tmax.\n", "")
    elif not eligible:
        result = {"status": "trivial_optimum_reward_zero", "Seed": args.seed, "Routes": [{"Vehicle": {"Id": i, "StartLocation": 0, "EndLocation": len(points) - 1, "MaxDistance": budget}, "Stops": [{"Location": 0}, {"Location": len(points) - 1}], "Distance": direct_distance, "Score": 0} for i in range(len(data["agents"]))], "SolutionStats": {"TotalScore": 0, "NumberOfVehicles": len(data["agents"]), "TotalCoveredDistance": direct_distance * len(data["agents"]), "ComputationTime": 0.0}, "reason": "all tasks are individually unreachable under the route budget; zero reward is certified optimal"}
        command = []
        completed = subprocess.CompletedProcess([], 0, "Certified trivial optimum: no task can be reached within Tmax.\n", "")
    elif len(eligible) < 4:
        result = {"status": "unsupported_postfilter_small_instance", "eligible_tasks": len(eligible), "Seed": args.seed, "reason": "upstream KNN_2/KNN_5 preprocessing requires at least four retained tasks (six nodes including depots)"}
        command = []
        completed = subprocess.CompletedProcess([], 0, "Unsupported: fewer than four reachable tasks remain after the native feasibility filter.\n", "")
    else:
        build_started = time.perf_counter()
        binary = prepare(source_dir)
        build_seconds = time.perf_counter() - build_started
        configuration = args.configuration or (source_dir / "config.json")
        configuration = configuration.resolve()
        command = [str(binary), "--instance", str(native_path), "--configuration", str(configuration), "--output-json", str(result_path), "--event-log", str(event_path), "--seed", str(args.seed), "--time-limit-seconds", str(args.time_limit_seconds)]
        started_at_utc = datetime.now(UTC).isoformat()
        started = time.perf_counter()
        completed = subprocess.run(command, cwd=source_dir, capture_output=True, text=True)
        result = json.loads(result_path.read_text()) if result_path.exists() else {"status": "solver_failed", "returncode": completed.returncode}
        if completed.returncode != 0:
            result["upstream_status_before_failure"] = result.get("status")
            result["status"] = "solver_failed"
    elapsed = time.perf_counter() - started
    (output_dir / "run.log").write_text(completed.stdout + completed.stderr)
    if not result_path.exists():
        result_path.write_text(json.dumps(result, indent=2) + "\n")
    if not event_path.exists():
        event_path.write_text(json.dumps({"kind": "preflight", "elapsed_seconds": elapsed, "seed": args.seed, "status": result.get("status"), "routes": result.get("Routes", [])}, separators=(",", ":")) + "\n")
    validation = validate_result(data, points, result)
    run_info = {"started_at_utc": started_at_utc, "status": result.get("status", "solver_failed"), "elapsed_seconds": elapsed, "build_preparation_seconds": build_seconds, "time_limit_seconds": args.time_limit_seconds, "seed": args.seed, "repository": "https://github.com/hankarudova/open-source-sisr-routing", "repository_branch": "top", "repository_commit": COMMIT, "license": "Apache-2.0", "distance_type": "double", "campaign_patch_sha256": sha256(ROOT / "baselines/sisr-top/campaign.patch"), "source_instance": str(instance_path.relative_to(ROOT)), "source_instance_sha256": sha256(instance_path), "native_input_sha256": sha256(native_path), "configuration_path": str(configuration) if command else None, "configuration_sha256": sha256(configuration) if command else None, "termination_reason": result.get("TerminationReason", result.get("status")), "command": command, "returncode": completed.returncode, "platform": sys.platform, "validation": validation, "output_fields": ["upstream result JSON", "incumbent events with original node IDs", "checkpoint route snapshots"]}
    run_info["iterations_completed"] = result.get("IterationsCompleted", 0)
    (output_dir / "run-info.json").write_text(json.dumps(run_info, indent=2) + "\n")
    (output_dir / "neighborhood.log").write_text("Not applicable: SISR-TOP has no TOP-ICC neighborhood call stream. No neighborhood events were fabricated.\n")
    if not args.no_plots and result.get("status") in ("completed", "trivial_optimum_reward_zero"):
        write_plot(data, points, result, output_dir / "paths.png")
        write_animation(points, result, output_dir / "paths-animation.gif")
    campaign_repository_commit = os.environ.get("IMAGE_COMMIT") or subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    wrapper_args = [".venv/bin/python", str(SCRIPT_DIR / "run_sisr_top.py"), "--instance", str(instance_path.relative_to(ROOT)), "--output-dir", str(output_dir.relative_to(ROOT)), "--source-dir", str(source_dir), "--seed", str(args.seed), "--time-limit-seconds", str(args.time_limit_seconds)]
    if args.configuration:
        wrapper_args.extend(["--configuration", str(args.configuration.resolve())])
    if args.no_plots:
        wrapper_args.append("--no-plots")
    reproduction_command = 'TOPICC_CHECKOUT="$PWD" caffeinate -i ' + shlex.join(wrapper_args)
    if args.compact_artifacts:
        result_path = compress_result(result_path)
    run_info["result_file"] = result_path.name
    run_info["no_plots"] = args.no_plots
    run_info.update({"campaign_repository_commit": campaign_repository_commit, "source_dir": str(source_dir), "reproduction_command": reproduction_command})
    (output_dir / "run-info.json").write_text(json.dumps(run_info, indent=2) + "\n")
    script = f"#!/bin/sh\nset -eu\ncd {shlex.quote(str(ROOT))}\n{reproduction_command}\n"
    if not args.compact_artifacts:
        (output_dir / "reproduce.sh").write_text(script)
        (output_dir / "reproduce.sh").chmod(0o755)
        make_readme(data, result, run_info, output_dir, instance_path)
    print(json.dumps(run_info, indent=2))
    return completed.returncode


if __name__ == "__main__":
    raise SystemExit(main())
