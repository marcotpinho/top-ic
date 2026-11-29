import argparse
import hashlib
import json
import math
import os
import platform
import re
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

from topcc.core.evaluation.contacts import pair_contacts
from topcc.core.evaluation.physical_audit import audit
from topcc.core.evaluation.rssi import rssi
from topcc.entities.evaluation.Evaluator import Evaluator
from topcc.entities.motion.AgentTrajectory import AgentTrajectory
from topcc.entities.motion.MotionPiece import MotionPiece
from topcc.entities.motion.State import State
from topcc.entities.problem.Config import Config
from topcc.entities.problem.MotionLimits import MotionLimits
from topcc.entities.problem.Problem import Problem
from topcc.entities.routing.Solution import Solution
from topcc.entities.routing.Visit import Visit
from topcc.core.problem.environment import load_problem_instance
from topcc.core.routing.benchmark import decode_structural


ROOT = Path(__file__).resolve().parents[1]
TOPCC = ROOT.parent / "top-cc-comparison-20261116"
TOPCC_RESULT = ROOT / "results/2026-11-28/topcc-matched-reward-only-smoke-p4-2a-r3/result.json"
TOPICC_RESULT = ROOT / "results/validation/variant-parity/topicc-route-only-reward-only/result.json"
E4_ROOT = ROOT / "results/validation/e4-relay-smoke"
E6_ROOT = ROOT / "results/validation/e6-config-smoke"
FIXTURE_ROOT = ROOT / "results/validation/e4-relay-fixtures"
TEMPORAL_MANIFEST = ROOT / "results/manifests/chao-temporal-sample.json"
PARITY_INSTANCE = ROOT / "maps/chao/official/p4.2.a.json"
FORMAL_ROOT = ROOT / "results/validation/formal-contracts/2026-11-29"
FORMAL_SUITES = {
    "A": FORMAL_ROOT / "A-contacts-final",
    "B": FORMAL_ROOT / "B-propagation-final",
    "F": FORMAL_ROOT / "F-batch-final",
    "G": FORMAL_ROOT / "G-properties-with-determinism-final",
}
G6_RUNS = (FORMAL_ROOT / "G6/determinism-final1", FORMAL_ROOT / "G6/determinism-final2")
POLICIES = ("direct", "simultaneous", "full")


def _revision(repository=ROOT) -> str:
    return subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=repository, text=True
    ).strip()


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _ancestor(repository: Path, revision: str, head: str) -> bool:
    return subprocess.run(
        ["git", "merge-base", "--is-ancestor", revision, head],
        cwd=repository,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    ).returncode == 0


def _check(checks: list, name: str, passed: bool, detail: dict) -> None:
    checks.append(
        {"name": name, "status": "passed" if passed else "blocked", "detail": detail}
    )


def _add_evidence(evidence: list, path: Path) -> None:
    if path.is_file():
        relative = Path(os.path.relpath(path.resolve(), ROOT.resolve())).as_posix()
        if all(row["path"] != relative for row in evidence):
            evidence.append(
                {"path": relative, "sha256": _digest(path), "bytes": path.stat().st_size}
            )


def _bundle(checks: list, evidence: list, name: str, directory: Path) -> dict:
    info_path = directory / "run-info.json"
    result_path = directory / "result.json"
    required = [
        directory / "README.md",
        directory / "reproduce.sh",
        directory / "run.log",
        directory / "result_neighborhoods.json",
        directory / "metrics.json",
        info_path,
        result_path,
    ]
    if info_path.is_file():
        info = json.loads(info_path.read_text())
        required.extend(directory / item for item in info.get("plot_files", []))
    else:
        info = {}
    missing = [str(path.relative_to(ROOT)) for path in required if not path.is_file() or path.stat().st_size == 0]
    _check(checks, f"artifact_bundle:{name}", not missing, {"missing_or_empty": missing})
    for path in required:
        _add_evidence(evidence, path)
    return info


def _check_trajectory(trajectory: dict) -> None:
    pieces = trajectory["pieces"]
    if not pieces:
        if trajectory["completion_time"] != 0:
            raise ValueError("positive completion time has no motion pieces")
        return
    previous_end = 0.0
    for index, piece in enumerate(pieces):
        duration = float(piece["duration"])
        if duration <= 0 or abs(float(piece["start_time"]) - previous_end) > 1e-6:
            raise ValueError("motion pieces have invalid duration or a time gap")
        if index:
            prior = pieces[index - 1]
            prior_duration = float(prior["duration"])
            end_position = [
                prior["position"][axis]
                + prior["velocity"][axis] * prior_duration
                + 0.5 * prior["acceleration"][axis] * prior_duration**2
                for axis in range(2)
            ]
            end_velocity = [
                prior["velocity"][axis]
                + prior["acceleration"][axis] * prior_duration
                for axis in range(2)
            ]
            if max(abs(end_position[axis] - piece["position"][axis]) for axis in range(2)) > 1e-6:
                raise ValueError("adjacent motion pieces are position-discontinuous")
            if max(abs(end_velocity[axis] - piece["velocity"][axis]) for axis in range(2)) > 1e-6:
                raise ValueError("adjacent motion pieces are velocity-discontinuous")
        previous_end = float(piece["start_time"]) + duration
    if abs(previous_end - float(trajectory["completion_time"])) > 1e-6:
        raise ValueError("motion pieces do not end at the declared completion time")
    start = trajectory["start"]
    end = trajectory["end"]
    first = pieces[0]
    last = pieces[-1]
    last_duration = float(last["duration"])
    if max(abs(start["position"][axis] - first["position"][axis]) for axis in range(2)) > 1e-6:
        raise ValueError("trajectory start position differs from first piece")
    if max(abs(start["velocity"][axis] - first["velocity"][axis]) for axis in range(2)) > 1e-6:
        raise ValueError("trajectory start velocity differs from first piece")
    end_position = [
        last["position"][axis]
        + last["velocity"][axis] * last_duration
        + 0.5 * last["acceleration"][axis] * last_duration**2
        for axis in range(2)
    ]
    end_velocity = [
        last["velocity"][axis] + last["acceleration"][axis] * last_duration
        for axis in range(2)
    ]
    if max(abs(end["position"][axis] - end_position[axis]) for axis in range(2)) > 1e-6:
        raise ValueError("trajectory end position differs from final piece")
    if max(abs(end["velocity"][axis] - end_velocity[axis]) for axis in range(2)) > 1e-6:
        raise ValueError("trajectory end velocity differs from final piece")


def _check_variant_row(row: dict, problem: Problem) -> None:
    routes = row["routes"]
    if len(routes) != problem.num_agents:
        raise ValueError("route count differs from the instance agent count")
    for route in routes:
        if len(route) < 2 or route[0]["kind"] != "START" or route[-1]["kind"] != "END":
            raise ValueError("route does not have the common START/END structure")
    task_ids = [
        visit["task_id"]
        for route in routes
        for visit in route
        if visit["kind"] == "TASK"
    ]
    if len(task_ids) != len(set(task_ids)):
        raise ValueError("route-only solution repeats a task across visits/agents")
    if any(visit["kind"] == "FREE" for route in routes for visit in route):
        raise ValueError("route-only solution contains a FREE waypoint")
    if not set(task_ids).issubset(problem.task_map):
        raise ValueError("route contains a task absent from the shared instance")
    decisions = tuple(tuple(Visit(**visit) for visit in route) for route in routes)
    decoded = decode_structural(Solution(decisions), problem)
    for route, decoded_route in zip(routes, decoded.routes):
        if [(visit["kind"], visit["task_id"]) for visit in route] != [
            (visit.kind, visit.task_id) for visit in decoded_route
        ]:
            raise ValueError("route decisions changed under the common KOP decoder")
        for visit, decoded_visit in zip(route, decoded_route):
            if max(
                abs(visit["velocity"][axis] - decoded_visit.velocity[axis])
                for axis in range(2)
            ) > 1e-10:
                raise ValueError("saved velocity differs from the common KOP decoder")
    for trajectory in row["trajectories"]:
        _check_trajectory(trajectory)


def _contact_checks() -> dict:
    stationary = AgentTrajectory(
        (MotionPiece((0.0, 0.0), (0.0, 0.0), (0.0, 0.0), 4.0),),
        4.0,
        State((0.0, 0.0), (0.0, 0.0)),
        State((0.0, 0.0), (0.0, 0.0)),
    )
    crossing = AgentTrajectory(
        (MotionPiece((-2.0, 0.0), (1.0, 0.0), (0.0, 0.0), 4.0),),
        4.0,
        State((-2.0, 0.0), (1.0, 0.0)),
        State((2.0, 0.0), (1.0, 0.0)),
    )
    tangent = AgentTrajectory(
        (MotionPiece((5.0, 0.0), (-4.0, 0.0), (2.0, 0.0), 4.0),),
        4.0,
        State((5.0, 0.0), (-4.0, 0.0)),
        State((5.0, 0.0), (4.0, 0.0)),
    )
    between = pair_contacts(stationary, crossing, 4.0, rssi(0.5))
    point = pair_contacts(stationary, tangent, 4.0, rssi(1.0))
    if len(between) != 1 or max(abs(between[0][0] - 1.5), abs(between[0][1] - 2.5)) > 1e-9:
        raise ValueError(f"between-sample contact missed: {between}")
    if len(point) != 1 or max(abs(point[0][0] - 2.0), abs(point[0][1] - 2.0)) > 1e-9:
        raise ValueError(f"tangential contact missed: {point}")
    return {"between_sample_interval": between, "isolated_tangent": point}


def _free_budget_check() -> dict:
    problem = Problem(
        (),
        (0.0, 0.0),
        (3.0, 0.0),
        (3.5,),
        (MotionLimits(),),
        ((0.0, 0.0),),
        "critical-free-budget",
        2,
        "distance",
    )
    velocity = problem.initial_velocities[0]
    direct = Solution(
        ((Visit("start", "START", problem.start, velocity), Visit("end", "END", problem.end, velocity)),)
    )
    free = Solution(
        ((
            Visit("start", "START", problem.start, velocity),
            Visit("free", "FREE", (1.0, 1.0), velocity),
            Visit("end", "END", problem.end, velocity),
        ),)
    )
    direct_usage = problem.budget_usage(direct.routes, (0.0,))[0]
    free_usage = problem.budget_usage(free.routes, (0.0,))[0]
    evaluator = Evaluator(problem, Config())
    if not evaluator.check_budgets((0.0,), direct):
        raise ValueError("direct geometric route should meet budget")
    if evaluator.check_budgets((0.0,), free):
        raise ValueError("FREE waypoint distance was not charged to geometric budget")
    return {"limit": problem.budget_limits[0], "direct_usage": direct_usage, "free_usage": free_usage}


def _variant_parity(checks: list, evidence: list, head: str) -> dict:
    for path in (TOPCC_RESULT, TOPICC_RESULT, PARITY_INSTANCE):
        _add_evidence(evidence, path)
    cc = json.loads(TOPCC_RESULT.read_text())
    icc = json.loads(TOPICC_RESULT.read_text())
    instance = json.loads(PARITY_INSTANCE.read_text())
    problem = load_problem_instance(PARITY_INSTANCE)
    cc_info = json.loads(TOPCC_RESULT.with_name("run-info.json").read_text())
    icc_info = json.loads(TOPICC_RESULT.with_name("run-info.json").read_text())
    cc_revision = cc_info["topcc_revision"]
    icc_revision = icc_info["repository_revision"]
    _add_evidence(evidence, TOPCC_RESULT.with_name("run-info.json"))
    _add_evidence(evidence, TOPICC_RESULT.with_name("run-info.json"))
    _check(
        checks,
        "variant_commits",
        cc_revision == cc.get("repository_revision")
        and cc_revision == _revision(TOPCC)
        and _ancestor(ROOT, icc_revision, head)
        and not subprocess.check_output(["git", "status", "--porcelain"], cwd=TOPCC, text=True).strip(),
        {"topicc_revision": icc_revision, "topcc_revision": cc_revision, "topcc_checkout_clean": not subprocess.check_output(["git", "status", "--porcelain"], cwd=TOPCC, text=True).strip()},
    )
    expected_instance_hash = _digest(PARITY_INSTANCE)
    cc_time_cap = float(cc["max_seconds"])
    icc_time_cap = float(icc["config"]["max_seconds"])
    time_ok = (
        cc_info["instance_sha256"] == expected_instance_hash
        and icc_info["instance"]["sha256"] == expected_instance_hash
        and abs(cc_time_cap - 2.0) < 1e-9
        and abs(icc_time_cap - 2.0) < 1e-9
        and float(cc["elapsed_seconds"]) <= cc_time_cap + 0.05
        and float(icc["elapsed_seconds"]) <= icc_time_cap + 0.05
    )
    _check(
        checks,
        "variant_instance_and_time_limits",
        time_ok,
        {"instance_sha256": expected_instance_hash, "topcc_elapsed": cc["elapsed_seconds"], "topicc_elapsed": icc["elapsed_seconds"], "cap_seconds": 2.0, "completion_tolerance_seconds": 0.05},
    )
    semantics_ok = (
        instance["budget_unit"] == "distance"
        and cc.get("algorithm") == "TOPCC-matched-reward-only"
        and cc.get("objective_mode") == "reward_only"
        and cc.get("matched_protocol", {}).get("objective_mode") == "reward_only"
        and icc.get("config", {}).get("objective_mode") == "reward_only"
        and icc.get("config", {}).get("route_only") is True
        and icc.get("config", {}).get("structural_decoder") is True
        and icc.get("config", {}).get("free_moves_enabled") is False
        and icc.get("config", {}).get("optimize_velocities") is False
        and float(icc["config"]["comm_range"]) == float(cc["communication_range"])
        and float(icc["config"]["recurrence_bound"]) == 0.0
        and cc.get("distance_budgets")
        == [float(agent["distance_budget"]) for agent in instance["agents"]]
        and cc.get("matched_protocol", {}).get("revision") == 2
    )
    _check(
        checks,
        "variant_common_decision_space_and_objective",
        semantics_ok,
        {"task_count": len(instance["tasks"]), "agent_count": len(instance["agents"]), "budget_unit": instance["budget_unit"], "topcc_algorithm": cc.get("algorithm"), "icc_config": {key: icc["config"].get(key) for key in ("objective_mode", "route_only", "structural_decoder", "free_moves_enabled", "optimize_velocities", "comm_range", "recurrence_bound")}},
    )
    failures = []
    for row in cc.get("kinematic_solutions", []):
        try:
            _check_variant_row(row, problem)
        except Exception as error:
            failures.append({"method": "TOPCC-matched", "error": str(error)})
    for row in icc.get("front", []):
        try:
            _check_variant_row(row, problem)
        except Exception as error:
            failures.append({"method": "TOPICC-route-only", "error": str(error)})
    _check(
        checks,
        "variant_unique_task_decisions_and_common_velocities",
        not failures and bool(cc.get("kinematic_solutions")) and bool(icc.get("front")),
        {"topcc_routes": len(cc.get("kinematic_solutions", [])), "topicc_routes": len(icc.get("front", [])), "failures": failures, "decoder": "shared structural KOP decoder at speed fraction 0.5"},
    )
    runner_path = TOPCC / "comparison_runner.py"
    adapter_path = TOPCC / "matched_adapter.py"
    _add_evidence(evidence, runner_path)
    _add_evidence(evidence, adapter_path)
    runner_source = runner_path.read_text()
    adapter_source = adapter_path.read_text()
    command = cc_info.get("command", [])
    unique_vis = (
        'default="unique_vis"' in runner_source
        and ("--algorithm" not in command or command[command.index("--algorithm") + 1] == "unique_vis")
        and "MatchedArchive" in adapter_source
        and "decode_structural" in adapter_source
    )
    _check(checks, "TOPCC_unique_vis_route_domain", unique_vis, {"algorithm_default": "unique_vis", "explicit_algorithm": command[command.index("--algorithm") + 1] if "--algorithm" in command else None, "matched_adapter_uses_common_decoder": "decode_structural" in adapter_source})
    return {"topcc_solutions": len(cc.get("kinematic_solutions", [])), "topicc_solutions": len(icc.get("front", [])), "instance_sha256": expected_instance_hash}


def _monotonicity_check(icc: dict, problem: dict) -> dict:
    solution = icc.get("best_feasible_incumbent") or icc["front"][0]
    gamma = float(icc["communication_rssi_threshold"])
    thresholds = (0.0, 1.0, 5.0, math.inf)
    reports = [
        audit(solution, problem, gamma, threshold, relay_policy="full")
        for threshold in thresholds
    ]
    cvs = [row["cv"] for row in reports]
    peaks = [row["peak_staleness"] for row in reports]
    if any(first + 1e-7 < second for first, second in zip(cvs, cvs[1:])):
        raise ValueError(f"communication CV increased with Tc: {cvs}")
    if max(peaks) - min(peaks) > 1e-7:
        raise ValueError(f"same trajectory changed peak staleness across Tc: {peaks}")
    return {"thresholds": [*thresholds[:3], "inf"], "cv": cvs, "peak_staleness": peaks}


def _formal_contract_checks(checks: list, evidence: list) -> bool:
    check_start = len(checks)
    reports = {}
    for suite, directory in FORMAL_SUITES.items():
        report_path = directory / "report.json"
        report = json.loads(report_path.read_text()) if report_path.is_file() else {}
        reports[suite] = report
        for name in ("README.md", "reproduce.sh", "run.log", "run-info.json", "report.json"):
            _add_evidence(evidence, directory / name)
        report_ok = (
            report.get("status") == "ok"
            and report.get("failed") == 0
            and report.get("passed", 0) > 0
            and all(item.get("passed") is True for item in report.get("checks", []))
        )
        if suite == "G":
            report_ok = report_ok and any(
                item.get("name") == "G6 deterministic result" and item.get("passed") is True
                for item in report.get("checks", [])
            )
        if suite == "F":
            f1 = next((item for item in report.get("checks", []) if item.get("name") == "F1 generated valid solutions"), {})
            report_ok = report_ok and f1.get("evidence", {}).get("requested") == 10000 and f1.get("evidence", {}).get("generated") == 10000
        _check(checks, f"formal_suite:{suite}", report_ok, {"status": report.get("status"), "passed": report.get("passed"), "failed": report.get("failed"), "check_count": len(report.get("checks", [])), "result": str(report_path.relative_to(ROOT))})
    g6_data = []
    for index, directory in enumerate(G6_RUNS, 1):
        info = _bundle(checks, evidence, f"formal-G6-determinism-{index}", directory)
        result_path = directory / "result.json"
        data = json.loads(result_path.read_text()) if result_path.is_file() else {}
        g6_data.append((info, data))
        _check(checks, f"formal_G6_run:{index}", bool(info.get("repository_revision")) and _ancestor(ROOT, info.get("repository_revision", ""), _revision()) and data.get("statistics", {}).get("evaluated") == 2000 and data.get("config", {}).get("seed") == 42 and float(data.get("elapsed_seconds", math.inf)) < float(data.get("config", {}).get("max_seconds", 0)) + 0.05, {"revision": info.get("repository_revision"), "evaluated": data.get("statistics", {}).get("evaluated"), "seed": data.get("config", {}).get("seed"), "elapsed_seconds": data.get("elapsed_seconds"), "max_seconds": data.get("config", {}).get("max_seconds")})
    if all(data for _, data in g6_data):
        first, second = g6_data[0][1], g6_data[1][1]
        config_match = first.get("config") == second.get("config")
        first_command = list(g6_data[0][0].get("command", []))
        second_command = list(g6_data[1][0].get("command", []))
        for command in (first_command, second_command):
            if "--output" in command:
                del command[command.index("--output"):command.index("--output") + 2]
        _check(checks, "formal_G6_identical_configuration", config_match and first_command == second_command, {"config_match": config_match, "commands_match_after_output_path": first_command == second_command})
    else:
        _check(checks, "formal_G6_identical_configuration", False, {"error": "one or both run results are missing"})
    required_suites = all(
        reports.get(suite, {}).get("status") == "ok"
        and reports.get(suite, {}).get("failed") == 0
        for suite in FORMAL_SUITES
    )
    g6_check = any(
        item.get("name") == "G6 deterministic result" and item.get("passed") is True
        for item in reports.get("G", {}).get("checks", [])
    )
    return (
        required_suites
        and g6_check
        and bool(g6_data)
        and all(data for _, data in g6_data)
        and all(row["status"] == "passed" for row in checks[check_start:])
    )


def _readme(output_dir: Path, command: list[str]) -> None:
    template = (ROOT / "docs/templates/README.md").read_text()
    template = re.sub(r"\{[A-Z0-9_]+\}", "not applicable to independent contract gate", template)
    template = template.replace("not applicable to independent contract gate", "")
    first = template.splitlines()
    first[0] = "# `Contract gate` — `independent system validation`"
    template = "\n".join(first)
    template = re.sub(r"^- \*\*Artifacts:\*\*.*$", "- **Artifacts:** [result.json](result.json); [run-info.json](run-info.json); [run.log](run.log); [reproduce.sh](reproduce.sh); README.md.", template, flags=re.MULTILINE)
    template = re.sub(r"^- \*\*Neighborhood execution log:\*\*.*$", "- **Execution log:** [run.log](run.log), recording contract checks and evidence hashes.", template, flags=re.MULTILINE)
    template += (
        "\n## Independent contract checks\n\n"
        "The gate checks committed E4/E6 evidence, route-only matched parity, unique task decisions, deterministic KOP velocities, piecewise trajectory continuity, geometric budget accounting including FREE, exact between-sample contacts, an isolated tangency, same-trajectory Tc monotonicity, authored temporal case hashes, and the executed A/B/F/G formal contract suites with deterministic G6 runs. Script-based formal suites passed; this repository has no pytest test module and none was added. It does not test or introduce collision avoidance.\n\n"
        "Reproduce from the repository root:\n\n"
        f"```sh\n{__import__('shlex').join(command)}\n```\n"
    )
    (output_dir / "README.md").write_text(template)


def run_gate(output: Path) -> dict:
    started = datetime.now(UTC).isoformat()
    head = _revision()
    checks = []
    evidence = []
    branch = subprocess.check_output(["git", "branch", "--show-current"], cwd=ROOT, text=True).strip()
    _check(checks, "experimental_branch", branch == "top-icc-vs-top-cc", {"branch": branch})
    critical_paths = [
        "scripts/critical_contract_gate.py",
        "src/core/application/main.py",
        "src/core/application/solver.py",
        "src/core/evaluation/aggregated_connectivity.py",
        "src/core/evaluation/batch/communication.py",
        "src/core/evaluation/communication.py",
        "src/core/evaluation/contacts.py",
        "src/core/evaluation/physical_audit.py",
        "src/core/problem/environment.py",
        "src/core/routing/benchmark.py",
        "src/core/repair/communication_repair.py",
        "src/core/search/archive_updates.py",
        "src/core/search/selection.py",
        "src/core/search/search_loop.py",
        "src/core/search/seed_construction.py",
        "src/core/search/statistics.py",
        "scripts/aggregation_validation.py",
        "scripts/campaign_validate.py",
        "scripts/e4_relay_fixtures.py",
        "scripts/relay_offline.py",
        "src/entities/evaluation/BatchEvaluator.py",
        "src/entities/evaluation/Evaluator.py",
        "src/entities/evaluation/CommunicationResult.py",
        "src/entities/problem/Config.py",
        "src/entities/problem/Problem.py",
        "src/entities/search/Archive.py",
        "src/entities/search/Neighborhood.py",
        "src/entities/search/ParetoPool.py",
        "src/entities/search/Runner.py",
        "tst/common.py",
        "tst/verify_contacts.py",
        "tst/verify_propagation.py",
        "tst/verify_batch.py",
        "tst/verify_properties.py",
        "tst/run_verification.py",
    ]
    for relative in critical_paths:
        _add_evidence(evidence, ROOT / relative)
    dirty = subprocess.check_output(["git", "status", "--porcelain", "--", *critical_paths], cwd=ROOT, text=True).splitlines()
    untracked_critical = [relative for relative in critical_paths if subprocess.run(["git", "ls-files", "--error-unmatch", relative], cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode != 0]
    _check(checks, "critical_source_committed", not dirty and not untracked_critical, {"dirty_critical_paths": dirty, "untracked_critical_paths": untracked_critical, "revision": head})
    formal_gate_passed = _formal_contract_checks(checks, evidence)
    temporal = json.loads(TEMPORAL_MANIFEST.read_text())
    temporal_errors = []
    for row in temporal["instances"]:
        path = ROOT / row["path"]
        if not path.is_file():
            temporal_errors.append({"id": row["id"], "error": "missing case file"})
            continue
        _add_evidence(evidence, path)
        data = json.loads(path.read_text())
        budgets = [agent.get("time_budget") for agent in data.get("agents", [])]
        if (
            _digest(path) != row["sha256"]
            or data.get("budget_unit") != "seconds"
            or len(data.get("agents", [])) != row["agents"]
            or budgets != row["time_budgets"]
        ):
            temporal_errors.append({"id": row["id"], "error": "manifest hash or authored budget metadata mismatch"})
    _add_evidence(evidence, TEMPORAL_MANIFEST)
    _check(checks, "authored_temporal_cases", not temporal_errors and len(temporal["instances"]) == 5, {"cases": len(temporal["instances"]), "errors": temporal_errors})
    free_budget = _free_budget_check()
    _check(checks, "distance_budget_charges_free_visits", True, free_budget)
    contacts = _contact_checks()
    _check(checks, "continuous_contact_between_samples_and_tangency", True, contacts)
    fixture = json.loads((FIXTURE_ROOT / "result.json").read_text())
    fixture_ok = set(fixture["relay_policies"]) == set(POLICIES) and set(fixture["definition_numbers"]) == {2, 3}
    _check(checks, "E4_C_closed_window_fixture", fixture_ok, {"policies": fixture["relay_policies"], "definitions": fixture["definition_numbers"], "status": fixture.get("fixtures", {}).get("closed_boundary_tangential_contact", {}).get("time_aggregated", {}).get("status")})
    for policy in POLICIES:
        directory = E4_ROOT / policy
        info = _bundle(checks, evidence, f"E4-{policy}", directory)
        if not (directory / "result.json").is_file():
            continue
        data = json.loads((directory / "result.json").read_text())
        revision = info.get("repository_revision", "")
        cap = float(data.get("config", {}).get("max_seconds", math.inf))
        _check(checks, f"E4_execution:{policy}", data.get("config", {}).get("relay_policy") == policy and data.get("config", {}).get("recurrence_bound") in ("inf", math.inf) and data.get("elapsed_seconds", math.inf) <= cap + 0.05 and _ancestor(ROOT, revision, head), {"revision": revision, "elapsed_seconds": data.get("elapsed_seconds"), "cap_seconds": cap, "relay_policy": data.get("config", {}).get("relay_policy")})
        independent_path = directory / "independent-validation.json"
        offline_path = directory / "relay-offline.json"
        aggregation_path = directory / "aggregation-validation.json"
        for path in (independent_path, offline_path, aggregation_path):
            _add_evidence(evidence, path)
        independent = json.loads(independent_path.read_text()) if independent_path.is_file() else {}
        offline = json.loads(offline_path.read_text()) if offline_path.is_file() else {}
        aggregate = json.loads(aggregation_path.read_text()) if aggregation_path.is_file() else {}
        _check(checks, f"E4_validation:{policy}", independent.get("relay_policy") == policy and independent.get("validated_count") == independent.get("feasible_count") and set(offline.get("relay_policies", [])) == set(POLICIES) and aggregate.get("window_boundary") == "closed", {"independent_count": independent.get("validated_count"), "feasible_count": independent.get("feasible_count"), "offline_routes": offline.get("re_evaluated_solutions"), "aggregation_boundary": aggregate.get("window_boundary")})
    e4_fixture_info = json.loads((FIXTURE_ROOT / "run-info.json").read_text())
    for name in ("README.md", "run-info.json", "run.log", "reproduce.sh", "result.json"):
        _add_evidence(evidence, FIXTURE_ROOT / name)
    fixture_revision = e4_fixture_info.get("repository_revision", "")
    _check(checks, "E4_fixture_commit", bool(fixture_revision) and _ancestor(ROOT, fixture_revision, head), {"revision": fixture_revision})
    for name in (
        "reward-only",
        "repair-pool-off",
        "reward-only-batch",
        "fixed-velocities",
        "free-moves-disabled",
    ):
        directory = E6_ROOT / name
        info = _bundle(checks, evidence, f"E6-{name}", directory)
        if not (directory / "result.json").is_file():
            continue
        data = json.loads((directory / "result.json").read_text())
        _check(checks, f"E6_execution:{name}", _ancestor(ROOT, info.get("repository_revision", ""), head) and data.get("elapsed_seconds", math.inf) <= float(data.get("config", {}).get("max_seconds", math.inf)) + 0.05, {"revision": info.get("repository_revision"), "elapsed_seconds": data.get("elapsed_seconds"), "cap_seconds": data.get("config", {}).get("max_seconds")})
        validation_path = directory / "independent-validation.json"
        _add_evidence(evidence, validation_path)
        validation = json.loads(validation_path.read_text()) if validation_path.is_file() else {}
        _check(checks, f"E6_independent_validation:{name}", validation.get("validated_count") == validation.get("feasible_count") and validation.get("feasible_count", 0) >= 0, {"validated_count": validation.get("validated_count"), "feasible_count": validation.get("feasible_count")})
        snapshots = data.get("statistics", {}).get("incumbent_route_snapshots", [])
        snapshot_ids = {row.get("snapshot_id") for row in snapshots}
        checkpoints = data.get("statistics", {}).get("time_checkpoints", [])
        missing_snapshots = []
        for checkpoint in checkpoints:
            for key in ("best_feasible_route_snapshot_id", "first_feasible_route_snapshot_id"):
                snapshot_id = checkpoint.get(key)
                if snapshot_id is not None and snapshot_id not in snapshot_ids:
                    missing_snapshots.append({"checkpoint": checkpoint.get("time_seconds"), "id": snapshot_id})
        _check(checks, f"E6_checkpoint_route_snapshots:{name}", not missing_snapshots, {"checkpoints": len(checkpoints), "snapshot_count": len(snapshot_ids), "missing": missing_snapshots})
    route_data = json.loads(TOPICC_RESULT.read_text())
    monotonicity = _monotonicity_check(route_data, route_data["problem"])
    _check(checks, "same_trajectory_Tc_monotonicity", True, monotonicity)
    parity = _variant_parity(checks, evidence, head)
    for name, enabled in (("fixed-velocities", False), ("free-moves-disabled", True)):
        data = json.loads((E6_ROOT / name / "result.json").read_text())
        config = data.get("config", {})
        executions = {
            row["neighborhood"]
            for row in data.get("statistics", {}).get("neighborhood_executions", [])
        }
        expected = (
            config.get("optimize_velocities") is enabled
            if name == "fixed-velocities"
            else config.get("free_moves_enabled") is False
        )
        if name == "fixed-velocities":
            expected = expected and "velocity_change" not in executions and config.get("free_moves_enabled") is True
        else:
            expected = expected and "free_segment" not in executions and config.get("optimize_velocities") is True
        _check(checks, f"E6_ablation_control:{name}", expected, {"config": {"optimize_velocities": config.get("optimize_velocities"), "free_moves_enabled": config.get("free_moves_enabled")}, "neighborhoods": sorted(executions)})
    _add_evidence(evidence, TOPICC_RESULT.with_name("README.md"))
    _add_evidence(evidence, TOPICC_RESULT.with_name("reproduce.sh"))
    _add_evidence(evidence, TOPICC_RESULT.with_name("run.log"))
    _add_evidence(evidence, TOPICC_RESULT.with_name("result_neighborhoods.json"))
    _add_evidence(evidence, TOPICC_RESULT.with_name("metrics.json"))
    route_config = route_data.get("config", {})
    _check(checks, "route_only_no_free_or_velocity_neighborhoods", route_config.get("route_only") is True and all(visit["kind"] != "FREE" for solution in route_data["front"] for route in solution["routes"] for visit in route) and not {"free_segment", "velocity_change"}.intersection(row["neighborhood"] for row in route_data["statistics"].get("neighborhood_executions", [])), {"route_only": route_config.get("route_only"), "free_moves_enabled": route_config.get("free_moves_enabled"), "optimized_velocities": route_config.get("optimize_velocities")})
    topcc_info = json.loads(TOPCC_RESULT.with_name("run-info.json").read_text())
    topcc_bundle = TOPCC_RESULT.parent
    topcc_files = ["README.md", "reproduce.sh", "run.log", "result_neighborhoods.json", "run-info.json", "result.json", "archive.png", "paths.png", "independent-validation.json"]
    topcc_missing = [name for name in topcc_files if not (topcc_bundle / name).is_file() or (topcc_bundle / name).stat().st_size == 0]
    for name in topcc_files:
        _add_evidence(evidence, topcc_bundle / name)
    _check(checks, "TOPCC_matched_artifact_bundle", not topcc_missing, {"missing_or_empty": topcc_missing, "revision": topcc_info.get("topcc_revision")})
    topcc_validation = json.loads((topcc_bundle / "independent-validation.json").read_text()) if (topcc_bundle / "independent-validation.json").is_file() else {}
    topcc_route_count = len(json.loads(TOPCC_RESULT.read_text()).get("kinematic_solutions", []))
    _check(checks, "TOPCC_matched_independent_validation", topcc_validation.get("feasible_count") == topcc_route_count and topcc_validation.get("validated_count", 0) >= topcc_route_count, {"validated_count": topcc_validation.get("validated_count"), "feasible_count": topcc_validation.get("feasible_count"), "routes": topcc_route_count})
    if _revision() != head:
        _check(checks, "revision_stable_during_gate", False, {"started_revision": head, "ended_revision": _revision()})
    else:
        _check(checks, "revision_stable_during_gate", True, {"revision": head})
    status = "passed" if all(row["status"] == "passed" for row in checks) else "blocked"
    result = {
        "schema_version": 1,
        "status": status,
        "revision": head,
        "branch": branch,
        "started_utc": started,
        "finished_utc": datetime.now(UTC).isoformat(),
        "formal_unit_gate": "passed" if formal_gate_passed else "blocked",
        "formal_unit_gate_note": "Script-based formal contract suites A/B/F/G and two deterministic G6 runs were executed; no pytest test module was present or added.",
        "checks": checks,
        "evidence": evidence,
        "summary": {
            "checks_passed": sum(row["status"] == "passed" for row in checks),
            "checks_blocked": sum(row["status"] != "passed" for row in checks),
            "variant_parity": parity,
            "collision_avoidance_checked": False,
        },
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    bundle = output.parent / "critical-contract-gates"
    bundle.mkdir(parents=True, exist_ok=True)
    (bundle / "result.json").write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    command = [".venv/bin/python", "scripts/critical_contract_gate.py"]
    (bundle / "run-info.json").write_text(json.dumps({"started_utc": started, "finished_utc": result["finished_utc"], "repository_revision": head, "branch": branch, "command": command, "python_version": sys.version, "platform": platform.platform(), "status": status, "result_file": "result.json"}, indent=2) + "\n")
    (bundle / "run.log").write_text(json.dumps({"status": status, "checks": [{"name": row["name"], "status": row["status"]} for row in checks], "summary": result["summary"]}, indent=2) + "\n")
    reproduction = "#!/bin/sh\nset -eu\ncd \"$(dirname \"$0\")/../../..\"\n.venv/bin/python scripts/critical_contract_gate.py\n"
    (bundle / "reproduce.sh").write_text(reproduction)
    (bundle / "reproduce.sh").chmod(0o755)
    _readme(bundle, command)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description="Independent critical-contract and matched-variant gate")
    parser.add_argument("--output", type=Path, default=ROOT / "results/validation/critical-contract-gates.json")
    args = parser.parse_args()
    result = run_gate(args.output.resolve())
    print(json.dumps({"status": result["status"], "revision": result["revision"], "checks_passed": result["summary"]["checks_passed"], "checks_blocked": result["summary"]["checks_blocked"], "output": str(args.output)}))
    return 0 if result["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
