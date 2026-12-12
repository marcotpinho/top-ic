"""Campaign metric functions preserved from chao_campaign_analysis.py."""

import json
import math
from pathlib import Path

ROOT = Path.cwd()


def incumbent(run):
    if run.get("status") != "completed":
        return None
    result = run.get("result", {})
    variant = run["job"].get("variant", "")
    if run["job"].get("kind", "topicc") == "topicc":
        choices = [
            row
            for row in result.get("front", [])
            if row.get("feasible") and row.get("motion_budget_valid", True)
        ]
        best = result.get("best_feasible_incumbent")
        if best and best.get("feasible") and best.get("motion_budget_valid", True):
            choices.append(best)
        if not choices:
            return None
        return max(
            choices,
            key=lambda row: (
                float(row.get("reward", -math.inf)),
                -float(
                    row.get(
                        "mean_completion_time",
                        (row.get("objectives") or [0, math.inf])[1],
                    )
                ),
                -float(row.get("maximum_route_length", math.inf)),
            ),
        )
    if variant.startswith("SISR"):
        info = run.get("info", {})
        if info.get("validation", {}).get("verified"):
            return result
        return None
    choices = [
        row
        for row in result.get("solutions", [])
        if row.get("budget_valid") and row.get("constant_connected")
    ]
    if not choices and result.get("best_connected"):
        choices = [result["best_connected"]]
    if not choices:
        return None
    return max(
        choices,
        key=lambda row: (
            float(row.get("reward", -math.inf)),
            -float(row.get("mean_completion_time", math.inf)),
        ),
    )


def run_row(run):
    job, result = run["job"], run.get("result", {})
    chosen = incumbent(run)
    row = {
        "job_id": run["job_id"],
        "stage": run["stage"],
        "instance_id": job.get("instance_id"),
        "manifest_stages": run.get("manifest_stages", [run["stage"]]),
        "experiment": job.get("experiment"),
        "revision": job.get("revision"),
        "instance_sha256": job.get("instance_sha256"),
        "source_sha256": job.get("source_sha256"),
        "objective_mode": job.get("config", {}).get("objective_mode"),
        "config_json": json.dumps(
            job.get("config", {}), sort_keys=True, separators=(",", ":")
        ),
        "expected_config_json": json.dumps(
            job.get("expected_config", {}), sort_keys=True, separators=(",", ":")
        ),
        "family": run["inventory"].get("family"),
        "agents": run["inventory"].get("agents"),
        "tasks": run["inventory"].get("tasks"),
        "variant": job.get("variant"),
        "regime": job.get("regime"),
        "alpha": job.get("alpha"),
        "seed": job.get("seed"),
        "tc": job.get("tc"),
        "theta": "inf"
        if job.get("regime") == "Off"
        else (
            float(job["tc"]) / float(job["tref"])
            if job.get("tc") is not None and job.get("tref") not in (None, 0, "inf")
            else None
        ),
        "time_limit_seconds": job.get("time_limit_seconds"),
        "elapsed_seconds": result.get(
            "elapsed_seconds", run.get("info", {}).get("elapsed_seconds")
        ),
        "status": run["status"],
        "error": run.get("error"),
        "artifact_dir": str(run["path"]),
        "result_sha256": run.get("artifact_sha256"),
        "has_feasible": chosen is not None,
        "reward": None,
        "total_reward": None,
        "q": None,
        "peak_staleness": None,
        "tref": job.get("tref"),
        "a": None,
        "max_route_length": None,
        "ell": None,
        "mean_completion_time": None,
        "c": None,
        "first_feasible_seconds": None,
        "exact_evaluations": None,
        "iterations": None,
    }
    if not chosen:
        return row
    problem = result.get("problem", {})
    data = None
    instance_path = job.get("instance")
    if instance_path:
        path = Path(instance_path)
        if not path.is_absolute():
            path = ROOT / path
        if path.is_file():
            data = json.loads(path.read_text())
    tasks = (data or problem).get("tasks", [])
    total = sum(float(task["reward"]) for task in tasks)
    reward = float(chosen.get("reward", 0.0))
    lengths = chosen.get("route_lengths") or chosen.get("path_lengths") or []
    budgets = []
    for agent in (data or problem).get("agents", []):
        budgets.append(
            float(agent.get("distance_budget", agent.get("time_budget", 0.0)))
        )
    if not budgets:
        budgets = [float(value) for value in result.get("distance_budgets", [])]
    maximum_ratio = max(
        (length / budget for length, budget in zip(lengths, budgets) if budget > 0),
        default=None,
    )
    peak = chosen.get("peak_staleness")
    physical = chosen.get("physical_metrics") or {}
    if peak is None:
        peak = physical.get("peak_staleness")
    if peak is None:
        peak = chosen.get("delta")
    tref = job.get("tref")
    if tref is None:
        tref = job.get("config", {}).get("tref_seconds")
    mean_time = chosen.get("mean_completion_time")
    if mean_time is None:
        times = chosen.get("completion_times", [])
        mean_time = sum(times) / len(times) if times else None
    status_info = run.get("info", {})
    validation = status_info.get("validation", {})
    if run["job"].get("variant", "").startswith("SISR"):
        lengths = [
            float(route.get("Distance", 0.0)) for route in chosen.get("Routes", [])
        ]
        budgets = [
            float(route.get("Vehicle", {}).get("MaxDistance", 0.0))
            for route in chosen.get("Routes", [])
        ]
        total = float(validation.get("available_reward", total))
        reward = float(
            validation.get(
                "reward",
                sum(route.get("Score", 0) for route in chosen.get("Routes", [])),
            )
        )
        maximum_ratio = max(
            (length / budget for length, budget in zip(lengths, budgets) if budget > 0),
            default=None,
        )
        lengths = lengths
    row.update(
        reward=reward,
        total_reward=total,
        q=reward / total if total > 0 else None,
        peak_staleness=peak,
        a=peak / tref
        if peak is not None and tref and math.isfinite(float(tref))
        else None,
        max_route_length=max(lengths) if lengths else None,
        ell=maximum_ratio,
        mean_completion_time=mean_time,
        c=mean_time / tref
        if mean_time is not None and tref and math.isfinite(float(tref))
        else None,
        first_feasible_seconds=result.get("statistics", {})
        .get("first_feasible", {})
        .get("elapsed_seconds"),
        exact_evaluations=result.get("statistics", {}).get(
            "exact_evaluations", result.get("statistics", {}).get("evaluations")
        ),
        iterations=result.get("statistics", {}).get(
            "iterations", result.get("IterationsCompleted")
        ),
        routes=chosen.get("routes", chosen.get("Routes")),
    )
    return row


def event_rows(run, reference):
    result, job = run.get("result", {}), run["job"]
    variant = job.get("variant", "")
    points = []
    if variant.startswith("SISR"):
        for event_path in (run["path"] / "events.jsonl",):
            if event_path.is_file():
                for line in event_path.read_text().splitlines():
                    try:
                        event = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    elapsed = event.get("elapsed_seconds", event.get("time_seconds"))
                    reward = event.get("reward", event.get("objective"))
                    if elapsed is not None and reward is not None:
                        points.append((float(elapsed), float(reward)))
        if not points:
            val = run.get("info", {}).get("validation", {})
            if val.get("reward") is not None:
                points.append(
                    (
                        float(
                            result.get(
                                "ElapsedSeconds",
                                run.get("info", {}).get("elapsed_seconds", 0.0),
                            )
                        ),
                        float(val["reward"]),
                    )
                )
    elif str(job.get("variant", "")).startswith("TOPCC-"):
        history_key = (
            "archive_history" if variant == "TOPCC-native" else "anytime_history"
        )
        for history in result.get(history_key, []):
            if (
                history.get("elapsed_seconds") is not None
                and history.get("reward") is not None
            ):
                points.append(
                    (float(history["elapsed_seconds"]), float(history["reward"]))
                )
    else:
        stats = result.get("statistics", {})
        for history in stats.get("best_feasible_history", []):
            if (
                history.get("elapsed_seconds") is not None
                and history.get("reward") is not None
            ):
                points.append(
                    (float(history["elapsed_seconds"]), float(history["reward"]))
                )
    selected = incumbent(run)
    if selected:
        reward = float(selected.get("reward", 0))
        elapsed = result.get(
            "elapsed_seconds", run.get("info", {}).get("elapsed_seconds")
        )
        if elapsed is not None:
            points.append((float(elapsed), reward))
    points.sort()
    best = -math.inf
    clean = []
    for elapsed, reward in points:
        best = max(best, reward)
        clean.append((elapsed, best))
    return clean
