"""Independent physical validation of registered campaign results."""

import json
import math
import sys
from pathlib import Path

from campaign_physics import audit


def native_solution(row, problem):
    points = [task["position"] for task in problem["tasks"]] + [problem["end"], problem["start"]]
    routes, trajectories = [], []
    for agent, path in enumerate(row["paths"]):
        route, pieces, elapsed = [], [], 0.0
        total = row["completion_times"][agent]
        speed = row["path_lengths"][agent] / total if total > 0 else 3
        for index, node in enumerate(path):
            kind = "START" if index == 0 else "END" if index == len(path) - 1 else "TASK"
            route.append({"kind": kind, "task_id": problem["tasks"][node]["id"] if kind == "TASK" else None, "position": points[node]})
        for start, end in zip(route, route[1:]):
            delta = [b - a for a, b in zip(start["position"], end["position"])]
            duration = math.hypot(*delta) / speed
            velocity = [value / duration for value in delta] if duration > 0 else [0, 0]
            pieces.append({"position": start["position"], "velocity": velocity, "acceleration": [0, 0], "duration": duration, "start_time": elapsed})
            elapsed += duration
        trajectories.append({"pieces": pieces, "completion_time": elapsed, "start": {"position": route[0]["position"], "velocity": [0, 0]}, "end": {"position": route[-1]["position"], "velocity": [0, 0]}})
        routes.append(route)
    return {"routes": routes, "trajectories": trajectories}


def validate(path):
    data = json.loads(path.read_text())
    algorithm = data.get("algorithm", "TOP-ICC")
    matched = algorithm == "TOPCC-matched"
    native = algorithm.startswith("TOPCC") and not matched
    problem = json.loads(Path(data["instance"]).read_text()) if "instance" in data else data["problem"]
    solutions = data.get("kinematic_solutions", []) if matched else data.get("solutions", []) if native else data.get("front", [])
    gamma = data.get("communication_rssi_threshold", -30 - 20 * math.log10(data.get("communication_range", 18)))
    tc = data.get("config", {}).get("recurrence_bound", 0)
    if tc in ("inf", "infinity"):
        tc = math.inf
    relay_policy = data.get("config", {}).get("relay_policy", "full")
    reports = []
    for index, solution in enumerate(solutions):
        row = audit(native_solution(solution, problem) if native else solution, problem, gamma, tc, allow_velocity_jumps=native, relay_policy=relay_policy)
        if tc == math.inf:
            row["recurrence_bound"] = "inf"
        row.update(index=index, feasible=row["motion_valid"] and row["budget_valid"] and row["cv"] <= 1e-7)
        reports.append(row)
    output = {"algorithm": algorithm, "relay_policy": relay_policy, "reports": reports, "validated_count": len(reports), "feasible_count": sum(row["feasible"] for row in reports)}
    (path.parent / "independent-validation.json").write_text(json.dumps(output, indent=2))
    return output


if __name__ == "__main__":
    target = Path(sys.argv[1])
    for path in [target] if target.is_file() else sorted(target.rglob("result.json")):
        report = validate(path)
        print(path, report["validated_count"], report["feasible_count"], flush=True)
