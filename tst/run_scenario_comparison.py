from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor, as_completed
import csv
import json
import os
from pathlib import Path
import subprocess
from threading import Lock


ROOT = Path(__file__).resolve().parents[1]
TOPCC_ROOT = ROOT.parent / "top-cc-comparison-20261116"
FIELDS = (
    "scenario",
    "algorithm",
    "status",
    "tasks",
    "agents",
    "total_reward",
    "comm_range",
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
    parser.add_argument("--scenario-dir", required=True, type=Path)
    parser.add_argument("--output-root", required=True, type=Path)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--max-seconds", type=float, default=600.0)
    parser.add_argument("--seed", type=int, default=42)
    return parser.parse_args()


def scenario_data(path):
    data = json.loads(path.read_text())
    recommended = data["scenario_metadata"]["recommended_search"]
    return data, float(recommended["comm_range"]), recommended["waypoint_steps"]


def base_row(path, algorithm, output_dir):
    data, communication_range, _ = scenario_data(path)
    return {
        "scenario": data["name"],
        "algorithm": algorithm,
        "status": "pending",
        "tasks": len(data["tasks"]),
        "agents": len(data["agents"]),
        "total_reward": sum(task["reward"] for task in data["tasks"]),
        "comm_range": communication_range,
        "best_reward": "",
        "mean_completion_time": "",
        "peak_staleness": "",
        "evaluations": "",
        "elapsed_seconds": "",
        "result_dir": output_dir.relative_to(ROOT).as_posix(),
        "error": "",
    }


def result_row(path, algorithm, output_dir):
    row = base_row(path, algorithm, output_dir)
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
        writer.writerows(rows[key] for key in sorted(rows))
    os.replace(temporary, path)


def top_icc_command(path, output_dir, max_seconds, seed):
    _, communication_range, waypoint_steps = scenario_data(path)
    return [
        str(ROOT / ".venv/bin/python"),
        str(ROOT / "scripts/run_experiment.py"),
        "--output-dir",
        output_dir.relative_to(ROOT).as_posix(),
        "--",
        "--instance",
        path.relative_to(ROOT).as_posix(),
        "--seed",
        str(seed),
        "--comm-range",
        str(communication_range),
        "--recurrence-bound",
        "0",
        "--waypoint-steps",
        *(str(value) for value in waypoint_steps),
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


def top_cc_command(path, output_dir, max_seconds, seed):
    _, communication_range, _ = scenario_data(path)
    return [
        str(TOPCC_ROOT / ".venv/bin/python"),
        str(TOPCC_ROOT / "comparison_runner.py"),
        "--instance",
        str(path),
        "--output-dir",
        str(output_dir),
        "--topicc-root",
        str(ROOT),
        "--max-seconds",
        str(max_seconds),
        "--seed",
        str(seed),
        "--speed",
        "3",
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
    scenario_dir = args.scenario_dir.resolve()
    output_root = args.output_root.resolve()
    if not output_root.is_relative_to((ROOT / "results").resolve()):
        raise SystemExit("--output-root must be under results/")
    paths = sorted(scenario_dir.glob("[0-9][0-9]_*.json"))
    if len(paths) != 8:
        raise SystemExit(f"expected 8 scenario instances, found {len(paths)}")
    output_root.mkdir(parents=True, exist_ok=True)
    rows = {}
    jobs = []
    for path in paths:
        for algorithm in ("top-cc", "top-icc"):
            output_dir = output_root / path.stem / algorithm
            output_dir.mkdir(parents=True, exist_ok=True)
            key = (path.stem, algorithm)
            rows[key] = result_row(path, algorithm, output_dir)
            if rows[key]["status"] in {"pending", "parse_error", "failed", "stopped"}:
                jobs.append((path, algorithm, output_dir))
    csv_path = output_root / "comparison.csv"
    lock = Lock()
    write_csv(csv_path, rows)

    def run(job):
        path, algorithm, output_dir = job
        key = (path.stem, algorithm)
        with lock:
            rows[key]["status"] = "running"
            rows[key]["error"] = ""
            write_csv(csv_path, rows)
        if algorithm == "top-icc":
            command = top_icc_command(path, output_dir, args.max_seconds, args.seed)
            returncode = execute(command, ROOT, output_dir / "launcher.log")
        else:
            command = top_cc_command(path, output_dir, args.max_seconds, args.seed)
            returncode = execute(command, TOPCC_ROOT, output_dir / "run.log")
        with lock:
            rows[key] = result_row(path, algorithm, output_dir)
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
