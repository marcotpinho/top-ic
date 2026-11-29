from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor, as_completed
import csv
import json
import math
import os
from pathlib import Path
import subprocess
from threading import Lock


ROOT = Path(__file__).resolve().parents[1]
TOPCC_ROOT = ROOT.parent / "top-cc-comparison-20261116"
FIELDS = (
    "instance",
    "set",
    "algorithm",
    "status",
    "num_vertices",
    "num_agents",
    "time_budget",
    "total_reward",
    "best_reward",
    "mean_completion_time",
    "peak_staleness",
    "evaluations",
    "elapsed_seconds",
    "result_dir",
    "error",
)


def arguments():
    parser = ArgumentParser()
    parser.add_argument("--source-dir", required=True, type=Path)
    parser.add_argument("--output-root", required=True, type=Path)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--max-seconds", type=float, default=1800.0)
    parser.add_argument("--seed", type=int, default=42)
    return parser.parse_args()


def read_chao(path):
    lines = [line.split() for line in path.read_text().splitlines() if line.strip()]
    num_vertices = int(float(lines[0][1]))
    num_agents = int(lines[1][1])
    time_budget = float(lines[2][1])
    points = [tuple(float(value) for value in line[:3]) for line in lines[3:]]
    if len(points) != num_vertices:
        raise ValueError(f"{path}: expected {num_vertices} points, found {len(points)}")
    return num_vertices, num_agents, time_budget, points


def write_instance(source, destination):
    num_vertices, num_agents, time_budget, points = read_chao(source)
    start = list(points[0][:2])
    end = list(points[-1][:2])
    problem = {
        "schema_version": 1,
        "budget_unit": "seconds",
        "coordinate_unit": "meters",
        "name": source.stem,
        "start": start,
        "end": end,
        "tasks": [
            {
                "id": f"{source.stem}-v{index:03d}",
                "position": list(point[:2]),
                "reward": point[2],
            }
            for index, point in enumerate(points[1:-1], 1)
        ],
        "agents": [
            {
                "time_budget": time_budget,
                "velocity_axis_limit": [1.0, 1.0],
                "acceleration_axis_limit": [1.0, 1.0],
                "initial_velocity": [0.0, 0.0],
            }
            for _ in range(num_agents)
        ],
        "scenario_metadata": {
            "source": "Chao TOP benchmark",
            "source_file": source.name,
            "comparison_protocol": "TOP-CC versus TOP-ICC at Tc=0 and RSSI threshold -40 dBm",
        },
    }
    destination.write_text(json.dumps(problem, indent=2) + "\n")
    return num_vertices, num_agents, time_budget, points


def result_row(source, algorithm, output_dir):
    num_vertices, num_agents, time_budget, points = read_chao(source)
    row = {
        "instance": source.stem,
        "set": source.stem.split(".", 1)[0],
        "algorithm": algorithm,
        "status": "pending",
        "num_vertices": num_vertices,
        "num_agents": num_agents,
        "time_budget": time_budget,
        "total_reward": sum(point[2] for point in points[1:-1]),
        "best_reward": "",
        "mean_completion_time": "",
        "peak_staleness": "",
        "evaluations": "",
        "elapsed_seconds": "",
        "result_dir": output_dir.relative_to(ROOT).as_posix(),
        "error": "",
    }
    result_path = output_dir / "result.json"
    if not result_path.exists() or not (output_dir / "README.md").exists():
        return row
    try:
        result = json.loads(result_path.read_text())
        if algorithm == "top-icc":
            feasible = [
                result["front"][index]
                for index in result.get("feasible_front_indices", [])
            ]
            best = max(
                feasible,
                key=lambda solution: (solution["reward"], -solution["objectives"][1]),
                default=None,
            )
            row.update(
                status=result.get("status", "complete"),
                best_reward=best["reward"] if best else "",
                mean_completion_time=best["objectives"][1] if best else "",
                peak_staleness=best["peak_staleness"] if best else "",
                evaluations=result.get("statistics", {}).get("exact_evaluations", ""),
                elapsed_seconds=result.get("elapsed_seconds", ""),
            )
        else:
            best = result.get("best_connected")
            row.update(
                status=result.get("status", "complete"),
                best_reward=best["reward"] if best else "",
                mean_completion_time=best["mean_completion_time"] if best else "",
                peak_staleness=0 if best else "",
                evaluations=result.get("statistics", {}).get("evaluations", ""),
                elapsed_seconds=result.get("elapsed_seconds", ""),
            )
    except Exception as error:
        row.update(status="parse_error", error=repr(error))
    return row


def write_csv(path, rows):
    temporary = path.with_suffix(".csv.tmp")
    with temporary.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(
            rows[key]
            for key in sorted(rows, key=lambda item: (item[0], item[1]))
        )
    os.replace(temporary, path)


def top_icc_command(instance, output_dir, max_seconds, seed, communication_range):
    return [
        str(ROOT / ".venv/bin/python"),
        str(ROOT / "scripts/run_experiment.py"),
        "--output-dir",
        output_dir.relative_to(ROOT).as_posix(),
        "--",
        "--instance",
        instance.relative_to(ROOT).as_posix(),
        "--seed",
        str(seed),
        "--comm-range",
        str(communication_range),
        "--recurrence-bound",
        "0",
        "--waypoint-steps",
        str(communication_range / 2),
        str(communication_range / 8),
        "--free-segment-radius",
        str(communication_range),
        "--max-seconds",
        str(max_seconds),
        "--max-evaluations",
        "1000000",
        "--max-iterations",
        "1000000",
        "--evaluation-workers",
        "1",
        "--batch-eval",
    ]


def top_cc_command(instance, output_dir, max_seconds, seed, communication_range):
    return [
        str(TOPCC_ROOT / ".venv/bin/python"),
        str(TOPCC_ROOT / "comparison_runner.py"),
        "--instance",
        str(instance),
        "--output-dir",
        str(output_dir),
        "--topicc-root",
        str(ROOT),
        "--max-seconds",
        str(max_seconds),
        "--seed",
        str(seed),
        "--speed",
        "1",
        "--comm-range",
        str(communication_range),
        "--algorithm",
        "multi_vis",
        "--archive-size",
        "40",
        "--connected-convoy-seed",
        "--deadline-lead",
        "10",
    ]


def execute(command, cwd, log_path):
    environment = os.environ.copy()
    for name in (
        "OMP_NUM_THREADS",
        "OPENBLAS_NUM_THREADS",
        "MKL_NUM_THREADS",
        "VECLIB_MAXIMUM_THREADS",
        "NUMBA_NUM_THREADS",
    ):
        environment[name] = "1"
    with log_path.open("a") as stream:
        completed = subprocess.run(
            command,
            cwd=cwd,
            env=environment,
            stdout=stream,
            stderr=subprocess.STDOUT,
            check=False,
        )
    return completed.returncode


def main():
    args = arguments()
    source_dir = args.source_dir.resolve()
    output_root = args.output_root.resolve()
    if not output_root.is_relative_to((ROOT / "results").resolve()):
        raise SystemExit("--output-root must be under results/")
    output_root.mkdir(parents=True, exist_ok=True)
    instance_dir = output_root / "_instances"
    instance_dir.mkdir(exist_ok=True)
    sources = sorted(source_dir.glob("p[4-7].*.txt"))
    if len(sources) != 240:
        raise SystemExit(f"expected 240 Chao set 4-7 instances, found {len(sources)}")
    rows = {}
    jobs = []
    communication_range = math.sqrt(10.0)
    for source in sources:
        instance = instance_dir / f"{source.stem}.json"
        write_instance(source, instance)
        for algorithm in ("top-cc", "top-icc"):
            output_dir = output_root / source.stem / algorithm
            output_dir.mkdir(parents=True, exist_ok=True)
            key = (source.stem, algorithm)
            rows[key] = result_row(source, algorithm, output_dir)
            if rows[key]["status"] in {"pending", "parse_error"}:
                jobs.append((source, instance, algorithm, output_dir))
    csv_path = output_root / "comparison.csv"
    lock = Lock()
    write_csv(csv_path, rows)

    def run(job):
        source, instance, algorithm, output_dir = job
        key = (source.stem, algorithm)
        with lock:
            rows[key]["status"] = "running"
            rows[key]["error"] = ""
            write_csv(csv_path, rows)
        if algorithm == "top-icc":
            command = top_icc_command(
                instance, output_dir, args.max_seconds, args.seed, communication_range
            )
            returncode = execute(command, ROOT, output_dir / "launcher.log")
        else:
            command = top_cc_command(
                instance, output_dir, args.max_seconds, args.seed, communication_range
            )
            returncode = execute(command, TOPCC_ROOT, output_dir / "run.log")
        with lock:
            rows[key] = result_row(source, algorithm, output_dir)
            if returncode != 0:
                rows[key]["status"] = "failed"
                rows[key]["error"] = f"exit status {returncode}"
            write_csv(csv_path, rows)
        return key, returncode

    with ThreadPoolExecutor(max_workers=args.workers) as executor:
        futures = [executor.submit(run, job) for job in jobs]
        for future in as_completed(futures):
            key, returncode = future.result()
            print(f"{key[0]} {key[1]} exit={returncode}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
