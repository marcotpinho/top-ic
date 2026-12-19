"""Manifest row contract shared by make_manifest.py (writer) and entrypoint.py (reader).

A row is plain data. The command line is rebuilt from it inside the container, so manifests carry no host paths.
Commands run with cwd = the image root and relative instance paths.
"""

from __future__ import annotations

import hashlib
import json

SOLVERS = ("topicc", "top_cc", "sisr_top")
BUDGET_TYPES = ("wall_seconds",)
RECORD_MODES = ("full", "minimal")
SEARCH_LIMIT_ITERATIONS = "1000000000"
REQUIRED_FIELDS = (
    "job_id", "campaign", "commit", "solver", "variant", "instance", "instance_id", "instance_sha256",
    "regime", "rd", "radius", "recurrence_bound", "seed", "flags", "budget_type", "budget_value",
)


def canonical(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def row_sha256(row: dict) -> str:
    return hashlib.sha256(canonical({k: v for k, v in row.items() if k != "row_sha256"})).hexdigest()


def job_id_for(row: dict) -> str:
    identity = {k: row[k] for k in REQUIRED_FIELDS if k not in ("job_id", "campaign")}
    if "record_mode" in row:
        identity["record_mode"] = row["record_mode"]
    return hashlib.sha256(canonical(identity)).hexdigest()[:20]


def validate_row(row: dict) -> None:
    missing = [name for name in REQUIRED_FIELDS if name not in row]
    if missing:
        raise ValueError(f"manifest row lacks fields: {missing}")
    if row["solver"] not in SOLVERS:
        raise ValueError(f"unknown solver {row['solver']!r}")
    if row["budget_type"] not in BUDGET_TYPES:
        raise ValueError(f"unsupported budget_type {row['budget_type']!r}")
    mode = row.get("record_mode", "full")
    if mode not in RECORD_MODES:
        raise ValueError(f"unsupported record_mode {mode!r}")
    if mode != "full" and row["solver"] != "topicc":
        raise ValueError(f"record_mode {mode!r} applies only to the topicc solver")
    if row["job_id"] != job_id_for(row):
        raise ValueError("job_id does not match the row identity")


def build_command(row: dict, output_dir: str, sisr_source_dir: str = "baselines/sisr-top/source") -> list[str]:
    """Return the solver command (argv) for a row; `output_dir` is passed through as given."""
    solver = row["solver"]
    seed = str(row["seed"])
    budget = repr(float(row["budget_value"]))
    flags = [str(value) for value in row["flags"]]
    if solver == "topicc":
        mode = row.get("record_mode", "full")
        command = [
            "python", "scripts/run_experiment.py", "--output-dir", output_dir, "--record-mode", mode,
            *(["--no-plots", "--compact-artifacts"] if mode == "full" else []), "--",
            "--instance", row["instance"], "--seed", seed, "--max-seconds", budget,
            "--max-evaluations", SEARCH_LIMIT_ITERATIONS, "--max-iterations", SEARCH_LIMIT_ITERATIONS,
            "--comm-range", repr(float(row["radius"])), "--recurrence-bound", row["recurrence_bound"],
        ]
    elif solver == "top_cc":
        command = [
            "python", "scripts/top_cc_baseline/run_top_cc.py", "--instance", row["instance"],
            "--output-dir", output_dir, "--max-seconds", budget, "--seed", seed,
            "--comm-range", repr(float(row["radius"])), "--no-plots", "--compact-artifacts",
        ]
    else:
        command = [
            "python", "scripts/run_sisr_top.py", "--instance", row["instance"], "--output-dir", output_dir,
            "--seed", seed, "--time-limit-seconds", budget, "--source-dir", sisr_source_dir,
            "--no-plots", "--compact-artifacts",
        ]
    return command + flags
