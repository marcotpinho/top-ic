"""Mandatory mathematical gate for the registered campaign."""

import json
import sys
from dataclasses import asdict
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

from topcc.core.evaluation.communication import evaluate_communication
from topcc.core.evaluation.rssi import rssi, distance_at_rssi
from topcc.entities.motion.AgentTrajectory import AgentTrajectory
from topcc.entities.motion.MotionPiece import MotionPiece
from topcc.entities.motion.State import State
from campaign_physics import audit


def main():
    output = Path(sys.argv[1])
    output.mkdir(parents=True, exist_ok=True)
    gamma = rssi(5)
    checks = {"rssi_roundtrip": abs(distance_at_rssi(gamma) - 5) < 1e-10}
    records = {}
    for label, coordinates, expected in (("two_connected", (0, 4), True), ("two_disconnected", (0, 6), False), ("relay", (0, 4, 8), True)):
        trajectories = tuple(AgentTrajectory((MotionPiece((x, 0), (0, 0), (0, 0), 10, 0),), 10, State((x, 0), (0, 0)), State((x, 0), (0, 0))) for x in coordinates)
        result = evaluate_communication(trajectories, gamma, 0)
        problem = {"budget_unit": "distance", "tasks": [], "agents": [{"distance_budget": 1} for _ in coordinates]}
        solution = {"trajectories": [asdict(t) for t in trajectories], "routes": [[{"position": [x, 0], "kind": "START"}, {"position": [x, 0], "kind": "END"}] for x in coordinates]}
        external = audit(solution, problem, gamma)
        checks[label] = (result.peak_staleness <= 1e-12) == expected == external["continuous_network_connected"]
        records[label] = external
    checks["relay_separates_direct_network"] = records["relay"]["minimum_pair_rssi"] < gamma <= records["relay"]["minimum_network_rssi"] + 1e-7
    crossing = (
        AgentTrajectory((MotionPiece((0, 0), (1, 0), (0, 0), 10, 0),), 10, State((0, 0), (1, 0)), State((10, 0), (1, 0))),
        AgentTrajectory((MotionPiece((10, 0), (-1, 0), (0, 0), 10, 0),), 10, State((10, 0), (-1, 0)), State((0, 0), (-1, 0))),
    )
    measured = evaluate_communication(crossing, gamma, 0)
    checks["continuous_crossing_intervals"] = all(abs(a - b) < 1e-7 for a, b in zip(measured.contacts[0].raw[0], (2.5, 7.5)))
    checks["crossing_peak_age"] = abs(measured.peak_staleness - 2.5) < 1e-7
    from topcc.core.problem.environment import load_problem_instance
    from topcc.entities.routing.Visit import Visit
    from topcc.entities.routing.Solution import Solution
    from topcc.core.routing.benchmark import decode_structural
    from topcc.entities.evaluation.Evaluator import Evaluator
    from topcc.entities.problem.Config import Config

    problem = load_problem_instance("maps/chao/official-C1.json")
    routes = tuple((Visit(f"{m}:s", "START", problem.start, problem.initial_velocities[m]), Visit(f"{m}:task", "TASK", problem.tasks[0].position, problem.initial_velocities[m], problem.tasks[0].id), Visit(f"{m}:e", "END", problem.end, problem.initial_velocities[m])) for m in range(problem.num_agents))
    decoded = decode_structural(Solution(routes), problem)
    scored = Evaluator(problem, Config(comm_range=5, objective_mode="reward_length")).evaluate(decoded)
    checks["distance_budget_and_objective"] = scored.evaluation.motion_budget_valid == problem.budgets_satisfied(decoded.routes, scored.evaluation.completion_times) and abs(scored.objectives[1] - max(problem.route_lengths(decoded.routes))) < 1e-9
    from topcc.core.problem.environment import problem_from_dict, problem_to_dict
    from topcc.core.application.solver import solution_to_dict

    fixture = {"schema_version": 2, "budget_unit": "distance", "name": "constructive-moving-relay", "start": [0, 0], "end": [20, 0], "tasks": [{"id": f"lane-{agent}", "position": [10, y], "reward": 1} for agent, y in enumerate((-4, 0, 4))], "agents": [{"distance_budget": 30, "initial_velocity": [1, 0], "velocity_axis_limit": [3, 3], "acceleration_axis_limit": [1.5, 1.5]} for _ in range(3)]}
    relay_problem = problem_from_dict(fixture)
    relay_routes = tuple((Visit(f"{m}:s", "START", relay_problem.start, (1, 0)), Visit(f"{m}:t", "TASK", task.position, (1, 0), task.id), Visit(f"{m}:e", "END", relay_problem.end, (1, 0))) for m, task in enumerate(relay_problem.tasks))
    relay_solution = Evaluator(relay_problem, Config(comm_range=5, recurrence_bound=0)).evaluate(Solution(relay_routes))
    serialized = solution_to_dict(relay_solution)
    external_relay = audit(serialized, fixture, gamma)
    checks["moving_KOP_relay_budget"] = external_relay["motion_valid"] and external_relay["budget_valid"] and external_relay["continuous_network_connected"] and external_relay["minimum_pair_rssi"] < gamma <= external_relay["minimum_network_rssi"] + 1e-7
    (output / "constructive-moving-relay.json").write_text(json.dumps({"problem": fixture, "solution": serialized, "audit": external_relay}, indent=2))
    report = {"valid": all(checks.values()), "checks": checks, "cases": records}
    (output / "rssi-equivalence.json").write_text(json.dumps(report, indent=2))
    (output / "validation-report.md").write_text("# E0 mathematical validation\n\n" + json.dumps(checks, indent=2) + "\n\nReproduce: `.venv/bin/python scripts/campaign_e0.py " + str(output) + "`\n")
    import re

    template = Path("docs/templates/README.md").read_text()
    template = template.replace("{MAP_NAME}", "E0 deterministic physical fixtures").replace("{RUN_LABEL}", "RSSI, connectivity, relay, budget gate")
    template = re.sub(r"\{[A-Z_]+\}", "see validation-report.md and rssi-equivalence.json", template)
    (output / "README.md").write_text(template + "\nReproduce: `.venv/bin/python scripts/campaign_e0.py " + str(output) + "`\n")
    fig, ax = plt.subplots()
    for i, (key, row) in enumerate(records.items()):
        ax.plot([row["minimum_pair_rssi"], row["minimum_network_rssi"]], [i, i], marker="o", label=key)
    ax.axvline(gamma, color="black", linestyle="--")
    ax.set(xlabel="RSSI (dBm)", yticks=range(len(records)), yticklabels=list(records))
    fig.tight_layout()
    fig.savefig(output / "direct-vs-network-rssi.png")
    fig.savefig(output / "contact-timeline.png")
    print(json.dumps({"valid": report["valid"], "checks": checks}))
    return 0 if report["valid"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
