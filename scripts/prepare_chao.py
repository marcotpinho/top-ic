"""Convert a Chao text instance to the explicit TOP-ICC distance schema."""

import argparse
import json
from pathlib import Path


def read_map(path: Path):
    lines = path.read_text().splitlines()
    count = int(lines[0].split()[1])
    agents = int(lines[1].split()[1])
    budget = float(lines[2].split()[1])
    points = [tuple(map(float, line.split()[:3])) for line in lines[3:] if len(line.split()) >= 3]
    if len(points) != count:
        raise ValueError(f"Declared {count} vertices but found {len(points)}: not an original validated Chao instance")
    if len(points) < 2 or points[0][2] != 0 or points[-1][2] != 0:
        raise ValueError("expected a zero-reward depot row")
    if points[-1][2] == 0:
        end = points[-1]
        task_points = points[1:-1]
    else:
        end = points[0]
        task_points = points[1:]
    return count, agents, budget, points[0], end, task_points


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--velocity", type=float, default=3.0)
    parser.add_argument("--acceleration", type=float, default=1.5)
    args = parser.parse_args()
    count, agents, budget, start, end, task_points = read_map(args.source)
    tasks = [{"id": f"chao-{i:03d}", "position": [x, y], "reward": reward} for i, (x, y, reward) in enumerate(task_points, 1)]
    payload = {
        "schema_version": 2,
        "budget_unit": "distance",
        "name": f"chao-{args.source.stem}",
        "start": list(start[:2]),
        "end": list(end[:2]),
        "tasks": tasks,
        "agents": [{"distance_budget": budget, "velocity_axis_limit": [args.velocity, args.velocity], "acceleration_axis_limit": [args.acceleration, args.acceleration], "initial_velocity": [0, 0]} for _ in range(agents)],
        "source_metadata": {"format": "Chao text", "declared_task_count": count, "source_file": str(args.source)},
    }
    args.destination.parent.mkdir(parents=True, exist_ok=True)
    args.destination.write_text(json.dumps(payload, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
