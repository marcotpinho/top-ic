"""Build reproducible E1–E6 and temporal summaries from campaign artifacts."""

import argparse
import csv
import hashlib
import json
import math
import sys
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
MANIFESTS = ROOT / "results/manifests"
STAGES = ("pilot", "wide", "baselines", "confirmatory", "extended", "controlled", "e4", "e6", "temporal")
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n")
    temporary.replace(path)


def write_csv(path, rows, columns=None):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if columns is None:
        columns = list(dict.fromkeys(key for row in rows for key in row))
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns, extrasaction="ignore", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def tabular(rows):
    return [{key: value for key, value in row.items() if key not in {"routes", "source_solution"}} for row in rows]


def has_stage(row, stage):
    return row.get("stage") == stage or stage in row.get("manifest_stages", [])


def stage_manifest_path(mode, label, stage):
    folder = MANIFESTS if mode == "real" else ROOT / "results/validation" / label / "manifests"
    if mode == "real" and stage == "pilot":
        return folder / "chao-pilot-jobs.json"
    return folder / f"chao-{stage}.json"


def ledgers(mode, label):
    folder = MANIFESTS if mode == "real" else ROOT / "results/validation" / label / "manifests"
    result = {}
    for path in (folder / "job-ledger.json",):
        if path.is_file():
            result.update(json.loads(path.read_text()).get("jobs", {}))
    return result


def raw_path(job, mode, label, ledger):
    from chao_campaign_jobs import output_path, stable_job_id

    job = dict(job)
    job["mode"] = mode
    job["validation_label"] = None if mode == "real" else label
    job_id = job.get("job_id") or stable_job_id(job)
    record = ledger.get(job_id, {})
    artifact = record.get("artifact_dir")
    if artifact:
        path = Path(artifact)
        if not path.is_absolute():
            path = ROOT / path
        return path, job_id, record
    return output_path(job), job_id, record


def inventory():
    path = MANIFESTS / "chao-inventory.csv"
    with path.open(newline="") as handle:
        return {row["id"]: row for row in csv.DictReader(handle)}


def load_runs(mode, label, stages):
    ledger = ledgers(mode, label)
    inv = inventory()
    runs, sources, by_job = [], [], {}
    for stage in stages:
        manifest_path = stage_manifest_path(mode, label, stage)
        if not manifest_path.is_file():
            continue
        sources.append({"path": str(manifest_path.relative_to(ROOT)), "sha256": sha256(manifest_path)})
        manifest = json.loads(manifest_path.read_text())
        for raw_job in manifest.get("jobs", []):
            job = dict(raw_job)
            path, job_id, ledger_row = raw_path(job, mode, label, ledger)
            result_path = path / "result.json"
            info_path = path / "run-info.json"
            validation_path = path / "validation.json"
            status = ledger_row.get("status", "missing")
            error = ledger_row.get("error")
            if validation_path.is_file():
                validation = json.loads(validation_path.read_text())
                if validation.get("status") != "passed" or validation.get("exit_code") != 0:
                    status, error = "failed_validation", validation.get("error") or validation.get("exit_code")
                elif status != "completed":
                    status = "artifacts_present_unledgered"
            elif status == "completed":
                status, error = "unvalidated_artifacts", "validation.json is missing"
            item = {"stage": stage, "job": job, "job_id": job_id, "path": path, "status": status, "error": error, "result_path": result_path}
            if result_path.is_file():
                try:
                    item["result"] = json.loads(result_path.read_text())
                    item["info"] = json.loads(info_path.read_text()) if info_path.is_file() else {}
                    item["artifact_sha256"] = sha256(result_path)
                    if status in {"missing", "planned", "running"}:
                        item["status"] = "artifacts_present_unledgered"
                except (OSError, json.JSONDecodeError) as exc:
                    item["status"], item["error"] = "invalid_artifact", str(exc)
            row = inv.get(job.get("instance_id"), {})
            item["inventory"] = row
            if job_id in by_job:
                by_job[job_id]["manifest_stages"].append(stage)
            else:
                item["manifest_stages"] = [stage]
                by_job[job_id] = item
                runs.append(item)
    return runs, sources


def incumbent(run):
    if run.get("status") != "completed":
        return None
    result = run.get("result", {})
    variant = run["job"].get("variant", "")
    if run["job"].get("kind", "topicc") == "topicc":
        choices = [row for row in result.get("front", []) if row.get("feasible") and row.get("motion_budget_valid", True)]
        best = result.get("best_feasible_incumbent")
        if best and best.get("feasible") and best.get("motion_budget_valid", True):
            choices.append(best)
        if not choices:
            return None
        return max(choices, key=lambda row: (float(row.get("reward", -math.inf)), -float(row.get("mean_completion_time", (row.get("objectives") or [0, math.inf])[1])), -float(row.get("maximum_route_length", math.inf))))
    if variant.startswith("SISR"):
        info = run.get("info", {})
        if info.get("validation", {}).get("verified"):
            return result
        return None
    choices = [row for row in result.get("solutions", []) if row.get("budget_valid") and row.get("constant_connected")]
    if not choices and result.get("best_connected"):
        choices = [result["best_connected"]]
    if not choices:
        return None
    return max(choices, key=lambda row: (float(row.get("reward", -math.inf)), -float(row.get("mean_completion_time", math.inf))))


def run_row(run):
    job, result = run["job"], run.get("result", {})
    chosen = incumbent(run)
    row = {
        "job_id": run["job_id"], "stage": run["stage"], "instance_id": job.get("instance_id"),
        "manifest_stages": run.get("manifest_stages", [run["stage"]]),
        "experiment": job.get("experiment"), "revision": job.get("revision"), "instance_sha256": job.get("instance_sha256"), "source_sha256": job.get("source_sha256"), "objective_mode": job.get("config", {}).get("objective_mode"), "config_json": json.dumps(job.get("config", {}), sort_keys=True, separators=(",", ":")), "expected_config_json": json.dumps(job.get("expected_config", {}), sort_keys=True, separators=(",", ":")),
        "family": run["inventory"].get("family"), "agents": run["inventory"].get("agents"), "tasks": run["inventory"].get("tasks"),
        "variant": job.get("variant"), "regime": job.get("regime"), "alpha": job.get("alpha"), "seed": job.get("seed"),
        "tc": job.get("tc"), "theta": "inf" if job.get("regime") == "Off" else (float(job["tc"]) / float(job["tref"]) if job.get("tc") is not None and job.get("tref") not in (None, 0, "inf") else None),
        "time_limit_seconds": job.get("time_limit_seconds"), "elapsed_seconds": result.get("elapsed_seconds", run.get("info", {}).get("elapsed_seconds")),
        "status": run["status"], "error": run.get("error"), "artifact_dir": str(run["path"]), "result_sha256": run.get("artifact_sha256"),
        "has_feasible": chosen is not None, "reward": None, "total_reward": None, "q": None, "peak_staleness": None,
        "tref": job.get("tref"), "a": None, "max_route_length": None, "ell": None, "mean_completion_time": None, "c": None,
        "first_feasible_seconds": None, "exact_evaluations": None, "iterations": None,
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
        budgets.append(float(agent.get("distance_budget", agent.get("time_budget", 0.0))))
    if not budgets:
        budgets = [float(value) for value in result.get("distance_budgets", [])]
    maximum_ratio = max((length / budget for length, budget in zip(lengths, budgets) if budget > 0), default=None)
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
        lengths = [float(route.get("Distance", 0.0)) for route in chosen.get("Routes", [])]
        budgets = [float(route.get("Vehicle", {}).get("MaxDistance", 0.0)) for route in chosen.get("Routes", [])]
        total = float(validation.get("available_reward", total))
        reward = float(validation.get("reward", sum(route.get("Score", 0) for route in chosen.get("Routes", []))))
        maximum_ratio = max((length / budget for length, budget in zip(lengths, budgets) if budget > 0), default=None)
        lengths = lengths
    row.update(
        reward=reward, total_reward=total, q=reward / total if total > 0 else None,
        peak_staleness=peak, a=peak / tref if peak is not None and tref and math.isfinite(float(tref)) else None,
        max_route_length=max(lengths) if lengths else None, ell=maximum_ratio, mean_completion_time=mean_time,
        c=mean_time / tref if mean_time is not None and tref and math.isfinite(float(tref)) else None,
        first_feasible_seconds=result.get("statistics", {}).get("first_feasible", {}).get("elapsed_seconds"),
        exact_evaluations=result.get("statistics", {}).get("exact_evaluations", result.get("statistics", {}).get("evaluations")),
        iterations=result.get("statistics", {}).get("iterations", result.get("IterationsCompleted")),
        routes=chosen.get("routes", chosen.get("Routes")),
    )
    return row


def points_for(run):
    result, job = run.get("result", {}), run["job"]
    if job.get("kind", "topicc") != "topicc":
        return []
    rows = []
    for solution in result.get("front", []):
        if not solution.get("feasible") or not solution.get("motion_budget_valid", True):
            continue
        derived = run_row({**run, "result": {**result, "best_feasible_incumbent": solution}})
        if derived["q"] is not None:
            rows.append({**derived, "routes": solution.get("routes"), "source_solution": solution})
    return rows


def hypervolume_reward_time(rows):
    points = [(1.0 - float(row["q"]), float(row["c"])) for row in rows if row.get("q") is not None and row.get("c") is not None and 0 <= 1 - float(row["q"]) <= 1 and float(row["c"]) >= 0]
    if not points:
        return 0.0
    scale = max(1.0, max(y for _, y in points) * 1.1)
    ref_y = scale
    points = sorted((x, y) for x, y in points if y < ref_y)
    area, x_previous, best_y = 0.0, 0.0, ref_y
    for x, y in points:
        best_y = min(best_y, y)
        area += max(0.0, x - x_previous) * max(0.0, ref_y - best_y)
        x_previous = x
    area += max(0.0, 1.0 - x_previous) * max(0.0, ref_y - best_y)
    return area / ref_y


def pair_key(row):
    return (row.get("instance_id"), row.get("seed"))


def write_e1(rows, out, runs):
    valid = [row for row in rows if row.get("has_feasible")]
    write_csv(out / "instance_results.csv", tabular(rows))
    extended = []
    run_by_id = {run["job_id"]: run for run in runs}
    for row in rows:
        if not has_stage(row, "extended"):
            continue
        run = run_by_id.get(row["job_id"])
        if run:
            for elapsed, reward in event_rows(run, None):
                extended.append({"job_id": row["job_id"], "instance_id": row.get("instance_id"), "regime": row.get("regime"), "alpha": row.get("alpha"), "seed": row.get("seed"), "elapsed_seconds": elapsed, "best_reward": reward, "best_q": reward / row["total_reward"] if row.get("total_reward") else None})
    write_csv(out / "extended_checkpoints.csv", extended)
    primary = [row for row in valid if has_stage(row, "wide")]
    if not primary:
        primary = [row for row in valid if has_stage(row, "pilot")]
    points = [row for row in primary if row.get("q") is not None]
    fig, ax = plt.subplots(figsize=(7.0, 4.5))
    regimes = ["C0", "C1", "C2", "C3", "Off"]
    theta_positions = {"C0": 0.0, "C1": 0.10, "C2": 0.25, "C3": 0.50, "Off": 0.62}
    x_positions = [theta_positions[name] for name in regimes]
    for row in points:
        if row.get("regime") in regimes:
            jitter = (int(hashlib.sha256(str(row.get("instance_id")).encode()).hexdigest()[:4], 16) % 100 - 50) / 4000
            ax.scatter(theta_positions[row["regime"]] + jitter, row["q"], color="#0072B2", alpha=0.55, s=20)
    summary = []
    for index, regime in enumerate(regimes):
        values = [row["q"] for row in points if row.get("regime") == regime]
        if values:
            median = float(np.median(values))
            lo, hi = np.percentile(values, [25, 75])
            ax.errorbar(x_positions[index], median, yerr=[[median - lo], [hi - median]], fmt="s", color="#D55E00", capsize=4)
            summary.append({"regime": regime, "count": len(values), "median_q": median, "q25": float(lo), "q75": float(hi)})
        else:
            summary.append({"regime": regime, "count": 0, "median_q": None, "q25": None, "q75": None})
    ax.set_xticks(x_positions, ["0", "0.10", "0.25", "0.50", "Off"])
    ax.set(xlabel="Communication ratio θ = Tc/Tref", ylabel="Normalized reward q", title="Reward by communication regime")
    ax.grid(alpha=0.25)
    fig.tight_layout()
    fig.savefig(out / "normalized_reward_vs_tc.pdf")
    plt.close(fig)
    groups = defaultdict(dict)
    recovery_basis = [row for row in rows if has_stage(row, "wide")]
    if not recovery_basis:
        recovery_basis = [row for row in rows if has_stage(row, "pilot")]
    for row in recovery_basis:
        if row.get("regime") in regimes and row.get("variant") == "TOPICC-full":
            groups[(row.get("instance_id"), row.get("seed"))][row["regime"]] = row
    recovery, missing = [], 0
    for (instance_id, seed), values in groups.items():
        c0, off = values.get("C0"), values.get("Off")
        if not c0 or not c0.get("has_feasible") or not off or not off.get("has_feasible"):
            missing += 1
            reason = "C0_or_Off_missing_or_no_feasible_incumbent"
            base = c0.get("reward") if c0 and c0.get("has_feasible") else None
            denominator = None
        else:
            base = c0["reward"]
            denominator = off["reward"] - base
            reason = None
        for regime in regimes:
            row = values.get(regime)
            if reason:
                recovery.append({"instance_id": instance_id, "seed": seed, "regime": regime, "gain_numerator": None, "gain_denominator": None, "G": None, "reason": reason})
            elif not row or not row.get("has_feasible"):
                recovery.append({"instance_id": instance_id, "seed": seed, "regime": regime, "gain_numerator": None, "gain_denominator": denominator, "G": None, "reason": "regime_missing_or_no_feasible_incumbent"})
            elif denominator <= 0:
                recovery.append({"instance_id": instance_id, "seed": seed, "regime": regime, "gain_numerator": row["reward"] - base, "gain_denominator": denominator, "G": None, "reason": "nonpositive_off_minus_c0"})
            else:
                recovery.append({"instance_id": instance_id, "seed": seed, "regime": regime, "gain_numerator": row["reward"] - base, "gain_denominator": denominator, "G": (row["reward"] - base) / denominator, "reason": None})
    write_csv(out / "reward_recovery.csv", recovery)
    g_rows = [row for row in recovery if row.get("G") is not None]
    atomic_json(out / "recovery_coverage.json", {"eligible_instance_seed_pairs": len(groups), "defined_G_count": len(g_rows), "total_G_slots": len(recovery), "coverage": len(g_rows) / len(recovery) if recovery else None, "nonpositive_denominator_count": sum(row.get("reason") == "nonpositive_off_minus_c0" for row in recovery), "missing_regime_or_feasible_count": sum(row.get("reason") == "regime_missing_or_no_feasible_incumbent" for row in recovery), "missing_C0_or_Off_count": missing, "G_values_preserved_outside_unit_interval": sum(row.get("G") is not None and not 0 <= row["G"] <= 1 for row in g_rows)})
    fig, ax = plt.subplots(figsize=(7.0, 4.5))
    for regime in regimes:
        values = [row["G"] for row in g_rows if row["regime"] == regime]
        if values:
            ax.scatter([regime] * len(values), values, s=18, alpha=0.6)
            ax.plot(regime, np.median(values), "s", color="#D55E00")
    ax.axhline(0, color="0.5", linewidth=0.8)
    ax.axhline(1, color="0.5", linewidth=0.8, linestyle="--")
    ax.set(xlabel="Communication regime", ylabel="Reward recovery G", title="Heuristic reward recovery (unclipped)")
    ax.grid(alpha=0.25)
    fig.tight_layout()
    fig.savefig(out / "reward_recovery_vs_tc.pdf")
    plt.close(fig)
    inventory_groups = defaultdict(lambda: defaultdict(list))
    stratified_basis = [row for row in valid if has_stage(row, "wide")]
    if not stratified_basis:
        stratified_basis = [row for row in valid if has_stage(row, "pilot")]
    for row in stratified_basis:
        if row.get("regime") in {"C0", "Off"} and row.get("q") is not None:
            inventory_groups[(row.get("family"), row.get("agents"))][row["regime"]].append(row["q"])
    stratified = []
    for (family, agents), values in sorted(inventory_groups.items(), key=lambda item: str(item[0])):
        stratified.append({"family": family, "agents": agents, "C0_n": len(values["C0"]), "C0_median_q": float(np.median(values["C0"])) if values["C0"] else None, "Off_n": len(values["Off"]), "Off_median_q": float(np.median(values["Off"])) if values["Off"] else None})
    write_csv(out / "stratified_reward.csv", stratified)
    fig, ax = plt.subplots(figsize=(7.0, 4.5))
    labels = [f"family {row['family']} / M={row['agents']}" for row in stratified]
    positions = np.arange(len(stratified))
    width = 0.36
    for offset, regime, color in ((-width / 2, "C0", "#0072B2"), (width / 2, "Off", "#D55E00")):
        medians = [row.get(f"{regime}_median_q") for row in stratified]
        ax.bar(positions + offset, [value if value is not None else 0 for value in medians], width, label=regime, color=color)
        for index, (value, row) in enumerate(zip(medians, stratified)):
            if value is not None:
                ax.text(index + offset, value, f"n={row[f'{regime}_n']}", ha="center", va="bottom", fontsize=7)
    ax.set_xticks(positions, labels, rotation=20, ha="right")
    ax.set(ylabel="Median normalized reward q", title="C0 and Off by Chao family and team size")
    ax.grid(axis="y", alpha=0.25)
    if stratified:
        ax.legend()
    fig.tight_layout()
    fig.savefig(out / "stratified_reward.pdf")
    plt.close(fig)
    write_csv(out / "regime_summary.csv", summary)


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
                points.append((float(result.get("ElapsedSeconds", run.get("info", {}).get("elapsed_seconds", 0.0))), float(val["reward"])))
    elif str(job.get("variant", "")).startswith("TOPCC-"):
        for history in result.get("anytime_history", []):
            if history.get("elapsed_seconds") is not None and history.get("reward") is not None:
                points.append((float(history["elapsed_seconds"]), float(history["reward"])))
    else:
        stats = result.get("statistics", {})
        for history in stats.get("best_feasible_history", []):
            if history.get("elapsed_seconds") is not None and history.get("reward") is not None:
                points.append((float(history["elapsed_seconds"]), float(history["reward"])))
    selected = incumbent(run)
    if selected:
        reward = float(selected.get("reward", 0))
        elapsed = result.get("elapsed_seconds", run.get("info", {}).get("elapsed_seconds"))
        if elapsed is not None:
            points.append((float(elapsed), reward))
    points.sort()
    best = -math.inf
    clean = []
    for elapsed, reward in points:
        best = max(best, reward)
        clean.append((elapsed, best))
    return clean


def evaluation_rows(run):
    history = run.get("result", {}).get("statistics", {}).get("evaluation_history", [])
    values = []
    best = -math.inf
    for event in history:
        if event.get("within_runtime_limit") is False or event.get("exact_evaluations") is None:
            continue
        reward = event.get("archive_best_reward")
        if reward is None:
            continue
        best = max(best, float(reward))
        values.append((int(event["exact_evaluations"]), best, event.get("elapsed_seconds")))
    return values


def threshold_time(points, reference, fraction):
    if reference is None or reference <= 0:
        return None
    target = fraction * reference
    return next((time for time, reward in points if reward >= target), None)


def write_e2(rows, runs, out):
    sisr = defaultdict(list)
    icc = defaultdict(list)
    primary_stages = {"wide", "extended", "baselines", "confirmatory", "controlled"}
    for row in rows:
        if row.get("seed") != 42:
            continue
        if has_stage(row, "temporal") or row.get("variant") not in {"SISR-TOP", "TOPICC-full"}:
            continue
        if has_stage(row, "pilot") and any(candidate.get("instance_id") == row.get("instance_id") and candidate.get("seed") == 42 and any(has_stage(candidate, stage) for stage in primary_stages) and candidate.get("variant", "").startswith("SISR") for candidate in rows):
            continue
        if has_stage(row, "pilot") and any(candidate.get("instance_id") == row.get("instance_id") and candidate.get("seed") == 42 and any(has_stage(candidate, stage) for stage in primary_stages) and candidate.get("regime") == "Off" and candidate.get("variant") == "TOPICC-full" for candidate in rows):
            continue
        if str(row.get("variant", "")).startswith("SISR"):
            sisr[row.get("instance_id")].append(row)
        elif row.get("regime") == "Off" and row.get("variant") == "TOPICC-full" and any(has_stage(row, stage) for stage in {"wide", "extended", "pilot"}):
            icc[row.get("instance_id")].append(row)
    result_rows, curves = [], []
    run_by_id = {run["job_id"]: run for run in runs}
    for instance_id in sorted(set(sisr) | set(icc)):
        ref_candidates = [row for row in sisr.get(instance_id, []) if row.get("has_feasible") and row.get("time_limit_seconds") == 600]
        reference_row = max(ref_candidates, key=lambda row: row.get("reward", -math.inf), default=None)
        if reference_row is None:
            available_sisr = [row for row in sisr.get(instance_id, []) if row.get("has_feasible") and row.get("reward") is not None]
            reference_row = max(available_sisr, key=lambda row: row.get("reward", -math.inf), default=None)
        reference = reference_row.get("reward") if reference_row else None
        groups = [*sisr.get(instance_id, []), *icc.get(instance_id, [])]
        for row in groups:
            run = run_by_id[row["job_id"]]
            points = event_rows(run, reference)
            for time, reward in points:
                curves.append({"instance_id": instance_id, "variant": row["variant"], "curve_variant": f"{row['variant']} ({row.get('time_limit_seconds')}s)", "time_limit_seconds": row.get("time_limit_seconds"), "seed": row["seed"], "elapsed_seconds": time, "best_reward": reward, "reference_reward": reference, "reference_kind": "SISR_600s_seed42" if reference_row and reference_row.get("time_limit_seconds") == 600 else "SISR_available_fallback" if reference_row else "unavailable"})
            denominator = reference
            result_rows.append({"instance_id": instance_id, "family": row.get("family"), "agents": row.get("agents"), "variant": row["variant"], "regime": row.get("regime"), "alpha": row.get("alpha"), "seed": row["seed"], "status": row["status"], "time_limit_seconds": row.get("time_limit_seconds"), "elapsed_seconds": row.get("elapsed_seconds"), "reward": row["reward"], "reference_reward": reference, "reference_job_id": reference_row.get("job_id") if reference_row else None, "relative_reward_pct": 100 * row["reward"] / denominator if row.get("reward") is not None and denominator and denominator > 0 else None, "gap_pct": 100 * (denominator - row["reward"]) / denominator if row.get("reward") is not None and denominator and denominator > 0 else None, "distance_max": row.get("max_route_length"), "ell": row.get("ell"), "budget_valid": row.get("has_feasible"), "reference_kind": "SISR_600s_seed42" if reference_row and reference_row.get("time_limit_seconds") == 600 else "SISR_available_fallback" if reference_row else "unavailable", "t90_seconds": threshold_time(points, reference, 0.90), "t95_seconds": threshold_time(points, reference, 0.95), "t99_seconds": threshold_time(points, reference, 0.99), "anytime_available": bool(points)})
    write_csv(out / "instance_results.csv", result_rows)
    write_csv(out / "anytime_points.csv", curves)
    method_summary = []
    for variant, family, agents, time_limit in sorted({(row["variant"], row.get("family"), row.get("agents"), row.get("time_limit_seconds")) for row in result_rows}, key=str):
        group = [row for row in result_rows if row["variant"] == variant and row.get("family") == family and row.get("agents") == agents and row.get("time_limit_seconds") == time_limit]
        gaps = [row["gap_pct"] for row in group if row.get("gap_pct") is not None]
        method_summary.append({"variant": variant, "family": family, "agents": agents, "time_limit_seconds": time_limit, "jobs": len(group), "valid_pairs": len(gaps), "median_gap_pct": float(np.median(gaps)) if gaps else None, "median_relative_reward_pct": float(np.median([row["relative_reward_pct"] for row in group if row.get("relative_reward_pct") is not None])) if any(row.get("relative_reward_pct") is not None for row in group) else None, "median_t90_seconds": float(np.median([row["t90_seconds"] for row in group if row.get("t90_seconds") is not None])) if any(row.get("t90_seconds") is not None for row in group) else None, "median_t95_seconds": float(np.median([row["t95_seconds"] for row in group if row.get("t95_seconds") is not None])) if any(row.get("t95_seconds") is not None for row in group) else None, "median_t99_seconds": float(np.median([row["t99_seconds"] for row in group if row.get("t99_seconds") is not None])) if any(row.get("t99_seconds") is not None for row in group) else None, "fixed_reference_600s_pairs": sum(row.get("reference_kind") == "SISR_600s_seed42" for row in group), "fallback_reference_pairs": sum(row.get("reference_kind") == "SISR_available_fallback" for row in group)})
    write_csv(out / "summary.csv", method_summary)
    fig, ax = plt.subplots(figsize=(7.0, 4.5))
    for variant in sorted({row["curve_variant"] for row in curves}):
        group = defaultdict(list)
        for point in curves:
            if point["curve_variant"] == variant and point.get("reference_reward") and point["reference_reward"] > 0:
                group[point["elapsed_seconds"]].append(100 * point["best_reward"] / point["reference_reward"])
        times = sorted(group)
        if times:
            med = [np.median(group[t]) for t in times]
            q1 = [np.percentile(group[t], 25) for t in times]
            q3 = [np.percentile(group[t], 75) for t in times]
            ax.plot(times, med, label=variant)
            ax.fill_between(times, q1, q3, alpha=0.15)
    ax.set_xscale("log")
    ax.set(xlabel="Elapsed wall time (s)", ylabel="Reward / fixed reference (%)", title="E2 anytime reward")
    ax.grid(alpha=0.25)
    if ax.lines or ax.collections:
        ax.legend()
    fig.tight_layout()
    fig.savefig(out / "anytime_reward.pdf")
    plt.close(fig)


def write_e3(rows, runs, out):
    by_key = defaultdict(dict)
    for row in rows:
        if row.get("regime") in {"C0", "TOPCC-native", "TOPCC-matched", "TOPCC-matched-reward-only"}:
            by_key[pair_key(row)][row.get("variant") + ":" + str(row.get("regime"))] = row
    pairs, summary = [], []
    for key, variants in sorted(by_key.items(), key=lambda item: str(item[0])):
        topicc = variants.get("TOPICC-full:C0") or variants.get("TOPICC-route-only:C0") or variants.get("TOPICC-route-only:Off")
        for name in ("TOPCC-native", "TOPCC-matched"):
            baseline = next((row for key_name, row in variants.items() if key_name.startswith(name + ":")), None)
            if not topicc and not baseline:
                continue
            if not topicc or not baseline:
                continue
            qdiff = topicc["q"] - baseline["q"] if topicc.get("has_feasible") and baseline.get("has_feasible") else None
            pairs.append({"instance_id": key[0], "seed": key[1], "variant": name, "topicc_variant": topicc["variant"], "topicc_status": topicc["status"], "baseline_status": baseline["status"], "topicc_reward": topicc["reward"], "baseline_reward": baseline["reward"], "topicc_q": topicc["q"], "baseline_q": baseline["q"], "reward_difference": topicc["reward"] - baseline["reward"] if qdiff is not None else None, "relative_gain_pct": 100 * qdiff / baseline["q"] if qdiff is not None and baseline["q"] > 0 else None, "tie": qdiff == 0 if qdiff is not None else None, "topicc_ell": topicc.get("ell"), "baseline_ell": baseline.get("ell"), "topicc_c": topicc.get("c"), "baseline_c": baseline.get("c"), "paired": qdiff is not None, "missing_reason": None if qdiff is not None else "one_or_both_jobs_have_no_validated_feasible_incumbent"})
    for method in ("TOPCC-native", "TOPCC-matched"):
        group = [row for row in pairs if row["variant"] == method]
        paired_rows = [row for row in group if row["paired"]]
        wins = sum(row["reward_difference"] > 0 for row in paired_rows)
        ties = sum(row["reward_difference"] == 0 for row in paired_rows)
        summary.append({"variant": method, "planned_pairs": len(group), "available_pairs": sum(row["paired"] for row in group), "missing_pairs": sum(not row["paired"] for row in group), "topicc_wins": wins, "ties": ties, "topicc_losses": len([row for row in group if row["paired"]]) - wins - ties, "mean_reward_difference": float(np.mean([row["reward_difference"] for row in group if row["paired"]])) if any(row["paired"] for row in group) else None, "median_relative_gain_pct": float(np.median([row["relative_gain_pct"] for row in group if row["relative_gain_pct"] is not None])) if any(row["relative_gain_pct"] is not None for row in group) else None})
    write_csv(out / "paired_results.csv", pairs)
    write_csv(out / "summary.csv", summary)
    fig, ax = plt.subplots(figsize=(5.2, 5.2))
    for method, marker in (("TOPCC-native", "o"), ("TOPCC-matched", "s")):
        group = [row for row in pairs if row["variant"] == method]
        group = [row for row in group if row.get("paired")]
        ax.scatter([row["baseline_q"] for row in group], [row["topicc_q"] for row in group], label=method, marker=marker, alpha=0.7)
    ax.plot([0, 1], [0, 1], linestyle="--", color="0.4")
    ax.set(xlabel="TOP-CC normalized reward", ylabel="TOP-ICC normalized reward", title="Paired reward comparison")
    ax.set_xlim(0, 1.02)
    ax.set_ylim(0, 1.02)
    ax.grid(alpha=0.25)
    if pairs:
        ax.legend()
    fig.tight_layout()
    fig.savefig(out / "paired_reward.pdf")
    plt.close(fig)
    controlled = []
    controlled_runs = defaultdict(dict)
    for row in rows:
        if not has_stage(row, "controlled"):
            continue
        if "reward" in str(row.get("variant", "")).lower() or row.get("variant") == "TOPCC-matched-reward-only":
            controlled_runs[pair_key(row)][row.get("variant")] = row
    for key, variants in controlled_runs.items():
        route = next((row for name, row in variants.items() if str(name).startswith("TOPICC-route-only")), None)
        matched = variants.get("TOPCC-matched-reward-only")
        full = next((row for name, row in variants.items() if str(name).startswith("TOPICC-full")), None)
        for topicc, label in ((route, "route_only"), (full, "full")):
            if topicc is None or matched is None:
                continue
            paired = topicc.get("has_feasible") and matched.get("has_feasible")
            controlled.append({"instance_id": key[0], "seed": key[1], "topicc_control": label, "topicc_variant": topicc.get("variant"), "topicc_status": topicc.get("status"), "topcc_status": matched.get("status"), "topicc_reward": topicc.get("reward"), "topcc_reward": matched.get("reward"), "reward_difference": topicc["reward"] - matched["reward"] if paired else None, "paired": bool(paired), "missing_reason": None if paired else "one_or_both_jobs_have_no_validated_feasible_incumbent"})
    write_csv(out / "controlled_reward_only_pairs.csv", controlled)
    topicc_control = {pair_key(row): row for row in rows if row.get("variant") == "TOPICC-full" and row.get("regime") == "C0" and row.get("status") == "completed" and row.get("has_feasible") and (has_stage(row, "wide") or has_stage(row, "confirmatory"))}
    topcc_jobs = defaultdict(dict)
    run_by_id = {run["job_id"]: run for run in runs}
    for row in rows:
        variant = row.get("variant")
        if variant in {"TOPCC-native", "TOPCC-matched"} and row.get("status") == "completed" and row.get("has_feasible") and (has_stage(row, "baselines") or has_stage(row, "confirmatory")):
            topcc_jobs[variant][pair_key(row)] = row
    common_keys = {variant: set(topicc_control) & set(topcc_jobs[variant]) for variant in ("TOPCC-native", "TOPCC-matched")}
    paired_keys = set.union(*common_keys.values()) if common_keys else set()
    anytime_runs = {"TOPICC-full-C0": [row for key, row in topicc_control.items() if key in paired_keys]}
    anytime_runs.update({variant: [row for key, row in jobs.items() if key in common_keys[variant]] for variant, jobs in topcc_jobs.items() if variant in common_keys})
    anytime_rows, anytime_curves = [], defaultdict(list)
    for method, method_rows in anytime_runs.items():
        for row in method_rows:
            run = run_by_id.get(row["job_id"])
            total = row.get("total_reward")
            if not run or not total or total <= 0:
                continue
            events = event_rows(run, None)
            curve = []
            for elapsed, reward in events:
                point = {"job_id": row["job_id"], "instance_id": row.get("instance_id"), "seed": row.get("seed"), "method": method, "elapsed_seconds": elapsed, "best_reward": reward, "total_reward": total, "best_q": reward / total}
                anytime_rows.append(point)
                curve.append((elapsed, reward / total))
            if curve:
                anytime_curves[method].append(curve)
    write_csv(out / "anytime_points.csv", anytime_rows)
    fig, ax = plt.subplots(figsize=(7.0, 4.5))
    all_times = [time for curves in anytime_curves.values() for curve in curves for time, _ in curve if time > 0]
    if all_times:
        grid = np.geomspace(min(all_times), max(all_times), 80) if min(all_times) < max(all_times) else np.asarray([min(all_times)])
        for method, curves in sorted(anytime_curves.items()):
            values = []
            for curve in curves:
                curve.sort()
                times = np.asarray([item[0] for item in curve])
                rewards = np.asarray([item[1] for item in curve])
                indices = np.searchsorted(times, grid, side="right") - 1
                values.append(np.asarray([rewards[index] if index >= 0 else np.nan for index in indices]))
            matrix = np.asarray(values)
            median = np.full(len(grid), np.nan)
            q1, q3 = np.full(len(grid), np.nan), np.full(len(grid), np.nan)
            for index in range(len(grid)):
                observed = matrix[:, index][np.isfinite(matrix[:, index])]
                if len(observed):
                    median[index] = np.median(observed)
                    q1[index], q3[index] = np.percentile(observed, [25, 75])
            valid = np.isfinite(median)
            ax.plot(grid[valid], median[valid], label=method)
            ax.fill_between(grid[valid], q1[valid], q3[valid], alpha=0.15)
    ax.set_xscale("log")
    ax.set(xlabel="Elapsed wall time (s)", ylabel="Best normalized reward q", title="E3 anytime reward on paired instances")
    ax.grid(alpha=0.25)
    if anytime_curves:
        ax.legend()
    fig.tight_layout()
    fig.savefig(out / "anytime_reward.pdf")
    plt.close(fig)
    hv_rows = []
    allowed = {"TOPICC-full", "TOPCC-native", "TOPCC-matched", "TOPCC-matched-reward-only"}
    for run in runs:
        job = run["job"]
        variant = job.get("variant")
        if variant not in allowed or run.get("status") != "completed":
            continue
        if variant == "TOPICC-full" and job.get("regime") != "C0":
            continue
        if variant.startswith("TOPCC") and not any(has_stage(run, stage) for stage in {"baselines", "confirmatory", "controlled"}):
            continue
        points = e3_hv_points(run)
        hv = hypervolume_min([(1.0 - point["q"], point["ell"]) for point in points], (1.0, 1.0))
        hv_rows.append({"instance_id": job.get("instance_id"), "seed": job.get("seed"), "variant": variant, "projection": "(1-q, ell), minimization reference=(1,1)", "hypervolume": hv, "archive_points": len(points), "objective_policy": "native archive projected to common metrics; not evidence of equal objectives"})
    write_csv(out / "projected_hypervolume.csv", hv_rows)


def e3_hv_points(run):
    result, job = run.get("result", {}), run["job"]
    if job.get("variant") == "TOPICC-full":
        return [point for point in points_for(run) if point.get("ell") is not None]
    instance = Path(job["instance"])
    if not instance.is_absolute():
        instance = ROOT / instance
    problem = json.loads(instance.read_text())
    total = sum(float(task["reward"]) for task in problem["tasks"])
    budgets = [float(agent.get("distance_budget", agent.get("time_budget", 0))) for agent in problem["agents"]]
    points = []
    for solution in result.get("solutions", []):
        if not solution.get("budget_valid") or not solution.get("constant_connected"):
            continue
        physical = solution.get("kinematic_solution", {})
        if job.get("variant", "").startswith("TOPCC-matched") and not physical.get("feasible"):
            continue
        reward = float(physical.get("reward", solution.get("reward", 0)))
        lengths = physical.get("route_lengths") or solution.get("path_lengths", [])
        ell = max((length / budget for length, budget in zip(lengths, budgets) if budget > 0), default=None)
        if total > 0 and ell is not None:
            points.append({"q": reward / total, "ell": ell})
    return points


def hypervolume_min(points, reference):
    points = [(x, y) for x, y in points if x <= reference[0] and y <= reference[1]]
    if not points:
        return 0.0
    xs = sorted({x for x, _ in points} | {reference[0]})
    area = 0.0
    for left, right in zip(xs, xs[1:]):
        best_y = min((y for x, y in points if x <= left), default=reference[1])
        area += (right - left) * max(0.0, reference[1] - best_y)
    return area


def contact_sweeps(solution, recurrence_bound):
    from src.entities.evaluation.ContactRecord import ContactRecord
    from src.core.evaluation.communication import sweep

    communication = solution.get("communication") or {}
    routes = solution.get("routes") or []
    trajectories = solution.get("trajectories") or []
    if not communication.get("contacts") or not trajectories:
        return None
    records = []
    for contact in communication["contacts"]:
        agents = tuple(contact["agents"])
        raw = tuple(tuple(map(float, row)) for row in contact.get("raw", []))
        effective = tuple(tuple(map(float, row)) for row in contact.get("effective", contact.get("raw", [])))
        records.append(ContactRecord(agents, raw, effective))
    horizon = max(float(row.get("completion_time", 0)) for row in trajectories)
    policies = {}
    for policy in ("direct", "simultaneous", "full"):
        value = sweep(len(trajectories), horizon, records, recurrence_bound, relay_policy=policy)
        policies[policy] = value
    return policies


def relay_evidence(policies):
    full = policies["full"]
    n = len(full.pair_peaks)
    used_pairs, temporal_pairs = [], []
    for receiver in range(n):
        for source in range(n):
            if receiver == source:
                continue
            direct_peak = policies["direct"].pair_peaks[receiver][source]
            simultaneous_peak = policies["simultaneous"].pair_peaks[receiver][source]
            full_peak = full.pair_peaks[receiver][source]
            if direct_peak - full_peak > 1e-9:
                used_pairs.append((source, receiver, direct_peak, full_peak))
            if simultaneous_peak - full_peak > 1e-9:
                temporal_pairs.append((source, receiver, direct_peak, full_peak))
    indirect = 0
    max_hops = 0
    previous = np.zeros((n, n))
    for checkpoint in full.checkpoints:
        current = np.asarray(checkpoint.clock)
        edges = {tuple(sorted(edge)) for edge in checkpoint.active_edges}
        for receiver in range(n):
            for source in range(n):
                if receiver == source or current[receiver, source] <= previous[receiver, source] + 1e-12:
                    continue
                if tuple(sorted((receiver, source))) not in edges:
                    indirect += 1
                    distances = {receiver: 0}
                    queue = [receiver]
                    while queue:
                        node = queue.pop(0)
                        for first, second in edges:
                            other = second if first == node else first if second == node else None
                            if other is not None and other not in distances:
                                distances[other] = distances[node] + 1
                                queue.append(other)
                    max_hops = max(max_hops, distances.get(source, 1))
        previous = current
    return {"dependent_directed_pairs": len(used_pairs), "dependent_pairs": used_pairs, "temporal_dependent_directed_pairs": len(temporal_pairs), "indirect_clock_updates": indirect, "maximum_contact_graph_hops": max_hops}


def write_e4(runs, rows, out):
    offline, optimized = [], []
    for run in runs:
        job = run["job"]
        if job.get("stage") == "e4" or job.get("experiment") == "E4" or has_stage(run, "e4"):
            row = next((item for item in rows if item["job_id"] == run["job_id"]), None)
            if row:
                optimized.append({key: value for key, value in {**row, "policy": job.get("relay_policy") or job.get("config", {}).get("relay_policy")}.items() if key != "routes"})
    sources = [run for run in runs if has_stage(run, "confirmatory") and run["job"].get("kind", "topicc") == "topicc" and run["job"].get("variant") == "TOPICC-full" and run["job"].get("regime") == "C2"]
    sample_ids = {run["job"].get("instance_id") for run in sources if int(run.get("inventory", {}).get("agents") or 0) >= 3}
    for run in sources:
        if run.get("result") is None or run["job"].get("instance_id") not in sample_ids:
            continue
        job, result = run["job"], run["result"]
        config = result.get("config", {})
        tc = config.get("recurrence_bound", job.get("tc"))
        if tc in ("inf", "infinity", None):
            continue
        tc = float(tc)
        for solution_index, solution in enumerate(result.get("front", [])):
            if not solution.get("feasible") or not solution.get("trajectories"):
                continue
            policies = contact_sweeps(solution, tc)
            if not policies:
                continue
            evidence = relay_evidence(policies)
            for policy, value in policies.items():
                offline.append({"instance_id": job.get("instance_id"), "agents": run.get("inventory", {}).get("agents"), "seed": job.get("seed"), "source_regime": job.get("regime"), "source_job_id": run["job_id"], "source_solution_index": solution_index, "source_solution_reward": solution.get("reward"), "policy": policy, "Amax": value.peak_staleness, "Tc": tc, "viable": value.peak_staleness <= tc + 1e-9, "directed_pairs_dependent_on_full_relay": evidence["dependent_directed_pairs"], "directed_pairs_dependent_on_temporal_relay": evidence["temporal_dependent_directed_pairs"], "indirect_clock_updates_full": evidence["indirect_clock_updates"], "max_contact_graph_hops_full": evidence["maximum_contact_graph_hops"], "mean_age_excess_integral": value.integrated_excess})
    write_csv(out / "offline_relay_revaluation.csv", offline)
    write_csv(out / "relay_reoptimization.csv", optimized)
    stats = []
    grouped = defaultdict(list)
    for row in offline:
        grouped[(row["instance_id"], row["policy"])].append(row)
    for (instance_id, policy), values in grouped.items():
        stats.append({"instance_id": instance_id, "policy": policy, "trajectories": len(values), "median_Amax": float(np.median([row["Amax"] for row in values])), "relay_updates_full": sum(row["indirect_clock_updates_full"] for row in values), "dependent_trajectory_count": sum(row["directed_pairs_dependent_on_full_relay"] > 0 for row in values), "temporal_dependent_trajectory_count": sum(row["directed_pairs_dependent_on_temporal_relay"] > 0 for row in values), "denominator": len(values), "viable_count": sum(row["viable"] for row in values), "viable_rate": sum(row["viable"] for row in values) / len(values)})
    write_csv(out / "relay_statistics.csv", stats)
    by_agents = defaultdict(list)
    for row in offline:
        by_agents[(row.get("agents"), row["policy"])].append(row)
    by_candidate = defaultdict(dict)
    for row in offline:
        key = (row["instance_id"], row["source_job_id"], row["source_solution_index"])
        by_candidate[key][row["policy"]] = row
    dependent = []
    for key, values in by_candidate.items():
        full = values.get("full")
        if not full or not full["viable"]:
            continue
        for policy in ("direct", "simultaneous"):
            comparison = values.get(policy)
            if comparison:
                dependent.append({"instance_id": key[0], "agents": full.get("agents"), "source_job_id": key[1], "source_solution_index": key[2], "source_solution_reward": full["source_solution_reward"], "policy": policy, "denominator_full_viable": True, "infeasible_without_policy": not comparison["viable"], "Amax_full": full["Amax"], "Amax_policy": comparison["Amax"], "delta_A": comparison["Amax"] - full["Amax"], "directed_pairs_dependent_on_full_relay": comparison["directed_pairs_dependent_on_full_relay"], "directed_pairs_dependent_on_temporal_relay": comparison["directed_pairs_dependent_on_temporal_relay"]})
    write_csv(out / "relay_dependence.csv", dependent)
    reoptimization = defaultdict(dict)
    for row in optimized:
        reoptimization[(row.get("instance_id"), row.get("seed"), row.get("regime"))][row.get("policy")] = row
    gains = []
    for key, values in reoptimization.items():
        full = values.get("full")
        for policy in ("direct", "simultaneous"):
            current = values.get(policy)
            if full and current:
                gains.append({"instance_id": key[0], "agents": full.get("agents"), "seed": key[1], "regime": key[2], "policy": policy, "reward_full": full.get("reward"), "reward_policy": current.get("reward"), "reward_gain_from_full": (full["reward"] - current["reward"]) if full.get("reward") is not None and current.get("reward") is not None else None, "full_status": full.get("status"), "policy_status": current.get("status")})
    write_csv(out / "reoptimization_gain.csv", gains)
    depend_by_agents = defaultdict(list)
    for row in dependent:
        depend_by_agents[(row.get("agents"), row["policy"])].append(row)
    gains_by_agents = defaultdict(list)
    for row in gains:
        gains_by_agents[(row.get("agents"), row["policy"])].append(row)
    team_summary = []
    for (agents, policy), values in sorted(by_agents.items(), key=lambda item: (int(item[0][0] or 0), item[0][1])):
        dependent_values = depend_by_agents.get((agents, policy), [])
        gain_values = [row["reward_gain_from_full"] for row in gains_by_agents.get((agents, policy), []) if row.get("reward_gain_from_full") is not None]
        deltas = [row["delta_A"] for row in dependent_values]
        conditional_deltas = [row["delta_A"] for row in dependent_values if row["directed_pairs_dependent_on_full_relay"] > 0]
        team_summary.append({"agents": agents, "policy": policy, "offline_trajectories": len(values), "median_Amax": float(np.median([row["Amax"] for row in values])), "viable_count": sum(row["viable"] for row in values), "viable_rate": sum(row["viable"] for row in values) / len(values), "dependent_trajectory_count": sum(row["directed_pairs_dependent_on_full_relay"] > 0 for row in values), "temporal_dependent_trajectory_count": sum(row["directed_pairs_dependent_on_temporal_relay"] > 0 for row in values), "infeasible_without_policy_count": sum(row["infeasible_without_policy"] for row in dependent_values), "full_viable_pair_denominator": len(dependent_values), "median_delta_A_vs_full": float(np.median(deltas)) if deltas else None, "median_delta_A_when_relay_dependent": float(np.median(conditional_deltas)) if conditional_deltas else None, "reoptimized_pairs": len(gain_values), "median_reward_gain_from_full": float(np.median(gain_values)) if gain_values else None})
    write_csv(out / "relay_summary_by_agents.csv", team_summary)
    fixture_path = ROOT / "results/validation/e4-relay-fixtures/result.json"
    disagreements = []
    if fixture_path.is_file():
        fixture = json.loads(fixture_path.read_text())
        for name, record in fixture.get("fixtures", {}).items():
            aggregated = record.get("time_aggregated")
            if aggregated is None:
                continue
            disagreements.append({"fixture": name, "criterion": aggregated.get("criterion"), "window_length": aggregated.get("window_length"), "window_boundary": aggregated.get("window_boundary"), "windows_checked": aggregated.get("windows_checked"), "windows_json": json.dumps(aggregated.get("windows", []), separators=(",", ":")), "aggregated_connected_all_windows": aggregated.get("connected_for_all_full_windows"), "temporal_information_unavailable_at_horizon": record.get("unavailable_direction") is not None, "unavailable_direction": record.get("unavailable_direction"), "status": aggregated.get("status")})
    write_csv(out / "aggregation_disagreement.csv", disagreements)
    plot_relay_example(sources, out / "temporal_relay_example.pdf")


def plot_relay_example(sources, path):
    candidates = []
    for run in sources:
        if int(run.get("inventory", {}).get("agents") or 0) < 3:
            continue
        result = run.get("result", {})
        tc = result.get("config", {}).get("recurrence_bound")
        if tc in (None, "inf", "infinity"):
            continue
        for solution in result.get("front", []):
            if solution.get("feasible") and solution.get("trajectories"):
                policies = contact_sweeps(solution, float(tc))
                if policies:
                    score = max(policies["direct"].peak_staleness - policies["full"].peak_staleness, policies["simultaneous"].peak_staleness - policies["full"].peak_staleness)
                    candidates.append((score, run, solution, policies))
    if candidates:
        _, selected, selected_solution, policies = max(candidates, key=lambda item: (item[0], item[1]["job"].get("instance_id", ""), -int(item[2].get("reward", 0))))
    else:
        selected = None
    if not selected:
        return
    fig, axes = plt.subplots(1, 3, figsize=(15.0, 4.8))
    problem = selected["result"].get("problem", {})
    for index, route in enumerate(selected_solution.get("routes", [])):
        points = [visit.get("position") for visit in route if visit.get("position") is not None]
        if points:
            axes[0].plot([point[0] for point in points], [point[1] for point in points], marker="o", label=f"Agent {index}")
    axes[0].set_title(f"Saved TOP-ICC routes; {selected['job'].get('instance_id')}")
    axes[0].set(xlabel="x (source coordinate units)", ylabel="y (source coordinate units)")
    axes[0].set_aspect("equal", adjustable="datalim")
    axes[0].legend(fontsize=7)
    contacts = selected_solution.get("communication", {}).get("contacts", [])
    for row, contact in enumerate(contacts):
        first, second = contact["agents"]
        for start, end in contact.get("effective", contact.get("raw", [])):
            axes[1].plot([start, end], [row, row], linewidth=4)
        axes[1].text(0, row + 0.12, f"{first}↔{second}", fontsize=7)
    axes[1].set_title("Contact windows used by the relay replay")
    axes[1].set(xlabel="Elapsed time (s)", ylabel="Agent pair")
    policies_data = [(name, value.peak_staleness) for name, value in policies.items()]
    names, ages = zip(*policies_data)
    axes[2].bar(names, ages, color=["#D55E00", "#E69F00", "#009E73"])
    axes[2].axhline(float(selected["result"]["config"].get("recurrence_bound", 0)), color="black", linestyle="--", label="$T_c$")
    axes[2].set(title="Directed peak age by policy", ylabel="$A_{max}$ (s)")
    axes[2].legend(fontsize=7)
    if max(value for _, value in policies_data) - min(value for _, value in policies_data) <= 1e-9:
        axes[2].text(0.5, 0.95, "No policy-dependent age observed in this trajectory", transform=axes[2].transAxes, ha="center", va="top", fontsize=8)
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)


def nondominated(rows, objectives):
    result = []
    for index, row in enumerate(rows):
        vals = [row.get(name) for name in objectives]
        if any(value is None for value in vals):
            continue
        dominated = False
        for other_index, other in enumerate(rows):
            if index == other_index:
                continue
            other_vals = [other.get(name) for name in objectives]
            if any(value is None for value in other_vals):
                continue
            comparisons = [a >= b if maximize else a <= b for a, b, maximize in zip(other_vals, vals, objectives.values())]
            strict = [a > b if maximize else a < b for a, b, maximize in zip(other_vals, vals, objectives.values())]
            if all(comparisons) and any(strict):
                dominated = True
                break
        if not dominated:
            result.append({**row, "empirical_nondominated": True})
    return result


def write_e5(runs, rows, out, confirmatory):
    selected = []
    valid_ids = {item.get("id") for item in confirmatory.get("selected", [])} if isinstance(confirmatory, dict) else set()
    if not valid_ids:
        valid_ids = {row.get("instance_id") for row in rows if row.get("has_feasible")}
    valid_ids = sorted(valid_ids)
    candidate_count = len(valid_ids)
    if len(valid_ids) > 4:
        positions = sorted({0, (len(valid_ids) - 1) // 3, 2 * (len(valid_ids) - 1) // 3, len(valid_ids) - 1})
        valid_ids = [valid_ids[index] for index in positions]
    atomic_json(out / "selection.json", {"instances": valid_ids, "candidate_set_size": candidate_count, "rule": "stable ID quantiles across confirmatory set, fixed without inspecting E5 outcomes"})
    candidates = []
    run_by_id = {run["job_id"]: run for run in runs}
    for run in runs:
        if run["job"].get("instance_id") not in valid_ids or run["job"].get("variant") != "TOPICC-full":
            continue
        for point in points_for(run):
            candidates.append(point)
    by_instance = defaultdict(list)
    for point in candidates:
        by_instance[point.get("instance_id")].append(point)
    front_rows = []
    representatives = []
    for instance_id, points in sorted(by_instance.items()):
        front = nondominated(points, {"q": True, "a": False, "ell": False})
        for row in front:
            row["instance_id"] = instance_id
            front_rows.append(row)
        if front:
            choices = [max(front, key=lambda row: (row["q"], -row["ell"], -(row.get("a") or math.inf))), min(front, key=lambda row: (row["a"] if row.get("a") is not None else math.inf, -row["q"])), min(front, key=lambda row: (row["ell"], -row["q"]))]
            seen = set()
            for rank, row in enumerate(choices, 1):
                fingerprint = json.dumps(row.get("routes"), sort_keys=True)
                if fingerprint in seen:
                    continue
                seen.add(fingerprint)
                representatives.append({"instance_id": instance_id, "selection_rank": rank, "job_id": row["job_id"], "regime": row["regime"], "seed": row["seed"], "reward": row["reward"], "q": row["q"], "peak_staleness": row["peak_staleness"], "a": row["a"], "max_route_length": row["max_route_length"], "ell": row["ell"], "mean_completion_time": row["mean_completion_time"], "c": row["c"], "routes_json": json.dumps(row.get("routes"), separators=(",", ":"))})
    write_csv(out / "empirical_front.csv", tabular(front_rows))
    write_csv(out / "representative_routes.csv", representatives)
    fig, axes = plt.subplots(1, 3, figsize=(15.5, 4.5))
    for instance_id in sorted(by_instance):
        front = [row for row in front_rows if row["instance_id"] == instance_id]
        if not front:
            continue
        for ax, x_name in zip(axes, ("a", "ell", "c")):
            selected_rows = [row for row in front if row.get(x_name) is not None]
            ax.scatter([row[x_name] for row in selected_rows], [row["q"] for row in selected_rows], s=18, alpha=0.7, label=instance_id)
    axes[0].set(xlabel="Normalized observed age a", ylabel="Normalized reward q")
    axes[1].set(xlabel="Maximum budget fraction ell", ylabel="Normalized reward q")
    axes[2].set(xlabel="Normalized mean completion time c", ylabel="Normalized reward q")
    for ax in axes:
        ax.grid(alpha=0.25)
    if front_rows:
        axes[-1].legend(fontsize=7)
    fig.suptitle("Empirical TOP-ICC tradeoffs; projected views of the 3D frontier")
    fig.tight_layout()
    fig.savefig(out / "tradeoff_panels.pdf")
    plt.close(fig)
    plot_representative_routes(runs, representatives, out / "representative_routes.pdf")


def plot_representative_routes(runs, selected, path):
    records = {run["job_id"]: run for run in runs}
    rows = [row for row in selected if row["job_id"] in records]
    if not rows:
        fig, ax = plt.subplots(figsize=(6, 2))
        ax.text(0.5, 0.5, "No validated representative routes available", ha="center", va="center")
        ax.axis("off")
        fig.savefig(path)
        plt.close(fig)
        return
    fig, axes = plt.subplots(len(rows), 1, figsize=(7, max(3.0, 2.7 * len(rows))), squeeze=False)
    colors = plt.cm.tab10(np.linspace(0, 1, 10))
    for ax, row in zip(axes[:, 0], rows):
        problem = records[row["job_id"]]["result"].get("problem", {})
        ax.scatter([t["position"][0] for t in problem.get("tasks", [])], [t["position"][1] for t in problem.get("tasks", [])], color="0.8", s=12)
        solution = next((entry for entry in records[row["job_id"]]["result"].get("front", []) if entry.get("routes") == json.loads(row["routes_json"])), None)
        routes = solution.get("routes", []) if solution else json.loads(row["routes_json"])
        for agent, route in enumerate(routes or []):
            points = [visit["position"] for visit in route if "position" in visit]
            if points:
                ax.plot([p[0] for p in points], [p[1] for p in points], marker="o", color=colors[agent % len(colors)], label=f"Agent {agent}")
        ax.set_title(f"{row['instance_id']} {row['regime']} seed {row['seed']}: q={row['q']:.3f}, a={row['a'] if row['a'] is not None else 'NA'}, ell={row['ell']:.3f}, c={row['c'] if row['c'] is not None else 'NA'}")
        ax.set_aspect("equal", adjustable="datalim")
        ax.grid(alpha=0.2)
        ax.legend(fontsize=7)
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)


def write_e6(rows, runs, out):
    grouped = defaultdict(dict)
    for row in rows:
        if not has_stage(row, "e6"):
            continue
        grouped[(row.get("instance_id"), row.get("seed"), row.get("regime"))][row.get("variant")] = row
    pairs = []
    for key, variants in sorted(grouped.items(), key=lambda item: str(item[0])):
        baseline = variants.get("TOPICC-full")
        for variant, row in variants.items():
            if variant == "TOPICC-full" or baseline is None:
                continue
            pairs.append({"instance_id": key[0], "seed": key[1], "regime": key[2], "variant": variant, "baseline_variant": "TOPICC-full", "variant_job_id": row["job_id"], "baseline_job_id": baseline["job_id"], "available_pair": row.get("has_feasible") and baseline.get("has_feasible"), "reward_difference": row["reward"] - baseline["reward"] if row.get("reward") is not None and baseline.get("reward") is not None else None, "q_difference": row["q"] - baseline["q"] if row.get("q") is not None and baseline.get("q") is not None else None, "hv_difference": None, "status": row["status"], "baseline_status": baseline["status"], "elapsed_seconds": row.get("elapsed_seconds"), "first_feasible_seconds": row.get("first_feasible_seconds"), "exact_evaluations": row.get("exact_evaluations"), "peak_staleness": row.get("peak_staleness")})
    write_csv(out / "paired_reward_differences.csv", pairs)
    instance_times = defaultdict(list)
    for run in runs:
        if has_stage(run, "e6"):
            instance_id = run["job"].get("instance_id")
            instance_times[instance_id].extend(point["c"] for point in points_for(run) if point.get("c") is not None)
    time_references = {instance_id: max(1.0, max(values) * 1.1) for instance_id, values in instance_times.items() if values}
    atomic_json(out / "hypervolume_reference.json", {"normalization": "q=reward/total_task_reward; c=mean_completion_time/Tref", "minimization_projection": ["1-q", "c"], "reference_point": "(1, 1.1 * maximum observed normalized completion time across all available E6 runs for that instance)", "instance_reference_y": time_references, "sensitivity_reference_y": {instance_id: value * 1.2 / 1.1 for instance_id, value in time_references.items()}, "selection_order": "reference fixed from the complete E6 artifact set before pairwise HV differences are computed"})
    hv_by_job = {}
    hv_by_job_sensitivity = {}
    for run in runs:
        if not has_stage(run, "e6"):
            continue
        points = [(1.0 - point["q"], point["c"]) for point in points_for(run) if point.get("q") is not None and point.get("c") is not None]
        ref = (1.0, time_references.get(run["job"].get("instance_id"), 1.0))
        hv_by_job[run["job_id"]] = hypervolume_min(points, ref)
        hv_by_job_sensitivity[run["job_id"]] = hypervolume_min(points, (1.0, ref[1] * 1.2 / 1.1))
    for pair in pairs:
        left, right = pair.get("variant_job_id"), pair.get("baseline_job_id")
        if left in hv_by_job and right in hv_by_job:
            pair["hv_difference"] = hv_by_job[left] - hv_by_job[right]
            pair["hv_difference_reference_sensitivity"] = hv_by_job_sensitivity[left] - hv_by_job_sensitivity[right]
    write_csv(out / "factorial_effects.csv", summarize_factorials(pairs))
    write_csv(out / "hypervolume_differences.csv", pairs)
    factor_rows = factorial_contrasts(rows)
    write_csv(out / "factor_contrasts.csv", factor_rows)
    repair_rows = []
    for run in runs:
        if not has_stage(run, "e6"):
            continue
        statistics = run.get("result", {}).get("statistics", {})
        history = statistics.get("communication_repair_history", [])
        call_groups = []
        for event in history:
            if event.get("round") == 1 or not call_groups:
                call_groups.append([])
            call_groups[-1].append(event)
        calls = int(statistics.get("communication_repair_calls", len(call_groups)))
        zeroed = int(statistics.get("communication_repair_zeroed", sum(bool(group) and float(group[-1].get("after_cv", math.inf)) <= 1e-9 for group in call_groups)))
        reduced = int(statistics.get("communication_repair_reduced", len(call_groups)))
        front_entries = sum(int(values.get("accepted_front", 0)) for name, values in statistics.get("operator_counts", {}).items() if name.startswith("communication_repair"))
        repair_rows.append({"job_id": run["job_id"], "instance_id": run["job"].get("instance_id"), "seed": run["job"].get("seed"), "regime": run["job"].get("regime"), "variant": run["job"].get("variant"), "status": run["status"], "repair_calls": calls, "repair_reduced_cv": reduced, "repair_zeroed_cv": zeroed, "repair_front_entries": front_entries, "repair_successful_valid_comm_feasible_calls": zeroed, "repair_success_rate_valid_comm_feasible": zeroed / calls if calls else None, "repair_history_count": len(history), "repair_metrics_status": "recorded" if history or calls else "zero events recorded"})
    write_csv(out / "repair_statistics.csv", repair_rows)
    curve_rows = []
    for run in runs:
        if not has_stage(run, "e6"):
            continue
        for event in event_rows(run, None):
            curve_rows.append({"job_id": run["job_id"], "instance_id": run["job"].get("instance_id"), "seed": run["job"].get("seed"), "regime": run["job"].get("regime"), "variant": run["job"].get("variant"), "elapsed_seconds": event[0], "best_reward": event[1]})
    write_csv(out / "anytime_points.csv", curve_rows)
    plot_e6(pairs, curve_rows, out)
    eval_rows = []
    eval_curves = defaultdict(list)
    for run in runs:
        if not has_stage(run, "e6"):
            continue
        total = run_row(run).get("total_reward")
        for evaluations, reward, elapsed in evaluation_rows(run):
            row = {"job_id": run["job_id"], "instance_id": run["job"].get("instance_id"), "seed": run["job"].get("seed"), "regime": run["job"].get("regime"), "variant": run["job"].get("variant"), "exact_evaluations": evaluations, "best_reward": reward, "best_q": reward / total if total and total > 0 else None, "elapsed_seconds": elapsed}
            eval_rows.append(row)
            if row["best_q"] is not None:
                eval_curves[row["variant"]].append((run["job_id"], evaluations, row["best_q"]))
    write_csv(out / "anytime_evaluations.csv", eval_rows)
    plot_evaluations(eval_curves, out / "anytime_evaluations.pdf")


def run_by_job(runs, job_id):
    row = next((item for item in runs if item["job_id"] == job_id), {})
    return row.get("result", {})


def summarize_factorials(pairs):
    grouped = defaultdict(list)
    for row in pairs:
        family = "E6A" if "E6A" in row["variant"] else "E6B"
        grouped[(family, row["variant"], row["regime"])].append(row)
    summary = []
    for (family, variant, regime), values in grouped.items():
        rewards = [row["reward_difference"] for row in values if row["reward_difference"] is not None]
        summary.append({"factorial": family, "variant": variant, "regime": regime, "paired_n": len(rewards), "mean_reward_difference": float(np.mean(rewards)) if rewards else None, "median_reward_difference": float(np.median(rewards)) if rewards else None})
    return summary


def factorial_contrasts(rows):
    groups = defaultdict(dict)
    for row in rows:
        if not has_stage(row, "e6"):
            continue
        groups[(row.get("instance_id"), row.get("seed"), row.get("regime"))][row.get("variant")] = row
    output = []
    for key, cells in groups.items():
        for experiment, labels in (("E6A", ("optimized_free_on", "fixed_free_on", "optimized_free_off", "fixed_free_off")), ("E6B", ("repair_on_pool_on", "repair_off_pool_on", "repair_on_pool_off", "repair_off_pool_off"))):
            if experiment == "E6A":
                prefixes = {"optimized_free_on": "TOPICC-full", "fixed_free_on": "TOPICC-E6A-fixed-1-free-1", "optimized_free_off": "TOPICC-E6A-fixed-0-free-0", "fixed_free_off": "TOPICC-E6A-fixed-1-free-0"}
            else:
                prefixes = {"repair_on_pool_on": "TOPICC-full", "repair_off_pool_on": "TOPICC-E6B-repair-0-pool-1", "repair_on_pool_off": "TOPICC-E6B-repair-1-pool-0", "repair_off_pool_off": "TOPICC-E6B-repair-0-pool-0"}
            found = {}
            for label, prefix in prefixes.items():
                found[label] = next((row for name, row in cells.items() if name == prefix or name.startswith(prefix)), None)
            complete = all(row and row.get("reward") is not None for row in found.values())
            effects = []
            if complete:
                y = {label: row["reward"] for label, row in found.items()}
                if experiment == "E6A":
                    effects = [("fixed_velocity", ((y["fixed_free_on"] + y["fixed_free_off"]) - (y["optimized_free_on"] + y["optimized_free_off"])) / 2), ("free_disabled", ((y["optimized_free_off"] + y["fixed_free_off"]) - (y["optimized_free_on"] + y["fixed_free_on"])) / 2), ("velocity_x_free_interaction", y["fixed_free_off"] - y["fixed_free_on"] - y["optimized_free_off"] + y["optimized_free_on"])]
                else:
                    effects = [("repair_disabled", ((y["repair_off_pool_on"] + y["repair_off_pool_off"]) - (y["repair_on_pool_on"] + y["repair_on_pool_off"])) / 2), ("pool_disabled", ((y["repair_on_pool_off"] + y["repair_off_pool_off"]) - (y["repair_on_pool_on"] + y["repair_off_pool_on"])) / 2), ("repair_x_pool_interaction", y["repair_off_pool_off"] - y["repair_off_pool_on"] - y["repair_on_pool_off"] + y["repair_on_pool_on"])]
            for effect, difference in effects:
                output.append({"factorial": experiment, "instance_id": key[0], "seed": key[1], "regime": key[2], "effect": effect, "reward_difference": difference, "complete_factorial": complete, "cell_count": sum(row is not None for row in found.values()), "cell_denominator": 4})
    return output


def plot_e6(pairs, curves, out):
    fig, ax = plt.subplots(figsize=(9, 4.5))
    variants = sorted({row["variant"] for row in pairs})
    for index, variant in enumerate(variants):
        values = [row["reward_difference"] for row in pairs if row["variant"] == variant and row.get("reward_difference") is not None]
        if values:
            ax.scatter([index] * len(values), values, s=18, alpha=0.6)
            ax.plot(index, np.median(values), "s", color="#D55E00")
    ax.axhline(0, color="black", linewidth=0.8)
    ax.set_xticks(range(len(variants)), variants, rotation=35, ha="right")
    ax.set(ylabel="Paired best feasible reward difference", title="E6 paired reward differences")
    ax.grid(axis="y", alpha=0.25)
    fig.tight_layout()
    fig.savefig(out / "paired_reward_differences.pdf")
    plt.close(fig)
    fig, ax = plt.subplots(figsize=(9, 4.5))
    for index, variant in enumerate(variants):
        values = [row["hv_difference"] for row in pairs if row["variant"] == variant and row.get("hv_difference") is not None]
        if values:
            ax.scatter([index] * len(values), values, s=18, alpha=0.6)
            ax.plot(index, np.median(values), "s", color="#D55E00")
    ax.axhline(0, color="black", linewidth=0.8)
    ax.set_xticks(range(len(variants)), variants, rotation=35, ha="right")
    ax.set(ylabel="Native reward–time HV difference", title="E6 normalized reward–time hypervolume")
    ax.grid(axis="y", alpha=0.25)
    fig.tight_layout()
    fig.savefig(out / "hypervolume_differences.pdf")
    plt.close(fig)
    fig, ax = plt.subplots(figsize=(7.5, 4.8))
    for variant in sorted({row["variant"] for row in curves}):
        group = defaultdict(list)
        for row in curves:
            if row["variant"] == variant:
                group[row["elapsed_seconds"]].append(row["best_reward"])
        times = sorted(group)
        if times:
            med = [np.median(group[time]) for time in times]
            lo = [np.percentile(group[time], 25) for time in times]
            hi = [np.percentile(group[time], 75) for time in times]
            ax.plot(times, med, label=variant)
            ax.fill_between(times, lo, hi, alpha=0.15)
    ax.set_xscale("log")
    ax.set(xlabel="Elapsed wall time (s)", ylabel="Best feasible reward", title="E6 anytime reward")
    ax.grid(alpha=0.25)
    if variants:
        ax.legend(fontsize=6)
    fig.tight_layout()
    fig.savefig(out / "anytime_ablation.pdf")
    plt.close(fig)


def plot_evaluations(curves, path):
    fig, ax = plt.subplots(figsize=(7.5, 4.8))
    all_counts = [count for values in curves.values() for _, count, _ in values if count > 0]
    if all_counts:
        grid = np.geomspace(min(all_counts), max(all_counts), 80) if min(all_counts) < max(all_counts) else np.asarray([min(all_counts)])
        for variant, values in sorted(curves.items()):
            by_job = defaultdict(list)
            for job_id, count, reward in values:
                by_job[job_id].append((count, reward))
            matrix = []
            for points in by_job.values():
                points.sort()
                counts = np.asarray([row[0] for row in points])
                rewards = np.asarray([row[1] for row in points])
                indices = np.searchsorted(counts, grid, side="right") - 1
                matrix.append(np.asarray([rewards[index] if index >= 0 else np.nan for index in indices]))
            matrix = np.asarray(matrix)
            median, q1, q3 = np.full(len(grid), np.nan), np.full(len(grid), np.nan), np.full(len(grid), np.nan)
            for index in range(len(grid)):
                observed = matrix[:, index][np.isfinite(matrix[:, index])]
                if len(observed):
                    median[index] = np.median(observed)
                    q1[index], q3[index] = np.percentile(observed, [25, 75])
            valid = np.isfinite(median)
            ax.plot(grid[valid], median[valid], label=variant)
            ax.fill_between(grid[valid], q1[valid], q3[valid], alpha=0.15)
    ax.set_xscale("log")
    ax.set(xlabel="Exact evaluations", ylabel="Best feasible normalized reward q", title="E6 anytime reward by search work")
    ax.grid(alpha=0.25)
    if all_counts:
        ax.legend(fontsize=6)
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)


def write_temporal(rows, out):
    temporal = [row for row in rows if has_stage(row, "temporal") or row.get("variant") == "TOPICC-temporal-full"]
    write_csv(out / "instance_results.csv", temporal)
    by_instance = defaultdict(list)
    for row in temporal:
        by_instance[row.get("instance_id")].append(row)
    summary = []
    for instance_id, group in sorted(by_instance.items()):
        for row in group:
            summary.append({"instance_id": instance_id, "regime": row.get("regime"), "seed": row.get("seed"), "status": row.get("status"), "reward": row.get("reward"), "q": row.get("q"), "mean_completion_time_seconds": row.get("mean_completion_time"), "tref_seconds": row.get("tref"), "c": row.get("c"), "time_limit_seconds": row.get("time_limit_seconds"), "budget_unit": "seconds_legacy", "independent_from_geometric_campaign": True})
    write_csv(out / "summary.csv", summary)
    fig, axes = plt.subplots(1, 2, figsize=(10, 4.2))
    for instance_id, group in sorted(by_instance.items()):
        regimes = [row.get("regime") for row in group if row.get("has_feasible")]
        q = [row.get("q") for row in group if row.get("has_feasible")]
        c = [row.get("c") for row in group if row.get("has_feasible")]
        axes[0].plot(regimes, q, marker="o", label=instance_id)
        axes[1].plot(regimes, c, marker="o", label=instance_id)
    axes[0].set(xlabel="Communication regime", ylabel="Normalized reward q")
    axes[1].set(xlabel="Communication regime", ylabel="Normalized mean completion time c")
    for ax in axes:
        ax.grid(alpha=0.25)
        if by_instance:
            ax.legend(fontsize=7)
    fig.suptitle("Legacy temporal-budget campaign (separate from geometric Chao)")
    fig.tight_layout()
    fig.savefig(out / "temporal_reward_time.pdf")
    plt.close(fig)


def write_analysis_readme(out, experiment, mode, label, files, source_count):
    template = (ROOT / "docs/templates/README.md").read_text()
    command = f".venv/bin/python scripts/chao_campaign_analysis.py --mode {mode}" + (f" --label {label}" if mode != "real" else "")
    replacements = {
        "MAP_NAME": "Chao benchmark", "RUN_LABEL": f"{experiment} campaign analysis ({mode})", "INSTANCE_PATH": "source job manifests", "INSTANCE_LINK": "provenance.json", "INSTANCE_SHA256": "recorded per source manifest and artifact", "UNITS": "source coordinates and solver metrics", "MAP_BOUNDS_OR_SIZE": "per-instance values in input manifests", "AGENT_COUNT": "per-instance; see CSV", "START_POSITIONS": "per-instance", "END_POSITIONS": "per-instance", "INITIAL_VELOCITIES": "solver-specific", "VELOCITY_LIMITS": "solver-specific", "ACCELERATION_LIMITS": "solver-specific", "VELOCITY_HEADINGS": "solver-specific", "SPEED_FRACTIONS": "solver-specific", "BUDGETS_SECONDS": "preserved from input unit", "TASK_COUNT": "per-instance", "TOTAL_REWARD": "per-instance sum of task rewards", "REWARD_RULE": "unique task reward", "COMMUNICATION_RANGE": "per job manifest", "DISTANCE_UNITS": "source units; TOP-ICC schema convention recorded in data manifest", "HANDSHAKE_TIME": "per solver configuration", "RECURRENCE_BOUND": "per job manifest", "COLLISION_RULES": "solver-specific", "MOTION_RULES": "solver-specific; SISR geometric only", "OTHER_ASSUMPTIONS": "failures and missing incumbents are not imputed", "ALGORITHM": "manifest-driven analysis", "SEED": "per job manifest", "TIME_CAP_SECONDS": "per job manifest", "EVALUATION_CAP": "per job manifest", "ITERATION_CAP": "per job manifest", "HV_THRESHOLD": "per job manifest", "MAX_NEIGHBORHOOD_PASSES": "per job manifest", "EPSILON_WIDTHS": "per job manifest", "HV_REFERENCE_POINT": "reported per metric", "HV_SCALES": "reported per metric", "FREE_SEGMENT_RADIUS": "per job manifest", "WAYPOINT_STEPS": "per job manifest", "VELOCITY_SEGMENT_LENGTHS": "per job manifest", "MAX_FREE_WAYPOINTS": "per job manifest", "NEIGHBORHOOD_CANDIDATES": "per job manifest", "DISABLED_NEIGHBORHOODS": "per job manifest", "STATUS": "generated from available validated artifacts", "ELAPSED_SECONDS": "not an experiment run", "EVALUATION_COUNT": "per raw run", "OUTER_ITERATION_COUNT": "per raw run", "NEIGHBORHOOD_PASS_COUNTS": "per raw run", "ARCHIVE_SIZE": "per raw run", "TC_FEASIBLE_ARCHIVE_SIZE": "per raw run", "BEST_FEASIBLE_REWARD": "per raw run; absent values remain NA", "BEST_FEASIBLE_MEAN_TIME": "per raw run; not applicable to SISR", "BEST_FEASIBLE_DELTA": "per raw run; not applicable to SISR", "FINAL_HYPERVOLUME": "see CSV; method-specific", "POOL_BASE_FRACTION": "per raw run", "POOL_TO_FRONT": "per raw run", "POOL_TO_FRONT_FROM_REPAIR": "per raw run", "REPAIR_CALLS": "per raw run", "REPAIR_REDUCED": "per raw run", "REPAIR_ZEROED": "per raw run", "REPAIR_FRONT_ENTRIES": "per raw run", "MEAN_TASK_JACCARD": "per raw run", "CONCISE_EVIDENCE_BASED_OBSERVATIONS": f"{source_count} job records loaded; outputs report validated coverage and preserve missing or failed rows", "RELEVANT_LIMITATIONS_OR_NONE": "analysis is limited to available manifests and validated raw artifacts; heuristic results are not optimality certificates", "RESULT_JSON": "provenance.json", "RESULT_JSON_LINK": "provenance.json", "BEST_PATH_PLOT": "generated tables and figures", "BEST_PATH_LINK": "provenance.json", "PARETO_PLOT": "experiment PDFs listed below", "PARETO_LINK": "provenance.json", "DELTA_PLOT": "not applicable", "DELTA_LINK": "provenance.json", "PARETO_EVOLUTION_PLOT": "not applicable", "PARETO_EVOLUTION_LINK": "provenance.json", "NEIGHBORHOOD_LOG": "coverage.csv", "NEIGHBORHOOD_LOG_LINK": "coverage.csv", "GIT_COMMIT": subprocess_revision(), "PATCH_OR_NONE": "none; raw results are immutable", "PYTHON_VERSION": sys.version.split()[0], "DEPENDENCY_SOURCE_OR_LOCKFILE": "repository environment", "OPERATING_SYSTEM": __import__("platform").platform(), "REPRODUCE_SCRIPT": "scripts/chao_campaign_analysis.py", "REPRODUCE_SCRIPT_LINK": __import__("os").path.relpath(ROOT / "scripts/chao_campaign_analysis.py", out), "REPRODUCE_COMMAND": command, "PLOT_COMMAND": command, "VALIDATION_COMMAND_AND_OUTCOME_OR_NOT_RUN": "raw job ledger and validation.json checked; failed or missing jobs are not used for metrics", "DETERMINISM_AND_RUNTIME_VARIABILITY_NOTE": "analysis is deterministic for immutable manifests and artifacts; solver randomness and wall-clock variability remain in raw results",
    }
    for key, value in replacements.items():
        template = template.replace("{" + key + "}", str(value))
    reproduction = template.split("## Reproduce", 1)[1]
    artifact_lines = "\n".join(f"- [{name}]({name})" for name in files)
    text = f"# {experiment} — Chao campaign analysis\n\n## Analysis inputs\n\nMode: `{mode}`" + (f"; validation label: `{label}`" if mode != "real" else "") + f". Source manifests and raw result hashes are recorded in [provenance.json](provenance.json). The analysis reads only completed jobs whose external validation passed. Missing, failed, and unvalidated jobs remain in [coverage.csv](coverage.csv) and are not imputed.\n\n## Generated artifacts\n\n{artifact_lines}\n\n## Reproduce" + reproduction
    (out / "README.md").write_text(text)


def subprocess_revision():
    import subprocess

    try:
        return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    except (OSError, subprocess.CalledProcessError):
        return "unavailable"


def analysis(mode, label, selected_stages=None):
    stages = tuple(selected_stages or STAGES)
    runs, sources = load_runs(mode, label, stages)
    rows = [run_row(run) for run in runs]
    root = ROOT / "results" if mode == "real" else ROOT / "results/validation" / label
    outputs = {
        "E1": root / "E1", "E2": root / "E2", "E3": root / "E3", "E4": root / "E4",
        "E5": root / "E5", "E6": root / "E6", "temporal": root / "temporal",
    }
    confirmatory_path = MANIFESTS / "chao-confirmatory-selection.json" if mode == "real" else ROOT / "results/validation" / label / "manifests/chao-confirmatory-selection.json"
    confirmatory = json.loads(confirmatory_path.read_text()) if confirmatory_path.is_file() else {}
    write_e1([row for row in rows if any(has_stage(row, stage) for stage in {"wide", "confirmatory", "extended", "controlled", "pilot"})], outputs["E1"], runs)
    write_e2(rows, runs, outputs["E2"])
    write_e3(rows, runs, outputs["E3"])
    write_e4(runs, rows, outputs["E4"])
    write_e5(runs, rows, outputs["E5"], confirmatory)
    write_e6(rows, runs, outputs["E6"])
    write_temporal(rows, outputs["temporal"])
    for experiment, folder in outputs.items():
        files = sorted(path.name for path in folder.iterdir() if path.is_file() and path.name != "README.md")
        write_analysis_readme(folder, experiment, mode, label, files, len(runs))
    coverage = []
    for run, row in zip(runs, rows):
        coverage.append({"job_id": run["job_id"], "stage": run["stage"], "manifest_stages": run.get("manifest_stages", [run["stage"]]), "instance_id": row.get("instance_id"), "variant": row.get("variant"), "regime": row.get("regime"), "seed": row.get("seed"), "status": row.get("status"), "has_feasible": row.get("has_feasible"), "error": row.get("error"), "result_path": str(run["result_path"]), "result_sha256": run.get("artifact_sha256")})
    analysis_dir = root / "analysis"
    write_csv(analysis_dir / "coverage.csv", coverage)
    source_inputs = [MANIFESTS / "chao-inventory.csv", MANIFESTS / "chao-dataset.json", MANIFESTS / "chao-temporal-sample.json"]
    if mode == "reduced":
        source_inputs.append(ROOT / "results/validation" / label / "manifests/chao-confirmatory-selection.json")
        source_inputs.append(ROOT / "results/validation" / label / "frozen-parameters.json")
    else:
        source_inputs.extend((MANIFESTS / name for name in ("chao-confirmatory-selection.json", "chao-frozen-parameters.json")))
    source_inputs.append(ROOT / "scripts/e4_relay_fixtures.py")
    input_hashes = [{"path": str(path.relative_to(ROOT)), "sha256": sha256(path)} for path in source_inputs if path.is_file()]
    provenances = {"schema_version": 1, "mode": mode, "validation_label": label if mode != "real" else None, "created_utc": datetime.now(UTC).isoformat(), "stages_requested": list(stages), "stages_found": sorted({stage for run in runs for stage in run.get("manifest_stages", [run["stage"]])}), "job_count": len(runs), "completed_count": sum(run["status"] == "completed" for run in runs), "feasible_count": sum(row["has_feasible"] for row in rows), "failed_or_missing_count": sum(run["status"] != "completed" for run in runs), "source_manifests": sources, "source_inputs": input_hashes, "source_artifacts": [{"job_id": run["job_id"], "path": str(run["result_path"]), "sha256": run.get("artifact_sha256")} for run in runs if run.get("artifact_sha256")], "metric_contract": {"q": "unique reward / total task reward; NA for zero denominator", "a": "observed directed peak age / job tref; NA when age or denominator unavailable", "ell": "max per-agent polygonal route length / corresponding budget", "c": "mean completion time / job tref; NA where not modeled", "failures": "not imputed; reported in coverage.csv"}, "outputs": {key: str(path.relative_to(ROOT)) for key, path in outputs.items()}}
    atomic_json(analysis_dir / "provenance.json", provenances)
    write_analysis_readme(analysis_dir, "campaign provenance", mode, label, ["coverage.csv", "provenance.json"], len(runs))
    return provenances


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("real", "reduced"), required=True)
    parser.add_argument("--label", default="chao-campaign-reduced")
    parser.add_argument("--stage", action="append", choices=STAGES)
    args = parser.parse_args()
    result = analysis(args.mode, args.label, args.stage)
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
