import argparse
import json
import platform
import re
import shlex
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

from topcc.core.evaluation.aggregated_connectivity import (
    evaluate_time_aggregated_connectivity,
)
from topcc.core.evaluation.communication import sweep
from topcc.entities.evaluation.ContactRecord import ContactRecord


POLICIES = ("direct", "simultaneous", "full")
DEFINITION_SOURCE = "https://www.roboticsproceedings.org/rss22/p043.pdf"


def _record(pair, intervals):
    values = tuple(tuple(value) for value in intervals)
    return ContactRecord(pair, values, values)


def _result(num_agents, horizon, contacts):
    return {
        policy: sweep(num_agents, horizon, contacts, float("inf"), policy)
        for policy in POLICIES
    }


def build_fixtures():
    temporal_contacts = [
        _record((0, 1), [(1.0, 2.0)]),
        _record((1, 2), [(3.0, 4.0)]),
    ]
    simultaneous_contacts = [
        _record((0, 1), [(1.0, 2.0)]),
        _record((1, 2), [(1.0, 2.0)]),
    ]
    ordered_contacts = [
        _record((0, 1), [(1.0, 1.0)]),
        _record((1, 2), [(2.0, 2.0)]),
    ]
    tangent_contacts = [_record((0, 1), [(2.0, 2.0)])]
    temporal = _result(3, 5.0, temporal_contacts)
    simultaneous = _result(3, 4.0, simultaneous_contacts)
    ordered = _result(3, 3.0, ordered_contacts)
    tangent = _result(2, 4.0, tangent_contacts)
    aggregate_order = evaluate_time_aggregated_connectivity(
        3, 3.0, ordered_contacts, 3.0
    )
    aggregate_tangent = evaluate_time_aggregated_connectivity(
        2, 4.0, tangent_contacts, 2.0
    )
    assert temporal["full"].final_clock[2][0] > 0
    assert temporal["direct"].final_clock[2][0] == 0
    assert temporal["simultaneous"].final_clock[2][0] == 0
    assert simultaneous["direct"].final_clock[2][0] == 0
    assert simultaneous["simultaneous"].final_clock[2][0] > 0
    assert simultaneous["full"].final_clock[2][0] > 0
    assert aggregate_order["connected_for_all_full_windows"] is True
    assert ordered["full"].final_clock[0][2] == 0
    assert ordered["full"].final_clock[2][0] > 0
    tangent_event = next(row for row in tangent["full"].history if row[0] == 2.0)
    assert tangent_event[1] > tangent_event[2]
    assert aggregate_tangent["connected_for_all_full_windows"] is True
    return {
        "schema_version": 1,
        "definition_source": DEFINITION_SOURCE,
        "definition_numbers": [2, 3],
        "relay_policies": list(POLICIES),
        "fixtures": {
            "sequential_temporal_relay": {
                "num_agents": 3,
                "horizon": 5.0,
                "contacts": [
                    {"agents": [0, 1], "intervals": [[1.0, 2.0]]},
                    {"agents": [1, 2], "intervals": [[3.0, 4.0]]},
                ],
                "policy_results": {
                    policy: {
                        "peak_staleness": result.peak_staleness,
                        "final_clock": result.final_clock,
                        "pair_peaks": result.pair_peaks,
                    }
                    for policy, result in temporal.items()
                },
            },
            "simultaneous_component_relay": {
                "num_agents": 3,
                "horizon": 4.0,
                "contacts": [
                    {"agents": [0, 1], "intervals": [[1.0, 2.0]]},
                    {"agents": [1, 2], "intervals": [[1.0, 2.0]]},
                ],
                "policy_results": {
                    policy: {
                        "peak_staleness": result.peak_staleness,
                        "final_clock": result.final_clock,
                        "pair_peaks": result.pair_peaks,
                    }
                    for policy, result in simultaneous.items()
                },
            },
            "aggregate_connected_order_adverse": {
                "num_agents": 3,
                "horizon": 3.0,
                "contacts": [
                    {"agents": [0, 1], "intervals": [[1.0, 1.0]]},
                    {"agents": [1, 2], "intervals": [[2.0, 2.0]]},
                ],
                "liu_window_length": 3.0,
                "time_aggregated": aggregate_order,
                "full_final_clock": ordered["full"].final_clock,
                "unavailable_direction": {"source": 2, "receiver": 0},
            },
            "closed_boundary_tangential_contact": {
                "num_agents": 2,
                "horizon": 4.0,
                "contacts": [{"agents": [0, 1], "intervals": [[2.0, 2.0]]}],
                "liu_window_length": 2.0,
                "time_aggregated": aggregate_tangent,
                "full_history_at_contact": tangent_event,
            },
        },
    }


def _write_readme(output_dir: Path, command: list[str]) -> None:
    template = (Path(__file__).resolve().parents[1] / "docs/templates/README.md").read_text()
    values = {
        "MAP_NAME": "Synthetic contact fixtures",
        "RUN_LABEL": "E4 relay and Liu aggregation checks",
        "INSTANCE_PATH": "synthetic fixtures in result.json",
        "INSTANCE_LINK": "result.json",
        "INSTANCE_SHA256": "not applicable",
        "UNITS": "seconds and abstract agent IDs",
        "MAP_BOUNDS_OR_SIZE": "not applicable",
        "AGENT_COUNT": "2 or 3 by fixture",
        "START_POSITIONS": "not applicable",
        "END_POSITIONS": "not applicable",
        "INITIAL_VELOCITIES": "not applicable",
        "VELOCITY_LIMITS": "not applicable",
        "ACCELERATION_LIMITS": "not applicable",
        "VELOCITY_HEADINGS": "not applicable",
        "SPEED_FRACTIONS": "not applicable",
        "BUDGETS_SECONDS": "not applicable",
        "TASK_COUNT": "0",
        "TOTAL_REWARD": "0",
        "REWARD_RULE": "not applicable",
        "COMMUNICATION_RANGE": "encoded as closed contact intervals",
        "DISTANCE_UNITS": "not applicable",
        "HANDSHAKE_TIME": "zero-duration intervals represent tangencies",
        "RECURRENCE_BOUND": "infinity for policy fixtures",
        "COLLISION_RULES": "not modeled",
        "MOTION_RULES": "not modeled",
        "OTHER_ASSUMPTIONS": "fixtures validate contact-time semantics only",
        "ALGORITHM": "deterministic E4 fixtures",
        "SEED": "not applicable",
        "TIME_CAP_SECONDS": "not applicable",
        "EVALUATION_CAP": "not applicable",
        "ITERATION_CAP": "not applicable",
        "HV_THRESHOLD": "not applicable",
        "MAX_NEIGHBORHOOD_PASSES": "not applicable",
        "FREE_SEGMENT_RADIUS": "not applicable",
        "EPSILON_WIDTHS": "not applicable",
        "HV_REFERENCE_POINT": "not applicable",
        "HV_SCALES": "not applicable",
        "WAYPOINT_STEPS": "not applicable",
        "VELOCITY_SEGMENT_LENGTHS": "not applicable",
        "MAX_FREE_WAYPOINTS": "not applicable",
        "NEIGHBORHOOD_CANDIDATES": "not applicable",
        "DISABLED_NEIGHBORHOODS": "not applicable",
        "STATUS": "validated",
        "ELAPSED_SECONDS": "<1",
        "EVALUATION_COUNT": "not applicable",
        "OUTER_ITERATION_COUNT": "not applicable",
        "NEIGHBORHOOD_PASS_COUNTS": "not applicable",
        "ARCHIVE_SIZE": "not applicable",
        "TC_FEASIBLE_ARCHIVE_SIZE": "not applicable",
        "BEST_FEASIBLE_REWARD": "not applicable",
        "BEST_FEASIBLE_MEAN_TIME": "not applicable",
        "BEST_FEASIBLE_DELTA": "not applicable",
        "FINAL_HYPERVOLUME": "not applicable",
        "POOL_BASE_FRACTION": "not applicable",
        "POOL_TO_FRONT": "not applicable",
        "POOL_TO_FRONT_FROM_REPAIR": "not applicable",
        "REPAIR_CALLS": "not applicable",
        "REPAIR_REDUCED": "not applicable",
        "REPAIR_ZEROED": "not applicable",
        "REPAIR_FRONT_ENTRIES": "not applicable",
        "MEAN_TASK_JACCARD": "not applicable",
        "CONCISE_EVIDENCE_BASED_OBSERVATIONS": "all three relay policies and both closed-window fixtures passed",
        "RELEVANT_LIMITATIONS_OR_NONE": "synthetic contacts do not test trajectory generation",
        "RESULT_JSON": "result.json",
        "RESULT_JSON_LINK": "result.json",
        "BEST_PATH_PLOT": "not generated",
        "BEST_PATH_LINK": "result.json",
        "PARETO_PLOT": "not generated",
        "PARETO_LINK": "result.json",
        "DELTA_PLOT": "not generated",
        "DELTA_LINK": "result.json",
        "PARETO_EVOLUTION_PLOT": "not generated",
        "PARETO_EVOLUTION_LINK": "result.json",
        "NEIGHBORHOOD_LOG": "run.log",
        "NEIGHBORHOOD_LOG_LINK": "run.log",
        "GIT_COMMIT": "recorded in run-info.json",
        "PATCH_OR_NONE": "working tree changes recorded by the parent run",
        "PYTHON_VERSION": sys.version.split()[0],
        "DEPENDENCY_SOURCE_OR_LOCKFILE": "pyproject.toml",
        "OPERATING_SYSTEM": platform.platform(),
        "REPRODUCE_SCRIPT": "reproduce.sh",
        "REPRODUCE_SCRIPT_LINK": "reproduce.sh",
        "REPRODUCE_COMMAND": shlex.join(command),
        "PLOT_COMMAND": "not applicable; fixtures produce no plots",
        "VALIDATION_COMMAND_AND_OUTCOME_OR_NOT_RUN": "fixture assertions passed",
        "DETERMINISM_AND_RUNTIME_VARIABILITY_NOTE": "deterministic synthetic inputs; runtime is incidental",
    }
    for key, value in values.items():
        template = template.replace("{" + key + "}", value)
    readme = template
    readme += (
        "\n## E4 relay fixture validation\n\n"
        "The fixtures cover sequential temporal relay, relay within an instantaneous connected component, "
        "an aggregate-connected order-adverse contact sequence, and a closed-boundary tangency. "
        "The aggregate criterion checks every full closed sliding window by evaluating event boundaries "
        "and one point in each interval between events.\n\n"
        f"Definition source: {DEFINITION_SOURCE}.\n\n"
        "Reproduce from the repository root:\n\n"
        f"```sh\n{shlex.join(command)}\n```\n"
    )
    readme = re.sub(
        r"^- \*\*Artifacts:\*\*.*$",
        "- **Artifacts:** [result.json](result.json); [run-info.json](run-info.json); [run.log](run.log); [reproduce.sh](reproduce.sh); README.md.",
        readme,
        flags=re.MULTILINE,
    )
    readme = re.sub(
        r"^- \*\*Neighborhood execution log:\*\*.*$",
        "- **Execution log:** [run.log](run.log), recording fixture status and validated cases.",
        readme,
        flags=re.MULTILINE,
    )
    (output_dir / "README.md").write_text(readme)


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate E4 relay policies and temporal-aggregation fixtures")
    parser.add_argument("--output-dir", required=True, type=Path)
    args = parser.parse_args()
    output_dir = args.output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    command = [
        ".venv/bin/python",
        "scripts/e4_relay_fixtures.py",
        "--output-dir",
        str(args.output_dir),
    ]
    started = datetime.now(UTC).isoformat()
    result = build_fixtures()
    result_path = output_dir / "result.json"
    result_path.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    finished = datetime.now(UTC).isoformat()
    run_info = {
        "schema_version": 1,
        "repository_revision": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=Path(__file__).resolve().parents[1], text=True
        ).strip(),
        "started_utc": started,
        "finished_utc": finished,
        "command": command,
        "python_version": sys.version,
        "platform": platform.platform(),
        "status": "validated",
        "result_file": result_path.name,
    }
    (output_dir / "run-info.json").write_text(json.dumps(run_info, indent=2) + "\n")
    (output_dir / "reproduce.sh").write_text(
        "#!/bin/sh\nset -eu\ncd \"$(dirname \"$0\")/../../..\"\n"
        + shlex.join(command)
        + "\n"
    )
    (output_dir / "run.log").write_text(
        json.dumps(
            {
                "status": "validated",
                "relay_policies": result["relay_policies"],
                "fixture_names": sorted(result["fixtures"]),
            },
            indent=2,
        )
        + "\n"
    )
    _write_readme(output_dir, command)
    print(json.dumps({"status": "validated", "output": str(output_dir)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
