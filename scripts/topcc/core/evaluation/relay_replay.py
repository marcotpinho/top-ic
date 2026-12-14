"""Offline replay of saved contact schedules under each communication policy."""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from statistics import median

from ...entities.evaluation.ContactRecord import ContactRecord
from ..application.result_io import read_result
from .communication import sweep

POLICIES = ("direct", "simultaneous", "full")


def replay_policies(solution: dict, recurrence_bound: float | None) -> dict:
    trajectories = solution.get("trajectories") or []
    communication = solution.get("communication") or {}
    if not trajectories:
        raise ValueError("Saved solution has no trajectories")
    horizon = max(float(row["completion_time"]) for row in trajectories)
    records = []
    for contact in communication.get("contacts", []):
        agents = tuple(int(value) for value in contact["agents"])
        raw = tuple(tuple(map(float, row)) for row in contact.get("raw", []))
        effective = tuple(
            tuple(map(float, row))
            for row in contact.get("effective", contact.get("raw", []))
        )
        records.append(ContactRecord(agents, raw, effective))
    return {
        name: sweep(
            len(trajectories), horizon, records, recurrence_bound,
            relay_policy=name, track_indirect_updates=True,
        )
        for name in POLICIES
    }


def replay_solution(solution: dict, recurrence_bound: float | None) -> dict:
    policies = replay_policies(solution, recurrence_bound)
    full = policies["full"]
    direct_dependent = []
    temporal_dependent = []
    for receiver, row in enumerate(full.pair_peaks):
        for source, full_peak in enumerate(row):
            if source == receiver:
                continue
            direct_peak = policies["direct"].pair_peaks[receiver][source]
            simultaneous_peak = policies["simultaneous"].pair_peaks[receiver][source]
            if direct_peak - full_peak > 1e-9:
                direct_dependent.append([source, receiver, direct_peak, full_peak])
            if simultaneous_peak - full_peak > 1e-9:
                temporal_dependent.append([source, receiver, simultaneous_peak, full_peak])
    output = {}
    for name, value in policies.items():
        output[name] = {
            "peak_age": value.peak_staleness,
            "feasible": recurrence_bound is None or value.peak_staleness <= recurrence_bound + 1e-9,
            "pair_peaks": value.pair_peaks,
        }
    output["relay_evidence"] = {
        "indirect_clock_updates": len(full.indirect_clock_updates),
        "indirect_update_events": full.indirect_clock_updates,
        "simultaneous_indirect_updates": sum(
            update[2] == "simultaneous" for update in full.indirect_clock_updates
        ),
        "temporal_indirect_updates": sum(
            update[2] == "temporal" for update in full.indirect_clock_updates
        ),
        "maximum_contact_graph_hops": max(
            (
                update[5]
                for update in full.indirect_clock_updates
                if update[2] == "simultaneous" and update[5] is not None
            ),
            default=0,
        ),
        "direct_dependent_pairs": direct_dependent,
        "temporal_dependent_pairs": temporal_dependent,
    }
    return output


def replay_result(path: Path) -> dict:
    data = read_result(path)
    tc = data.get("config", {}).get("recurrence_bound")
    if tc in ("inf", "infinity", math.inf):
        tc = None
    elif tc is not None:
        tc = float(tc)
    reports = [
        {"solution_index": index, **replay_solution(solution, tc)}
        for index, solution in enumerate(data.get("front", []))
    ]
    return {
        "schema_version": 1,
        "source_result": str(path),
        "source_relay_policy": data.get("config", {}).get("relay_policy", "full"),
        "recurrence_bound": tc if tc is not None else "inf",
        "solutions": reports,
    }


def _relay_team_size(job: dict) -> int:
    if job.get("variant") != "TOPICC-full" or job.get("regime") not in ("C1", "C2", "C3"):
        return 0
    try:
        return int(job.get("instance_id", "").split(".")[1])
    except (IndexError, ValueError):
        return 0


def replay_entry_rows(job: dict, result: dict) -> list[dict]:
    """Replay feasible archive entries of a saved C1–C3 Chao job."""
    agents = _relay_team_size(job)
    if agents < 3:
        return []
    rows = []
    instance = job["instance_id"]
    regime = job["regime"]
    tc = result.get("config", {}).get("recurrence_bound", job.get("tc"))
    if tc in ("inf", "infinity"):
        tc = None
    elif tc is not None:
        tc = float(tc)
    alpha = job.get("alpha")
    for index, solution in enumerate(result.get("front", [])):
        if not solution.get("feasible"):
            continue
        policies = replay_solution(solution, tc)
        peaks = {name: policies[name]["peak_age"] for name in POLICIES}
        evidence = policies["relay_evidence"]
        rows.append({
            "instance_id": instance,
            "agents": agents,
            "alpha": alpha,
            "regime": regime,
            "job_id": job["job_id"],
            "solution_index": index,
            "recurrence_bound": tc,
            "source_reward": solution.get("reward"),
            **{f"{name}_peak": value for name, value in peaks.items()},
            "direct_fails": tc is not None and peaks["direct"] > tc + 1e-9,
            "simultaneous_fails": tc is not None and peaks["simultaneous"] > tc + 1e-9,
            "full_feasible": tc is None or peaks["full"] <= tc + 1e-9,
            "indirect_clock_updates": evidence["indirect_clock_updates"],
            "simultaneous_indirect_updates": evidence["simultaneous_indirect_updates"],
            "temporal_indirect_updates": evidence["temporal_indirect_updates"],
            "direct_dependent_pairs": len(evidence["direct_dependent_pairs"]),
            "temporal_dependent_pairs": len(evidence["temporal_dependent_pairs"]),
        })
    return rows


def summarize_replay(rows: list[dict]) -> list[dict]:
    groups = {}
    for row in rows:
        key = (row["alpha"], row["agents"])
        group = groups.setdefault(key, {"instances": set(), "jobs": set(), "rows": []})
        group["instances"].add(row["instance_id"])
        group["jobs"].add(row["job_id"])
        group["rows"].append(row)
    summary = []
    for (alpha, agents), group in sorted(groups.items()):
        values = group["rows"]
        direct_deltas = [r["direct_peak"] - r["full_peak"] for r in values]
        simultaneous_deltas = [r["simultaneous_peak"] - r["full_peak"] for r in values]
        summary.append({
            "alpha": alpha,
            "agents": agents,
            "instances": len(group["instances"]),
            "runs": len(group["jobs"]),
            "entries": len(values),
            "indirect_entries": sum(r["indirect_clock_updates"] > 0 for r in values),
            "direct_fails": sum(r["direct_fails"] for r in values),
            "simultaneous_fails": sum(r["simultaneous_fails"] for r in values),
            "median_direct_to_full": median(direct_deltas),
            "max_direct_to_full": max(direct_deltas),
            "max_simultaneous_to_full": max(simultaneous_deltas),
        })
    return summary


def replay_inputs_manifest(path: Path) -> dict:
    """Replay every qualifying saved result named in a historical cohort manifest."""
    entries = json.loads(path.read_text())
    root = path.resolve().parents[3]
    rows = []
    for entry in entries:
        job = entry["job"]
        if _relay_team_size(job) < 3:
            continue
        result_path = root / entry["path"] / "result.json"
        rows.extend(replay_entry_rows(job, read_result(result_path)))
    summary = summarize_replay(rows)
    return {"schema_version": 1, "inputs_manifest": str(path), "entry_count": len(rows), "summary": summary, "entries": rows}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("result", type=Path, nargs="?", help="Saved TOP-ICC result.json")
    parser.add_argument("--inputs-json", type=Path, help="Replay a saved cohort inputs.json manifest")
    parser.add_argument("--output", type=Path, help="Output JSON path (default: stdout)")
    args = parser.parse_args()
    if bool(args.result) == bool(args.inputs_json):
        parser.error("provide either RESULT or --inputs-json")
    report = replay_inputs_manifest(args.inputs_json) if args.inputs_json else replay_result(args.result)
    rendered = json.dumps(report, indent=2, allow_nan=False) + "\n"
    if args.output:
        args.output.write_text(rendered)
    else:
        print(rendered, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
