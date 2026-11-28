import argparse
import json
import math
from pathlib import Path

from campaign_physics import audit
from topcc.core.evaluation.aggregated_connectivity import (
    evaluate_time_aggregated_connectivity,
)
from topcc.entities.evaluation.ContactRecord import ContactRecord


def _contacts(solution):
    communication = solution.get("communication") or {}
    return tuple(
        ContactRecord(
            tuple(row["agents"]),
            tuple(tuple(interval) for interval in row["raw"]),
            tuple(tuple(interval) for interval in row["effective"]),
        )
        for row in communication.get("contacts", [])
    )


def validate(path: Path, window_length: float, output: Path) -> dict:
    data = json.loads(path.read_text())
    problem = data["problem"]
    config = data.get("config", {})
    tc = config.get("recurrence_bound", 0)
    if tc in ("inf", "infinity"):
        tc = math.inf
    gamma = data["communication_rssi_threshold"]
    solutions = list(data.get("front", []))
    incumbent = data.get("best_feasible_incumbent")
    if incumbent is not None and all(incumbent["routes"] != row["routes"] for row in solutions):
        solutions.append(incumbent)
    reports = []
    for index, solution in enumerate(solutions):
        horizon = max(solution["completion_times"])
        aggregate = evaluate_time_aggregated_connectivity(
            len(solution["trajectories"]),
            horizon,
            _contacts(solution),
            window_length,
        )
        temporal = audit(
            solution,
            problem,
            gamma,
            tc,
            relay_policy="full",
        )
        reports.append(
            {
                "solution_index": index,
                "source_reward": solution["reward"],
                "time_aggregated": aggregate,
                "temporal_full": {
                    "peak_staleness": temporal["peak_staleness"],
                    "cv": temporal["cv"],
                    "feasible_at_tc": temporal["cv"] <= 1e-7,
                },
            }
        )
    result = {
        "schema_version": 1,
        "source_result": str(path),
        "definition_source": "https://roboticsproceedings.org/rss22/p043.pdf",
        "definition_numbers": [2, 3],
        "window_boundary": "closed",
        "window_length": window_length,
        "window_domain": "[s,s+w] subset [0,T]",
        "solutions_checked": len(reports),
        "reports": reports,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description="Compare time-aggregated union connectivity with temporal relay")
    parser.add_argument("result", type=Path)
    parser.add_argument("--window-length", required=True, type=float)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    output = args.output or args.result.with_name("aggregation-validation.json")
    report = validate(args.result, args.window_length, output)
    print(json.dumps({"output": str(output), "solutions": report["solutions_checked"], "window_length": args.window_length}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
