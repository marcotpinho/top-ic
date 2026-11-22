"""Explicitly convert an instance to the distance-budget schema.

The distance budget must be supplied by the caller; temporal budgets are never
implicitly reinterpreted.
"""

import argparse
import json
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--distance-budget", type=float, nargs="+", required=True)
    args = parser.parse_args()
    data = json.loads(args.source.read_text())
    if len(args.distance_budget) != len(data["agents"]):
        raise ValueError("one distance budget is required per agent")
    data["schema_version"] = 2
    data["budget_unit"] = "distance"
    for agent, budget in zip(data["agents"], args.distance_budget):
        agent.pop("time_budget", None)
        agent["distance_budget"] = budget
    args.destination.parent.mkdir(parents=True, exist_ok=True)
    args.destination.write_text(json.dumps(data, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
