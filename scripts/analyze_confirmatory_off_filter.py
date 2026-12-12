"""Independent fixed-deadline C3 filter analysis of saved TOP-ICC candidates.

This script reads validated result bundles only. It never invokes a solver. The
fixed deadline is a mean robot completion-time bound, in multiples of Tref.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CODE_ROOT = Path(os.environ.get("TOPICC_ANALYSIS_CODE_ROOT", ROOT)).resolve()
if str(CODE_ROOT) not in sys.path:
    sys.path.insert(0, str(CODE_ROOT))

from src.core.application.result_io import read_result, result_digest, result_path as locate_result
from src.core.evaluation.communication import sweep
from src.core.evaluation.contacts import pair_contacts
from src.entities.evaluation.ContactRecord import ContactRecord
from src.entities.motion.AgentTrajectory import AgentTrajectory
from src.entities.motion.MotionPiece import MotionPiece
from src.entities.motion.State import State

OUTPUT_COLUMNS = [
    "instance_id", "seed", "alpha", "radius", "arm", "job_id", "revision", "source_kind", "reuse_status",
    "artifact_path", "result_sha256", "status", "candidate_count",
    "physical_candidate_count", "c3_age_eligible_count", "deadline_eligible_count",
    "selected_candidate_id", "reward", "total_reward", "normalized_reward",
    "mean_completion_time", "deadline", "tref", "route_lengths_json",
    "motion_valid", "native_feasible", "native_peak_age", "replayed_peak_age",
    "c3_age_eligible", "deadline_eligible", "selection_scope",
]


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_json(path: Path):
    return json.loads(path.read_text())


def write_csv(path: Path, rows: list[dict], columns: list[str] | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if columns is None:
        columns = list(dict.fromkeys(key for row in rows for key in row))
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns, extrasaction="ignore", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def resolve_path(value: str | Path, root: Path) -> Path:
    path = Path(value)
    return path if path.is_absolute() else root / path


def load_index(index_path: Path, root: Path, ledger_path: Path | None) -> tuple[list[dict], dict]:
    raw = read_json(index_path)
    if isinstance(raw, list):
        entries = raw
    elif raw.get("entries"):
        entries = raw["entries"]
    elif raw.get("jobs"):
        entries = raw["jobs"]
    else:
        entries = []
        for name in ("reused_validated", "new_validated", "validated_jobs"):
            entries.extend(raw.get(name, []))
        if not entries:
            entries = raw.get("selected", [])
    ledger = read_json(ledger_path).get("jobs", {}) if ledger_path else {}
    normalized = []
    for entry in entries:
        job = entry.get("job", entry)
        job_id = job.get("job_id") or entry.get("job_id")
        record = ledger.get(job_id, {})
        result_name = entry.get("result_path") or entry.get("result")
        artifact = entry.get("artifact_dir") or entry.get("path") or record.get("artifact_dir") or job.get("output_dir")
        if result_name and Path(str(result_name)).name in {"result.json", "result.json.gz"}:
            result_path = resolve_path(result_name, root)
            artifact_dir = result_path.parent
        elif artifact:
            artifact_dir = resolve_path(artifact, root)
            if artifact_dir.name in {"result.json", "result.json.gz"}:
                result_path, artifact_dir = artifact_dir, artifact_dir.parent
            else:
                result_path = artifact_dir / "result.json"
        else:
            raise ValueError(f"No artifact path for job {job_id or job.get('instance_id')}")
        normalized.append({
            "job": job, "job_id": job_id, "artifact_dir": artifact_dir,
            "result_path": locate_result(result_path), "entry": entry, "ledger": record,
        })
    return normalized, {"index_path": str(index_path), "index_sha256": sha256(index_path), "ledger_path": str(ledger_path) if ledger_path else None, "ledger_sha256": sha256(ledger_path) if ledger_path else None}


def selected_instances(path: Path) -> list[str]:
    raw = read_json(path)
    values = raw if isinstance(raw, list) else raw.get("selected", raw.get("selected_instances", raw.get("instances", [])))
    instances = []
    for value in values:
        if isinstance(value, str):
            instances.append(value)
        elif isinstance(value, dict):
            instance = value.get("instance_id", value.get("id"))
            if instance:
                instances.append(str(instance))
    if not instances or len(set(instances)) != len(instances):
        raise ValueError(f"Selection must contain unique instance IDs: {path}")
    return instances


def cell_key(row: dict) -> tuple[str, int, float, str]:
    return (str(row["instance_id"]), int(row["seed"]), round(float(row["alpha"]), 12), str(row["arm"]))


def make_coverage(rows: list[dict], expected_instances: list[str], seeds: list[int], alphas: list[float]) -> list[dict]:
    observed = {}
    for row in rows:
        key = cell_key(row)
        if key in observed:
            raise ValueError(f"Duplicate analyzed job cell: {key}")
        observed[key] = row
    expected_keys = {(instance, seed, round(alpha, 12), arm)
                     for instance in expected_instances for seed in seeds
                     for alpha in alphas for arm in ("C0", "C3", "Off")}
    unexpected = set(observed) - expected_keys
    if unexpected:
        raise ValueError(f"Analyzed jobs fall outside the selected expected grid: {sorted(unexpected)[:8]}")
    coverage = []
    for instance in expected_instances:
        for seed in seeds:
            for alpha in alphas:
                for arm in ("C0", "C3", "Off"):
                    key = (instance, seed, round(alpha, 12), arm)
                    row = observed.get(key)
                    coverage.append({"instance_id": instance, "seed": seed, "alpha": alpha,
                                     "arm": arm, "job_id": row["job_id"] if row else None,
                                     "status": "analyzed_validated" if row else "missing_validated_job",
                                     "source_kind": row["source_kind"] if row else None,
                                     "reuse_status": row["reuse_status"] if row else None,
                                     "eligible_candidate_count": row["deadline_eligible_count"] if row else None,
                                     "selected_reward": row["reward"] if row else None})
    return coverage


def validate_entry(item: dict) -> dict:
    job, entry = item["job"], item["entry"]
    artifact, result_path = item["artifact_dir"], item["result_path"]
    if not result_path.is_file():
        raise ValueError(f"Missing result: {result_path}")
    recorded = entry.get("hashes", {})
    content_hash = result_digest(result_path)
    if recorded.get("result.json") and recorded["result.json"] != content_hash:
        raise ValueError(f"result.json hash mismatch: {result_path}")
    validation_path = artifact / "validation.json"
    if validation_path.is_file():
        validation = read_json(validation_path)
        if validation.get("status") != "passed" or validation.get("exit_code") != 0:
            raise ValueError(f"Validation did not pass: {validation_path}")
    elif item["ledger"].get("status") != "completed" and not entry.get("validated", False):
        raise ValueError(f"No passing validation or completed ledger status for {result_path}")
    job_info_path = artifact / "job-info.json"
    if job_info_path.is_file() and item["job_id"]:
        job_info = read_json(job_info_path)
        if job_info.get("job_id") != item["job_id"]:
            raise ValueError(f"job-info job_id mismatch: {job_info_path}")
    elif item["job_id"] and entry.get("hashes") and "job-info.json" in entry["hashes"]:
        raise ValueError(f"Missing hashed job-info.json: {job_info_path}")
    return {"result_sha256": content_hash, "validation_path": str(validation_path) if validation_path.is_file() else None}


def candidate_rows(result: dict) -> list[dict]:
    """Return every distinct saved complete candidate in the same retention scope."""
    result_sets = ("front", "candidate_bank", "dominated_archive")
    found = {}
    for source in result_sets:
        for index, row in enumerate(result.get(source, []) or []):
            routes = row.get("routes")
            trajectories = row.get("trajectories")
            if not routes or not trajectories:
                continue
            key = json.dumps([routes, trajectories], sort_keys=True, separators=(",", ":"))
            record = found.get(key)
            if record is None:
                found[key] = {"row": row, "source": source, "source_index": index}
            elif source == "front":
                found[key] = {"row": row, "source": source, "source_index": index}
    best = result.get("best_feasible_incumbent")
    if best and best.get("routes") and best.get("trajectories"):
        key = json.dumps([best["routes"], best["trajectories"]], sort_keys=True, separators=(",", ":"))
        found.setdefault(key, {"row": best, "source": "best_feasible_incumbent", "source_index": -1})
    return list(found.values())


def trajectory_objects(solution: dict) -> list[AgentTrajectory]:
    trajectories = solution.get("trajectories") or []
    if not trajectories:
        raise ValueError("Saved candidate is missing trajectories")
    output = []
    for raw in trajectories:
        pieces = tuple(MotionPiece(tuple(piece["position"]), tuple(piece["velocity"]),
                                   tuple(piece["acceleration"]), float(piece["duration"]),
                                   float(piece.get("start_time", 0.0)))
                       for piece in raw.get("pieces", []))
        start, end = raw["start"], raw["end"]
        output.append(AgentTrajectory(pieces, float(raw["completion_time"]),
                                      State(tuple(start["position"]), tuple(start["velocity"])),
                                      State(tuple(end["position"]), tuple(end["velocity"]))))
    return output


def extracted_contact_records(solution: dict, result: dict) -> list[ContactRecord]:
    trajectories = trajectory_objects(solution)
    threshold = result.get("communication_rssi_threshold")
    if threshold is None:
        raise ValueError("Cannot extract contacts without campaign RSSI threshold")
    horizon = max(route.completion_time for route in trajectories)
    records = []
    for first in range(len(trajectories)):
        for second in range(first + 1, len(trajectories)):
            intervals = tuple(pair_contacts(trajectories[first], trajectories[second], horizon, float(threshold)))
            records.append(ContactRecord((first, second), intervals, intervals))
    return records


def replay_age(solution: dict, result: dict, bound: float | None) -> float:
    trajectories = solution.get("trajectories") or []
    horizon = max(float(route["completion_time"]) for route in trajectories)
    communication = solution.get("communication") or {}
    records = []
    for contact in communication.get("contacts", []):
        agents = tuple(int(value) for value in contact["agents"])
        effective = tuple(tuple(map(float, pair)) for pair in contact.get("effective", contact.get("raw", [])))
        records.append(ContactRecord(agents, effective, effective))
    if not records:
        records = extracted_contact_records(solution, result)
    elif len(records) != len(trajectories) * (len(trajectories) - 1) // 2:
        raise ValueError("Saved candidate has a partial pair-contact schedule")
    replay = sweep(len(trajectories), horizon, records, bound, relay_policy="full")
    return float(replay.peak_staleness)


def direct_contacts(solution: dict, result: dict, tolerance: float) -> bool:
    """Check saved contact events against exact extraction from saved trajectories."""
    threshold = result.get("communication_rssi_threshold")
    if threshold is None:
        return False
    trajectories = trajectory_objects(solution)
    horizon = max(row.completion_time for row in trajectories)
    actual = {tuple(map(int, row["agents"])): tuple(tuple(map(float, pair)) for pair in row.get("effective", row.get("raw", [])))
              for row in (solution.get("communication") or {}).get("contacts", [])}
    if not actual:
        return True  # Events are regenerated directly from the saved trajectory at this threshold.
    for first in range(len(trajectories)):
        for second in range(first + 1, len(trajectories)):
            expected = pair_contacts(trajectories[first], trajectories[second], horizon, float(threshold))
            saved = actual.get((first, second))
            if saved is None or len(saved) != len(expected):
                return False
            if any(abs(a - b) > tolerance for left, right in zip(saved, expected) for a, b in zip(left, right)):
                return False
    return len(actual) == len(trajectories) * (len(trajectories) - 1) // 2


def motion_checks(solution: dict, problem: dict, tolerance: float) -> bool:
    agents = problem.get("agents", [])
    routes = solution.get("routes", [])
    trajectories = solution.get("trajectories", [])
    lengths = solution.get("route_lengths") or []
    if not agents or len(routes) != len(agents) or len(trajectories) != len(agents) or len(lengths) != len(agents):
        return False
    for agent, route, trajectory, length in zip(agents, routes, trajectories, lengths):
        if float(length) > float(agent.get("distance_budget", math.inf)) + tolerance:
            return False
        speed = agent.get("velocity_axis_limit", [math.inf, math.inf])
        accel = agent.get("acceleration_axis_limit", [math.inf, math.inf])
        pieces = trajectory.get("pieces", [])
        if not pieces or abs(float(trajectory["completion_time"]) - sum(float(p["duration"]) for p in pieces)) > tolerance * 10:
            return False
        if abs(float(pieces[0].get("start_time", 0.0))) > tolerance * 10:
            return False
        if max(abs(float(pieces[0]["velocity"][axis]) - float(agent["initial_velocity"][axis])) for axis in (0, 1)) > tolerance * 100:
            return False
        if route and (max(abs(float(trajectory["start"]["position"][axis]) - float(route[0]["position"][axis])) for axis in (0, 1)) > tolerance * 100 or
                      max(abs(float(trajectory["end"]["position"][axis]) - float(route[-1]["position"][axis])) for axis in (0, 1)) > tolerance * 100):
            return False
        for piece in pieces:
            for axis in (0, 1):
                v0 = float(piece["velocity"][axis])
                v1 = v0 + float(piece["acceleration"][axis]) * float(piece["duration"])
                if max(abs(v0), abs(v1)) > float(speed[axis]) + tolerance * 10 or abs(float(piece["acceleration"][axis])) > float(accel[axis]) + tolerance * 10:
                    return False
        for left, right in zip(pieces, pieces[1:]):
            dt = float(left["duration"])
            if abs(float(right.get("start_time", 0.0)) - (float(left.get("start_time", 0.0)) + dt)) > tolerance * 100:
                return False
            position = [float(left["position"][axis]) + float(left["velocity"][axis]) * dt + .5 * float(left["acceleration"][axis]) * dt * dt for axis in (0, 1)]
            velocity = [float(left["velocity"][axis]) + float(left["acceleration"][axis]) * dt for axis in (0, 1)]
            if max(abs(position[axis] - float(right["position"][axis])) for axis in (0, 1)) > tolerance * 100 or max(abs(velocity[axis] - float(right["velocity"][axis])) for axis in (0, 1)) > tolerance * 100:
                return False
    return True


def extract_run(item: dict, deadline_factor: float, tolerance: float, off_filter_bound: float | None = None) -> tuple[dict, list[dict]]:
    job = item["job"]
    result = read_result(item["result_path"])
    if result.get("status") not in {None, "completed", "ok"}:
        raise ValueError(f"Non-completed result {item['result_path']}: {result.get('status')}")
    if job.get("variant") not in (None, "TOPICC-full") and job.get("kind", "topicc") == "topicc":
        return {}, []
    arm = job.get("regime")
    if arm not in {"C0", "C3", "Off"}:
        return {}, []
    config = result.get("config", {})
    problem = result.get("problem", {})
    tref = float(job.get("tref") or config.get("tref_seconds") or 0)
    if tref <= 0:
        raise ValueError(f"Missing positive Tref for {item['job_id']}")
    deadline = deadline_factor * tref
    if arm == "Off":
        bound = float(off_filter_bound) if off_filter_bound is not None else None
    elif arm == "C0":
        bound = 0.0
    else:
        bound = float(config.get("recurrence_bound", job.get("tc")))
    if arm == "Off" and bound is None:
        raise ValueError(f"No matching finite C3 age threshold for Off job {item['job_id']}")
    radius = job.get("radius", config.get("comm_range"))
    if radius is None:
        raise ValueError(f"Missing communication radius for {item['job_id']}")
    task_total = sum(float(task.get("reward", 0)) for task in problem.get("tasks", []))
    candidates = candidate_rows(result)
    assessed = []
    for candidate in candidates:
        row = candidate["row"]
        lengths = row.get("route_lengths") or row.get("actual_flown_lengths") or []
        motion_valid = bool(row.get("motion_budget_valid", (row.get("physical_metrics") or {}).get("budget_valid", False)))
        complete = bool(lengths) and len(lengths) == len(problem.get("agents", []))
        motion_valid = motion_valid and complete and motion_checks(row, problem, tolerance)
        completion_times = [float(value) for value in row.get("completion_times", [])]
        if not completion_times:
            completion_times = [float(route["completion_time"]) for route in row.get("trajectories", [])]
        mean_time = sum(completion_times) / len(completion_times) if completion_times else math.inf
        peak = replay_age(row, result, bound)
        contacts_verified = direct_contacts(row, result, max(tolerance, 2e-7))
        if not contacts_verified:
            raise ValueError(f"Saved contacts differ from direct trajectory extraction: {item['job_id']} {candidate['source']}:{candidate['source_index']}")
        native_peak = row.get("peak_staleness")
        if arm == "C3" and native_peak is not None and abs(float(native_peak) - peak) > max(1e-7, tolerance * 10):
            raise ValueError(f"Native C3 peak mismatch: {item['job_id']} {candidate['source']}:{candidate['source_index']}")
        age_eligible = bound is None or peak <= bound + tolerance
        physical = motion_valid
        eligible = physical and age_eligible
        deadline_eligible = eligible and mean_time <= deadline + tolerance * max(1.0, deadline)
        reward = float(row.get("reward", (row.get("physical_metrics") or {}).get("reward", 0.0)))
        assessed.append({
            "candidate_id": f"{candidate['source']}:{candidate['source_index']}",
            "source": candidate["source"], "row": row, "route_lengths": lengths,
            "motion_valid": motion_valid, "mean_time": mean_time,
            "peak": peak, "age_eligible": age_eligible, "physical": physical,
            "eligible": eligible, "deadline_eligible": deadline_eligible,
            "reward": reward, "q": reward / task_total if task_total > 0 else None,
        })
    physical_candidates = [candidate for candidate in assessed if candidate["physical"]]
    c3_count = sum(candidate["eligible"] for candidate in assessed)
    deadline_candidates = [candidate for candidate in assessed if candidate["deadline_eligible"]]
    best = max(deadline_candidates, key=lambda c: (c["reward"], -c["mean_time"], -max(c["route_lengths"])), default=None)
    meta = {
        "instance_id": job.get("instance_id"), "seed": job.get("seed"),
        "alpha": float(job.get("alpha", float(radius) / float(job.get("diameter", config.get("diameter", radius))))),
        "radius": float(radius), "arm": arm, "job_id": item["job_id"],
        "source_kind": job.get("source_kind") or item["entry"].get("source_kind") or ("reused_seed42" if job.get("seed") == 42 else "new_seed"),
        "reuse_status": job.get("reuse_status") or item["entry"].get("reuse_status") or ("validated_complete" if job.get("seed") == 42 else "new_job"),
        "revision": job.get("revision"), "artifact_path": str(item["result_path"]),
        "result_sha256": result_digest(item["result_path"]), "status": "completed_validated",
        "candidate_count": len(assessed), "physical_candidate_count": len(physical_candidates),
        "c3_age_eligible_count": c3_count, "deadline_eligible_count": len(deadline_candidates),
        "selected_candidate_id": best["candidate_id"] if best else None,
        "reward": best["reward"] if best else None, "total_reward": task_total or None,
        "normalized_reward": best["q"] if best else None,
        "mean_completion_time": best["mean_time"] if best else None,
        "deadline": deadline, "tref": tref,
        "route_lengths_json": json.dumps(best["route_lengths"], separators=(",", ":")) if best else None,
        "motion_valid": best["motion_valid"] if best else None,
        "native_feasible": best["row"].get("feasible") if best else None,
        "native_peak_age": best["row"].get("peak_staleness") if best else None,
        "replayed_peak_age": best["peak"] if best else None,
        "c3_age_eligible": best["age_eligible"] if best else None,
        "deadline_eligible": bool(best) if best else False,
        "selection_scope": "front+candidate_bank+dominated_archive+best_feasible_incumbent; exact route-and-trajectory duplicates removed",
    }
    audit = []
    for candidate in assessed:
        row = candidate["row"]
        route_key = json.dumps([row.get("routes"), row.get("trajectories")], sort_keys=True, separators=(",", ":"))
        audit.append({
            "instance_id": job.get("instance_id"), "seed": job.get("seed"),
            "alpha": meta["alpha"], "radius": float(radius), "arm": arm,
            "job_id": item["job_id"], "source_kind": meta["source_kind"], "reuse_status": meta["reuse_status"], "candidate_id": candidate["candidate_id"],
            "route_trajectory_sha256": hashlib.sha256(route_key.encode()).hexdigest(),
            "reward": candidate["reward"], "normalized_reward": candidate["q"],
            "mean_completion_time": candidate["mean_time"], "deadline": deadline,
            "route_lengths_json": json.dumps(candidate["route_lengths"], separators=(",", ":")),
            "motion_valid": candidate["motion_valid"], "physical_eligible": candidate["physical"],
            "replayed_peak_age": candidate["peak"], "age_bound": bound,
            "age_eligible": candidate["age_eligible"],
            "deadline_eligible": candidate["deadline_eligible"],
            "native_feasible": row.get("feasible"), "native_peak_age": row.get("peak_staleness"),
            "contact_events_revalidated": contacts_verified,
        })
    return meta, audit


def summarize_pairs(rows: list[dict]) -> tuple[list[dict], list[dict], list[dict]]:
    grouped = {(r["instance_id"], r["seed"], r["alpha"], r["arm"]): r for r in rows}
    pair_rows = []
    for key in sorted({(r["instance_id"], r["seed"], r["alpha"]) for r in rows}):
        base = {"instance_id": key[0], "seed": key[1], "alpha": key[2]}
        c3, off, c0 = (grouped.get((*key, arm)) for arm in ("C3", "Off", "C0"))
        for label, other in (("C3_minus_Off", off), ("C3_minus_C0", c0)):
            both = c3 and other and c3["normalized_reward"] is not None and other["normalized_reward"] is not None
            delta = c3["normalized_reward"] - other["normalized_reward"] if both else None
            pair_rows.append({**base, "comparison": label, "jointly_feasible": bool(both),
                              "delta_normalized_reward": delta,
                              "winner": "T" if both and abs(delta) <= 1e-12 else ("W" if both and delta > 0 else ("L" if both else None)),
                              "c3_reward": c3["normalized_reward"] if c3 else None,
                              "other_reward": other["normalized_reward"] if other else None,
                              "denominator_included": bool(both)})
    by_compare = defaultdict(list)
    for row in pair_rows:
        if row["denominator_included"]:
            by_compare[(row["comparison"], row["alpha"])].append(row)
    summary = []
    for (comparison, alpha), values in sorted(by_compare.items()):
        summary.append({"comparison": comparison, "alpha": alpha, "n_jointly_feasible": len(values),
                        "mean_delta_normalized_reward": sum(r["delta_normalized_reward"] for r in values) / len(values),
                        "wins": sum(r["winner"] == "W" for r in values),
                        "ties": sum(r["winner"] == "T" for r in values),
                        "losses": sum(r["winner"] == "L" for r in values)})
    # Paired seed-level interaction uses common R/D alpha across instances;
    # short radius is the lower alpha. Positive means the C3 advantage is
    # greater at short radius, matching the stated direction.
    interaction = []
    instances_seeds = sorted({(r["instance_id"], r["seed"]) for r in rows})
    alphas = sorted({float(r["alpha"]) for r in rows})
    if len(alphas) >= 2:
        short_alpha, long_alpha = alphas[0], alphas[-1]
        for instance, seed in instances_seeds:
            cells = [grouped.get((instance, seed, alpha, arm)) for alpha in (short_alpha, long_alpha) for arm in ("C3", "C0")]
            complete = all(cell and cell["normalized_reward"] is not None for cell in cells)
            delta = None
            if complete:
                short_delta = grouped[(instance, seed, short_alpha, "C3")]["normalized_reward"] - grouped[(instance, seed, short_alpha, "C0")]["normalized_reward"]
                long_delta = grouped[(instance, seed, long_alpha, "C3")]["normalized_reward"] - grouped[(instance, seed, long_alpha, "C0")]["normalized_reward"]
                delta = short_delta - long_delta
            interaction.append({"instance_id": instance, "seed": seed,
                                "short_alpha": short_alpha, "long_alpha": long_alpha,
                                "short_radius": grouped[(instance, seed, short_alpha, "C3")]["radius"] if grouped.get((instance, seed, short_alpha, "C3")) else None,
                                "long_radius": grouped[(instance, seed, long_alpha, "C3")]["radius"] if grouped.get((instance, seed, long_alpha, "C3")) else None,
                                "interaction_short_minus_long": delta,
                                "denominator_included": bool(complete)})
    interaction_values = [r["interaction_short_minus_long"] for r in interaction if r["denominator_included"]]
    return pair_rows, summary + ([{"comparison": "C3_minus_C0_short_minus_long_interaction",
                                   "alpha": f"{alphas[0]} vs {alphas[-1]}",
                                   "n_jointly_feasible": sum(r["denominator_included"] for r in interaction),
                                   "mean_delta_normalized_reward": sum(interaction_values) / len(interaction_values) if interaction_values else None,
                                   "wins": None, "ties": None, "losses": None}] if interaction else []), interaction


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", type=Path, required=True, help="Validated entries list or manifest/index JSON")
    parser.add_argument("--root", type=Path, default=ROOT, help="Root for relative artifact paths")
    parser.add_argument("--ledger", type=Path, help="Optional campaign job ledger")
    parser.add_argument("--selection", type=Path, help="Official selected-instance JSON; enables strict expected-cell coverage")
    parser.add_argument("--expected-seeds", default="42,19,31,53,71", help="Comma-separated seed grid when --selection is supplied; use 42 for the seed-42 interim")
    parser.add_argument("--output", type=Path, default=ROOT / "results/analysis/confirmatory-off-filter")
    parser.add_argument("--deadline-factor", type=float, default=1.5, help="Mean completion-time deadline / Tref")
    parser.add_argument("--tolerance", type=float, default=1e-9)
    parser.add_argument("--instance", action="append", help="Optional repeated instance ID filter for technical dry runs")
    args = parser.parse_args()
    if args.deadline_factor <= 0:
        parser.error("--deadline-factor must be positive")
    items, input_provenance = load_index(args.inputs, args.root, args.ledger)
    input_provenance["selection_path"] = str(args.selection) if args.selection else None
    input_provenance["selection_sha256"] = sha256(args.selection) if args.selection else None
    selected = []
    for item in items:
        if args.instance and item["job"].get("instance_id") not in args.instance:
            continue
        if item["job"].get("regime") not in {"C0", "C3", "Off"}:
            continue
        item["validation"] = validate_entry(item)
        selected.append(item)
    output_rows, candidate_audit_rows, sources, errors = [], [], [], []
    c3_bounds = {}
    for item in selected:
        job = item["job"]
        if job.get("regime") == "C3":
            key = (job.get("instance_id"), job.get("seed"), job.get("radius"), job.get("alpha"))
            config = job.get("config", {})
            c3_bounds[key] = float(config.get("tc", job.get("tc")))
    for item in selected:
        try:
            job = item["job"]
            key = (job.get("instance_id"), job.get("seed"), job.get("radius"), job.get("alpha"))
            row, candidate_audit = extract_run(item, args.deadline_factor, args.tolerance, c3_bounds.get(key))
            if row:
                output_rows.append(row)
                candidate_audit_rows.extend(candidate_audit)
                sources.append({
                    "job_id": item["job_id"], "instance_id": row["instance_id"], "seed": row["seed"],
                    "alpha": row["alpha"], "radius": row["radius"], "arm": row["arm"],
                    "source_kind": row["source_kind"], "reuse_status": row["reuse_status"],
                    "revision": row["revision"],
                    "artifact_dir": str(item["artifact_dir"]), "result_path": str(item["result_path"]),
                    "result_sha256": row["result_sha256"],
                    "validation_path": item["validation"].get("validation_path"),
                })
        except Exception as exc:
            errors.append({"job_id": item["job_id"], "result_path": str(item["result_path"]), "error": str(exc)})
    if errors:
        raise RuntimeError("Analysis stopped because a selected saved artifact could not be assessed: " + json.dumps(errors[:8]))
    pairs, summary, interaction = summarize_pairs(output_rows)
    out = args.output
    out.mkdir(parents=True, exist_ok=True)
    if args.selection:
        expected_instances = selected_instances(args.selection)
        if len(expected_instances) != 5:
            parser.error(f"official selection must contain exactly five instances, found {len(expected_instances)}")
        try:
            expected_seeds = sorted({int(value.strip()) for value in args.expected_seeds.split(",") if value.strip()})
        except ValueError as exc:
            parser.error(f"invalid --expected-seeds: {exc}")
        if not expected_seeds:
            parser.error("--expected-seeds must contain at least one integer")
        expected_alphas = [0.05, 0.50]
    else:
        expected_instances = sorted({str(row["instance_id"]) for row in output_rows})
        expected_seeds = sorted({int(row["seed"]) for row in output_rows})
        expected_alphas = sorted({float(row["alpha"]) for row in output_rows})
    coverage = make_coverage(output_rows, expected_instances, expected_seeds, expected_alphas)
    write_csv(out / "coverage.csv", coverage)
    missing = [row for row in coverage if row["status"] != "analyzed_validated"]
    if missing:
        raise RuntimeError(f"Expected cell grid incomplete: {len(missing)}/{len(coverage)} cells missing; see {out / 'coverage.csv'}")
    write_csv(out / "instance_arm_results.csv", output_rows, OUTPUT_COLUMNS)
    write_csv(out / "candidate_audit.csv", candidate_audit_rows)
    write_csv(out / "paired_results.csv", pairs)
    write_csv(out / "paired_summary.csv", summary)
    write_csv(out / "seed_interaction.csv", interaction)
    write_csv(out / "provenance.csv", sources)
    provenance = {
        "schema_version": 1, "analysis": "confirmatory_off_filter",
        "inputs": input_provenance, "deadline_factor_of_mean_completion_time_over_tref": args.deadline_factor,
        "age_tolerance_seconds": args.tolerance,
        "retention_scope": "front + candidate_bank + dominated_archive + best_feasible_incumbent; exact route-and-trajectory duplicates removed",
        "eligibility": "saved complete routes passing campaign motion_budget_valid and independent trajectory/budget checks; full-relay age replays at C0 (0), C3 finite bound, or matched finite C3 bound for Off; mean completion time <= 1.5 Tref",
        "contact_replay": "saved contact event schedules independently checked against exact pair_contacts extraction from each saved trajectory using the campaign result's RSSI threshold; campaign-pinned communication.sweep semantics verified by native C3 peak on C3 rows",
        "selected_jobs": len(selected), "analyzed_rows": len(output_rows), "candidate_audit_rows": len(candidate_audit_rows), "revisions": sorted({r["revision"] for r in output_rows if r.get("revision")}),
        "expected_grid": {"instances": expected_instances, "seeds": expected_seeds, "alphas": expected_alphas,
                          "arms": ["C0", "C3", "Off"], "cells": len(coverage),
                          "validated_cells": len(coverage) - len(missing)},
        "artifacts": sources,
    }
    (out / "provenance.json").write_text(json.dumps(provenance, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"output": str(out), "selected_jobs": len(selected), "rows": len(output_rows), "summary": summary}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
