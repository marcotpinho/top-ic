"""Validation driver: C++ top_cc versus the Python TOP-CC reference (native and matched).

Protocol: cpp/src/top_cc/README.md, section "Equivalence protocol". Run with the TOP-CC reference interpreter
(/Users/marcotuliopin/Projects/top-cc-rerun-20261205/.venv/bin/python), which provides numpy, numba and scipy.

Layers
  exact  : fixed solutions dumped with the Python reference, evaluated by `top_cc --evaluate-solutions`.
  stat   : N seeds per implementation under an evaluation cap, Mann-Whitney U and median margins,
           plus a Python-vs-Python control that floors the margins.
  reeval : every feasible solution reported by the C++ runs is re-evaluated by the Python reference.
  report : writes summary.json and report.md.

The Python reference is the untouched topcc package plus the harness of commit 2abfbc5
(comparison_runner.py, matched_adapter.py), written verbatim to <out>/ref_harness. The old TOP-ICC evaluator
needed by the matched mode is overlaid from a scratch checkout of 91b1ad6 (src/ plus scripts/topcc/) by
`prepare-ref`.
"""

import argparse
import gzip
import json
import math
import multiprocessing as mp
import os
import random
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("TQDM_DISABLE", "1")

import numpy as np

SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPT_DIR.parents[1]
MAPS = Path("/Users/marcotuliopin/Projects/top-icc/maps/chao")
TOPCC_ROOT = Path(os.environ.get("TOPCC_RERUN_ROOT", "/Users/marcotuliopin/Projects/top-cc-rerun-20261205"))
HARNESS_COMMIT = "2abfbc5"
SPEED = 3.0
ARCHIVE_SIZE = 40
INSTANCES = ["2", "4", "3", "5"]  # four smallest node counts (8, 9, 10, 10 tasks)
RD_VALUES = (0.25, 0.5)  # R/D values of the campaign rule radius = (R/D) * diameter
STAT_RD = {"2": 0.25, "3": 0.25, "4": 0.5, "5": 0.5}  # one radius per instance in the statistical layer
REWARD_ONLY_INSTANCES = ["2", "5"]
CONTROL_INSTANCES = ["2", "5"]
ATOL = RTOL = 1e-9
SLACK_EPS = 1e-9
CV_TOL = 1e-13
THRESHOLDS = (0.025, 0.1, 0.25, 0.5, 1.0)  # the small instances saturate early, so early fractions keep power


def close(a, b):
    return abs(a - b) <= ATOL + RTOL * abs(b)


def diameter(instance):
    points = [instance["start"], instance["end"], *[t["position"] for t in instance["tasks"]]]
    return max(math.dist(a, b) for a in points for b in points)


def load_instance(name):
    path = MAPS / f"{name}.json"
    return path, json.loads(path.read_text())


# ----------------------------------------------------------------------------------------------------------
# Reference harness loading
# ----------------------------------------------------------------------------------------------------------

def prepare_ref(out, topicc_root):
    """Writes the old harness verbatim and overlays the old TOP-ICC evaluator library at `topicc_root`."""
    harness = out / "ref_harness"
    (harness / "scripts" / "top_cc_baseline").mkdir(parents=True, exist_ok=True)
    for name in ("comparison_runner.py", "matched_adapter.py"):
        text = subprocess.check_output(["git", "show", f"{HARNESS_COMMIT}:scripts/top_cc_baseline/{name}"], cwd=PROJECT_ROOT)
        (harness / "scripts" / "top_cc_baseline" / name).write_bytes(text)
    shutil.copy(PROJECT_ROOT / "scripts" / "script_paths.py", harness / "scripts" / "script_paths.py")
    return harness


_HARNESS = {}


def reference(out, topicc_root):
    """Imports comparison_runner / matched_adapter / topcc once per process."""
    if "cr" in _HARNESS:
        return _HARNESS
    harness = Path(out) / "ref_harness"
    os.environ["TOPCC_RERUN_ROOT"] = str(TOPCC_ROOT)
    sys.path.insert(0, str(harness / "scripts" / "top_cc_baseline"))
    sys.path.insert(0, str(harness / "scripts"))
    sys.path.insert(0, str(TOPCC_ROOT))
    import comparison_runner as cr
    import matched_adapter as ma
    from topcc.archive import Archive
    from topcc.config import Config, ProblemContext
    from topcc.environment import Map2D
    from topcc.evaluator import Evaluator
    from topcc.operators import Neighborhood
    from topcc.runner import Runner
    from topcc.solution import Solution

    _HARNESS.update(
        cr=cr, ma=ma, Archive=Archive, Config=Config, ProblemContext=ProblemContext, Map2D=Map2D, Evaluator=Evaluator,
        Neighborhood=Neighborhood, Runner=Runner, Solution=Solution, original_dominates=Solution.dominates,
        topicc_root=Path(topicc_root),
    )
    return _HARNESS


class Problem:
    """Instance data as built by the Python harness."""

    def __init__(self, ref, path, radius, matched, reward_only):
        cr = ref["cr"]
        self.path = Path(path)
        self.instance = json.loads(self.path.read_text())
        self.radius = radius
        self.matched = matched
        self.reward_only = reward_only
        self.positions, self.rewards, self.budgets, self.speeds = cr._problem(self.instance, SPEED)
        self.environment = ref["Map2D"](self.positions, self.rewards)
        self.context = ref["ProblemContext"](-1, -2, len(self.instance["agents"]), self.budgets, self.speeds)
        if matched:
            ref["Solution"].dominates = ref["ma"].constraint_dominates
            self.evaluator = ref["ma"].KinematicEvaluator(ref["topicc_root"], self.instance, radius, reward_only)
        else:
            ref["Solution"].dominates = ref["original_dominates"]
            self.evaluator = cr.CountingEvaluator(self.environment)
        self.ref = ref

    def solution(self, matrix):
        return self.ref["Solution"](self.context, paths=np.array(matrix, dtype=float))

    def metrics(self, solution):
        return self.ref["cr"]._metrics(solution, self.positions, self.rewards, self.speeds, self.budgets, self.radius)

    def evaluate_rows(self, saved):
        """Evaluates `saved` as the harness does after the search and returns the per-solution metric rows."""
        self.evaluator.evaluate(saved)
        rows = [self.metrics(s) for s in saved]
        if self.matched:
            ma = self.ref["ma"]
            for source, row in zip(saved, rows):
                physical = self.evaluator.saved.get(repr(source.get_solution_paths()))
                physical = self.evaluator.serialize(physical) if physical is not None else None
                row["constant_connected"] = bool(physical and physical["feasible"])
                if physical:
                    row["completion_times"] = physical["completion_times"]
                    row["mean_completion_time"] = float(np.mean(physical["completion_times"]))
        return rows


def best_of(rows, reward_only):
    eligible = [r for r in rows if r["budget_valid"] and r["constant_connected"]]
    best = min(eligible, key=lambda r: (-r["reward"], 0.0 if reward_only else r["mean_completion_time"]), default=None)
    return best, eligible


# ----------------------------------------------------------------------------------------------------------
# Connectivity slack (independent of the boolean in the harness)
# ----------------------------------------------------------------------------------------------------------

def _bottleneck(points):
    count = len(points)
    if count <= 1:
        return 0.0
    in_tree = [0]
    best = [float(np.linalg.norm(points[i] - points[0])) for i in range(count)]
    used = {0}
    worst = 0.0
    while len(used) < count:
        nxt = min((i for i in range(count) if i not in used), key=lambda i: best[i])
        worst = max(worst, best[nxt])
        used.add(nxt)
        for i in range(count):
            if i not in used:
                best[i] = min(best[i], float(np.linalg.norm(points[i] - points[nxt])))
    return worst


def connectivity_slack(cr, geometries, radius):
    """min over the harness check times of (radius + 1e-9 - bottleneck of the minimum spanning tree)."""
    horizon = max(times[-1] for _, times, _ in geometries)
    boundaries = {0.0, horizon}
    for _, times, _ in geometries:
        boundaries.update(float(t) for t in times if t <= horizon)
    base = sorted(boundaries)
    events = set(base)
    for left, right in zip(base, base[1:]):
        duration = right - left
        if duration <= 1e-12:
            continue
        starts = [cr._position(p, t, left) for p, t, _ in geometries]
        ends = [cr._position(p, t, right) for p, t, _ in geometries]
        velocities = [(e - s) / duration for s, e in zip(starts, ends)]
        for a in range(len(geometries)):
            for b in range(a + 1, len(geometries)):
                relative = starts[a] - starts[b]
                velocity = velocities[a] - velocities[b]
                coefficients = (float(np.dot(velocity, velocity)), float(2 * np.dot(relative, velocity)),
                                float(np.dot(relative, relative) - radius * radius))
                roots = np.roots(coefficients[:2] if abs(coefficients[0]) < 1e-14 else coefficients)
                for root in roots:
                    if abs(root.imag) <= 1e-9 and 1e-10 < root.real < duration - 1e-10:
                        events.add(left + float(root.real))
    events = sorted(events)
    checks = events + [(l + r) / 2 for l, r in zip(events, events[1:])]
    worst = 0.0
    for time_ in checks:
        worst = max(worst, _bottleneck([cr._position(p, t, time_) for p, t, _ in geometries]))
    return radius + 1e-9 - worst, worst


# ----------------------------------------------------------------------------------------------------------
# Exact layer
# ----------------------------------------------------------------------------------------------------------

def random_matrices(problem, rng, count, ref):
    cr = ref["cr"]
    agents = problem.context.num_agents
    tasks = len(problem.rewards) - 2
    out = []
    kinds = ["bounded_unique"] * (count * 35 // 100) + ["sparse_random"] * (count * 35 // 100)
    kinds += ["overlap"] * (count - len(kinds))
    for kind in kinds:
        if kind == "bounded_unique":
            np.random.seed(int(rng.integers(0, 2**31 - 1)))
            solution = ref["Solution"](problem.context, distmx=problem.environment.distmx, rvalues=problem.environment.rvalues)
            matrix = solution.paths
        elif kind == "sparse_random":
            p = rng.uniform(0.1, 0.9)
            visit = rng.random((agents, tasks)) < p
            matrix = np.where(visit, rng.uniform(0.01, 1.0, (agents, tasks)), -rng.uniform(0.01, 1.0, (agents, tasks)))
        else:
            visit = np.zeros((agents, tasks), dtype=bool)
            for t in range(tasks):
                members = rng.random(agents) < rng.uniform(0.2, 0.9)
                visit[:, t] = members
            matrix = np.where(visit, rng.uniform(0.01, 5.0, (agents, tasks)), -rng.uniform(0.01, 1.0, (agents, tasks)))
        out.append((kind, np.array(matrix, dtype=float)))
    return out


def boundary_matrices(problem, rng, ref):
    """>= 20 deterministic structural boundary cases."""
    cr = ref["cr"]
    agents = problem.context.num_agents
    tasks = len(problem.rewards) - 2
    neg = lambda: -np.ones((agents, tasks))
    out = []

    def add(name, matrix):
        out.append((name, np.array(matrix, dtype=float)))

    add("all_empty", neg())
    for a in range(agents):
        m = neg()
        m[a, :] = np.arange(1, tasks + 1)
        add(f"agent{a}_all_tasks", m)
    add("all_agents_all_tasks", np.tile(np.arange(1, tasks + 1, dtype=float), (agents, 1)))
    add("all_agents_all_tasks_reversed", np.tile(np.arange(tasks, 0, -1, dtype=float), (agents, 1)))
    m = neg()
    for t in range(tasks):
        m[t % agents, t] = t + 1
    add("round_robin", m)
    m = neg()
    for a in range(agents):
        m[a, a % tasks] = 1.0
    add("distinct_single_task", m)
    add("same_single_task", np.where(np.arange(tasks)[None, :] == 0, 1.0, -1.0) * np.ones((agents, tasks)))
    convoy = cr._convoy_seed(problem.context, problem.environment.distmx, problem.rewards)
    add("convoy_greedy_at_budget", convoy.paths)
    m = convoy.paths.copy()
    unused = [t for t in range(tasks) if m[0, t] < 0]
    if unused:
        m[0, unused[0]] = m.max() + 1
    add("convoy_plus_one_over", m)
    for a in range(agents):
        m = convoy.paths.copy()
        m[a, :] = -1.0
        add(f"convoy_without_agent{a}", m)
    m = neg()
    m[0, :] = np.arange(1, tasks + 1)
    m[1:, :] = np.tile(np.arange(tasks, 0, -1, dtype=float), (agents - 1, 1))
    add("first_forward_rest_reversed", m)
    m = neg()
    far = int(np.argmax(np.linalg.norm(problem.positions[:tasks] - problem.positions[tasks + 1], axis=1)))
    m[:, far] = 1.0
    add("single_far_task_all_agents", m)
    m = neg()
    m[0, :] = 1.0
    add("equal_order_values", m)
    half = max(1, tasks // 2)
    m = neg()
    m[0, :half] = np.arange(1, half + 1)
    m[agents - 1, half:] = np.arange(1, tasks - half + 1)
    add("halves_first_last_agent", m)
    m = neg()
    m[:, :half] = np.arange(1, half + 1)
    add("all_agents_first_half", m)
    m = neg()
    m[:, half:] = np.arange(1, tasks - half + 1)
    add("all_agents_second_half", m)
    m = neg()
    for a in range(agents):
        m[a, :] = rng.permutation(tasks) + 1.0
    add("independent_permutations", m)
    m = convoy.paths.copy()
    m[agents - 1, :] = -1.0
    m[agents - 1, int(np.argmax(m[0]))] = 1.0
    add("convoy_last_agent_one_task", m)
    m = neg()
    m[0, :] = 1e-9 * (np.arange(tasks) + 1)
    add("tiny_order_values", m)
    for k in range(2):
        np.random.seed(int(rng.integers(0, 2**31 - 1)))
        add(f"bounded_unique_extra{k}", ref["Solution"](problem.context, distmx=problem.environment.distmx, rvalues=problem.environment.rvalues).paths)
    assert len(out) >= 20, len(out)
    return out


def exact_layer(args, out, ref):
    exact_dir = out / "exact"
    exact_dir.mkdir(parents=True, exist_ok=True)
    cr = ref["cr"]
    summary = {"groups": [], "failures": [], "borderline": [], "max_abs": 0.0, "max_rel": 0.0, "compared": 0}
    fields_seen = {}
    for name in INSTANCES:
        path, instance = load_instance(name)
        diam = diameter(instance)
        for rd in RD_VALUES:
            radius = rd * diam
            for mode in ("native", "matched", "matched_reward_only"):
                matched = mode != "native"
                reward_only = mode == "matched_reward_only"
                if reward_only and rd != RD_VALUES[0]:
                    continue
                seed = int.from_bytes(f"{name}-{rd}-{mode}".encode(), "little") % (2**31)
                rng = np.random.default_rng(seed)
                problem = Problem(ref, path, radius, matched, reward_only)
                items = random_matrices(problem, rng, args.exact_random, ref)
                items += boundary_matrices(problem, rng, ref)
                groups = [("main", radius, path, items)]
                # connectivity ties: the radius equals the exact bottleneck of three boundary routes
                probe = Problem(ref, path, radius, False, False)
                for label, matrix in [i for i in items if i[0] in ("round_robin", "first_forward_rest_reversed", "distinct_single_task")]:
                    sol = probe.solution(matrix)
                    geoms = [cr._path_geometry(np.asarray(p, dtype=int), probe.positions, probe.speeds[i]) for i, p in enumerate(sol.get_solution_paths())]
                    _, worst = connectivity_slack(cr, geoms, radius)
                    if worst > 0:
                        for factor, tag in ((1.0, "tie"), (1 - 1e-7, "below"), (1 + 1e-7, "above")):
                            groups.append((f"radius_{tag}_{label}", worst * factor, path, [(label, matrix)]))
                # budget tie: agent 0 distance budget equal to the exact length of its convoy route
                convoy = dict(items)["convoy_greedy_at_budget"]
                length = probe.metrics(probe.solution(convoy))["path_lengths"][0]
                for delta, tag in ((0.0, "equal"), (-5e-10, "inside_tolerance"), (-2e-9, "outside_tolerance")):
                    tied = json.loads(path.read_text())
                    tied["agents"][0]["distance_budget"] = length + delta
                    tied_path = exact_dir / f"instance_{name}_budget_{tag}.json"
                    tied_path.write_text(json.dumps(tied))
                    groups.append((f"budget_{tag}", radius, tied_path, [("convoy_greedy_at_budget", convoy)]))
                for group, group_radius, group_path, group_items in groups:
                    ptask = Problem(ref, group_path, group_radius, matched, reward_only)
                    golden = []
                    for label, matrix in group_items:
                        golden.append(python_golden(cr, ptask, label, matrix, ref))
                    spec = {"instance": str(group_path), "comm_range": group_radius, "speed": SPEED, "matched": matched,
                            "reward_only": reward_only, "solutions": [m.tolist() for _, m in group_items]}
                    tag = f"{name}_rd{rd}_{mode}_{group}"
                    spec_path = exact_dir / f"{tag}.spec.json"
                    spec_path.write_text(json.dumps(spec))
                    cpp_out = exact_dir / f"{tag}.cpp.json"
                    subprocess.run([args.binary, "--evaluate-solutions", str(spec_path), "--output", str(cpp_out)], check=True)
                    cpp = json.loads(cpp_out.read_text())
                    compare_group(summary, fields_seen, tag, mode, group_items, golden, cpp)
                    spec_path.unlink()
                    cpp_out.unlink()
                    with gzip.open(exact_dir / f"{tag}.golden.json.gz", "wt") as stream:
                        json.dump({"spec": {k: v for k, v in spec.items() if k != "solutions"}, "labels": [l for l, _ in group_items],
                                   "golden": golden}, stream)
                    summary["groups"].append({"tag": tag, "solutions": len(group_items)})
                print(f"exact {name} rd={rd} {mode}: groups={len(groups)} compared={summary['compared']} failures={len(summary['failures'])}", flush=True)
    (out / "exact_summary.json").write_text(json.dumps(summary, indent=1))
    return summary


def python_golden(cr, problem, label, matrix, ref):
    solution = problem.solution(matrix)
    row = {"label": label}
    if problem.matched:
        problem.evaluator.evaluate(solution)
        physical = problem.evaluator.saved.get(repr(solution.get_solution_paths()))
        physical = problem.evaluator.serialize(physical) if physical is not None else None
        metrics = problem.metrics(solution)
        cv = solution.constraint_violation
        row.update(score=[float(v) for v in solution.score], cv=None if cv == float("inf") else float(cv),
                   reward=metrics["reward"], path_lengths=metrics["path_lengths"], budget_valid=metrics["budget_valid"],
                   constant_connected=bool(physical and physical["feasible"]),
                   mean_completion_time=float(np.mean(physical["completion_times"])) if physical else metrics["mean_completion_time"])
    else:
        problem.evaluator.evaluate(solution)
        metrics = problem.metrics(solution)
        geoms = [cr._path_geometry(np.asarray(p, dtype=int), problem.positions, problem.speeds[i]) for i, p in enumerate(solution.get_solution_paths())]
        slack, _ = connectivity_slack(cr, geoms, problem.radius)
        row.update(score=[float(v) for v in solution.score], reward=metrics["reward"], path_lengths=metrics["path_lengths"],
                   budget_valid=metrics["budget_valid"], constant_connected=metrics["constant_connected"],
                   mean_completion_time=metrics["mean_completion_time"], slack=slack)
    return row


def compare_group(summary, fields_seen, tag, mode, items, golden, cpp):
    assert len(golden) == len(cpp), (tag, len(golden), len(cpp))
    for (label, _), py, cc in zip(items, golden, cpp):
        where = f"{tag}/{label}"
        pairs = []
        for i, (a, b) in enumerate(zip(py["score"], cc["score"])):
            pairs.append((f"score[{i}]", a, b))
        pairs.append(("reward", py["reward"], cc["reward"]))
        pairs.append(("mean_completion_time", py["mean_completion_time"], cc["mean_completion_time"]))
        for i, (a, b) in enumerate(zip(py["path_lengths"], cc["path_lengths"])):
            pairs.append((f"path_length[{i}]", a, b))
        if len(py["score"]) != len(cc["score"]) or len(py["path_lengths"]) != len(cc["path_lengths"]):
            summary["failures"].append({"where": where, "field": "shape"})
            continue
        if "cv" in py:
            if (py["cv"] is None) != (cc["cv"] is None):
                summary["failures"].append({"where": where, "field": "cv_finiteness", "python": py["cv"], "cpp": cc["cv"]})
            elif py["cv"] is not None:
                pairs.append(("cv", py["cv"], cc["cv"]))
        for field, a, b in pairs:
            summary["compared"] += 1
            diff = abs(a - b)
            rel = diff / max(abs(b), 1e-300)
            if not (math.isfinite(a) and math.isfinite(b)):
                ok = a == b
            else:
                ok = diff <= ATOL + RTOL * abs(b)
                if field != "cv" or True:
                    fields_seen.setdefault(field.split("[")[0], [0.0, 0.0])
                    fields_seen[field.split("[")[0]][0] = max(fields_seen[field.split("[")[0]][0], diff)
                    fields_seen[field.split("[")[0]][1] = max(fields_seen[field.split("[")[0]][1], rel if abs(b) > 1e-12 else 0.0)
                summary["max_abs"] = max(summary["max_abs"], diff if ok else 0.0)
                summary["max_rel"] = max(summary["max_rel"], rel if ok and abs(b) > 1e-12 else 0.0)
            if not ok:
                summary["failures"].append({"where": where, "field": field, "python": a, "cpp": b, "abs_diff": diff})
        summary["per_field_max"] = {k: {"abs": v[0], "rel": v[1]} for k, v in fields_seen.items()}
        for flag in ("budget_valid", "constant_connected"):
            if py[flag] == cc[flag]:
                continue
            if flag == "constant_connected" and "slack" in py and abs(py["slack"]) < SLACK_EPS:
                summary["borderline"].append({"where": where, "field": flag, "slack": py["slack"], "python": py[flag], "cpp": cc[flag]})
            elif flag == "constant_connected" and "cv" in py and any(v is not None and 1e-15 < v < SLACK_EPS for v in (py["cv"], cc["cv"])):
                summary["borderline"].append({"where": where, "field": flag, "cv_python": py["cv"], "cv_cpp": cc["cv"], "python": py[flag], "cpp": cc[flag]})
            else:
                summary["failures"].append({"where": where, "field": flag, "python": py[flag], "cpp": cc[flag], "slack": py.get("slack")})


# ----------------------------------------------------------------------------------------------------------
# Statistical layer: Python side
# ----------------------------------------------------------------------------------------------------------

class SearchDeadline(Exception):
    pass


class CappedEvaluator:
    """Evaluation cap at batch start (the C++ rule) plus mid-run snapshots when a threshold is first reached."""

    def __init__(self, inner, cap, thresholds, snapshot):
        self.inner = inner
        self.cap = cap
        self.thresholds = [int(math.ceil(cap * t)) for t in thresholds[:-1]]
        self.done = [False] * len(self.thresholds)
        self.snapshot = snapshot
        self.snapshot_seconds = 0.0
        self.snapshots = {}
        self.stop_evaluations = None

    @property
    def evaluations(self):
        return self.inner.evaluations

    def evaluate(self, solutions):
        size = len(solutions) if isinstance(solutions, list) else 1
        if size == 0:
            return
        n = self.inner.evaluations
        for i, threshold in enumerate(self.thresholds):
            if not self.done[i] and n >= threshold:
                self.done[i] = True
                started = time.perf_counter()
                self.snapshots[THRESHOLDS[i]] = self.snapshot()
                self.snapshot_seconds += time.perf_counter() - started
        if n >= self.cap:
            self.stop_evaluations = n
            raise SearchDeadline()
        self.inner.evaluate(solutions)


def run_python_seed(task):
    ref = reference(task["out"], task["topicc_root"])
    cr = ref["cr"]
    seed = task["seed"]
    np.random.seed(seed)
    random.seed(seed)
    matched, reward_only = task["matched"], task["reward_only"]
    problem = Problem(ref, task["instance"], task["radius"], matched, reward_only)
    config = ref["Config"](max_iterations=1_000_000_000, max_time=1_000_000_000, seed=seed, archive_size=ARCHIVE_SIZE, algorithm="unique_vis")
    if matched:
        archive = ref["ma"].MatchedArchive(config)
        archive.reward_only = reward_only
    else:
        archive = ref["Archive"](config)
    inner = problem.evaluator

    def snapshot():
        saved = [s.copy() for s in archive.front + archive.dominated]
        n, h = inner.evaluations, len(inner.history)
        rows = problem.evaluate_rows(saved)
        inner.evaluations = n
        del inner.history[h:]
        return summarize(rows, reward_only)

    capped = CappedEvaluator(inner, task["cap"], THRESHOLDS, snapshot)
    runner = ref["Runner"](1_000_000_000, 1_000_000_000, archive, ref["Neighborhood"]("unique_vis"), problem.environment, capped, problem.context)
    status = "evaluation_limit"
    started = time.perf_counter()
    try:
        if matched:
            direct = ref["Solution"](problem.context, paths=np.full((problem.context.num_agents, len(problem.rewards) - 2), -1.0))
            capped.evaluate(direct)
            if direct.constraint_violation != 0.0:
                raise ValueError("direct seed infeasible")
            archive.update_archive([direct])
        runner.run()
        status = "ok"
    except SearchDeadline:
        pass
    elapsed = time.perf_counter() - started - capped.snapshot_seconds
    evaluations = capped.stop_evaluations if capped.stop_evaluations is not None else inner.evaluations
    saved = archive.front + archive.dominated
    rows = problem.evaluate_rows(saved)
    final = summarize(rows, reward_only)
    snaps = dict(capped.snapshots)
    snaps[1.0] = final
    return {"impl": "python", "instance": task["name"], "radius": task["radius"], "variant": task["variant"], "seed": seed,
            "batch": task.get("batch", "main"), "status": status, "evaluations": evaluations, "search_seconds": elapsed,
            "evals_per_s": evaluations / elapsed if elapsed > 0 else None, "snapshots": {str(k): v for k, v in snaps.items()}}


def summarize(rows, reward_only):
    best, eligible = best_of(rows, reward_only)
    return {"best_reward": best["reward"] if best else None, "feasible": best is not None, "archive_size": len(rows),
            "eligible": len(eligible), "budget_valid": sum(r["budget_valid"] for r in rows)}


# ----------------------------------------------------------------------------------------------------------
# Statistical layer: C++ side
# ----------------------------------------------------------------------------------------------------------

def run_cpp_seed(task):
    tmp = Path(tempfile.mkdtemp(prefix="topcc-val-"))
    snaps = {}
    result = None
    try:
        for threshold in THRESHOLDS:
            cap = int(math.ceil(task["cap"] * threshold))
            cmd = [task["binary"], "--instance", str(task["instance"]), "--output-dir", str(tmp), "--comm-range", repr(task["radius"]),
                   "--speed", repr(SPEED), "--seed", str(task["seed"]), "--max-seconds", "3600", "--max-evaluations", str(cap),
                   "--archive-size", str(ARCHIVE_SIZE), "--compact-artifacts"]
            if task["matched"]:
                cmd.append("--matched")
            if task["reward_only"]:
                cmd.append("--reward-only")
            subprocess.run(["nice", "-n", "10"] + cmd, check=True, stdout=subprocess.DEVNULL)
            with gzip.open(tmp / "result.json.gz", "rt") as stream:
                result = json.load(stream)
            best = result["best_connected"]
            snaps[str(threshold)] = {"best_reward": best["reward"] if best else None, "feasible": best is not None,
                                     "archive_size": len(result["solutions"]), "eligible": result["statistics"]["connected_budget_valid"],
                                     "budget_valid": result["statistics"]["budget_valid"]}
        stats = result["statistics"]
        evaluations = stats["evaluations"] - len(result["solutions"])
        keep = [{"paths": s["paths"], "score": s["score"], "reward": s["reward"], "path_lengths": s["path_lengths"],
                 "budget_valid": s["budget_valid"], "constant_connected": s["constant_connected"],
                 "mean_completion_time": s["mean_completion_time"]} for s in result["solutions"]]
        keep_path = Path(task["keep_dir"]) / f"{task['name']}_{task['variant']}_{task['seed']}.json.gz"
        with gzip.open(keep_path, "wt") as stream:
            json.dump({"instance": str(task["instance"]), "radius": task["radius"], "matched": task["matched"],
                       "reward_only": task["reward_only"], "seed": task["seed"], "solutions": keep}, stream)
        return {"impl": "cpp", "instance": task["name"], "radius": task["radius"], "variant": task["variant"], "seed": task["seed"],
                "batch": "main", "status": result["status"], "evaluations": evaluations, "search_seconds": result["elapsed_seconds"],
                "evals_per_s": evaluations / result["elapsed_seconds"] if result["elapsed_seconds"] > 0 else None, "snapshots": snaps}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def build_tasks(args, out):
    variants = {"native": (False, False), "matched": (True, False), "matched_reward_only": (True, True)}
    tasks = []
    for name in INSTANCES:
        path, instance = load_instance(name)
        radius = STAT_RD[name] * diameter(instance)
        for variant, (matched, reward_only) in variants.items():
            if reward_only and name not in REWARD_ONLY_INSTANCES:
                continue
            seeds = range(args.reward_only_seeds if reward_only else args.seeds)
            for seed in seeds:
                tasks.append({"name": name, "instance": str(path), "radius": radius, "variant": variant, "matched": matched,
                              "reward_only": reward_only, "seed": seed, "cap": args.cap, "out": str(out), "topicc_root": args.topicc_root,
                              "binary": args.binary, "keep_dir": str(out / "cpp_runs")})
    return tasks


def control_tasks(args, out):
    tasks = []
    for name in CONTROL_INSTANCES:
        path, instance = load_instance(name)
        radius = STAT_RD[name] * diameter(instance)
        for variant, (matched, reward_only) in {"native": (False, False), "matched": (True, False)}.items():
            for seed in range(1000, 1000 + args.seeds):
                tasks.append({"name": name, "instance": str(path), "radius": radius, "variant": variant, "matched": matched,
                              "reward_only": reward_only, "seed": seed, "cap": args.cap, "out": str(out), "topicc_root": args.topicc_root,
                              "batch": "control"})
    return tasks


def python_worker_init():
    os.nice(5)


def stat_python(args, out):
    tasks = build_tasks(args, out) + (control_tasks(args, out) if not args.no_control else [])
    path = out / "stat_python.jsonl"
    done = set()
    if path.exists():
        for line in path.read_text().splitlines():
            r = json.loads(line)
            done.add((r["instance"], r["variant"], r["seed"], r["batch"]))
    todo = [t for t in tasks if (t["name"], t["variant"], t["seed"], t.get("batch", "main")) not in done]
    print(f"python runs: {len(tasks)} total, {len(todo)} to do", flush=True)
    ctx = mp.get_context("spawn")
    started = time.time()
    with ctx.Pool(args.workers, initializer=python_worker_init) as pool, path.open("a") as stream:
        for i, result in enumerate(pool.imap_unordered(run_python_seed, todo), 1):
            stream.write(json.dumps(result) + "\n")
            stream.flush()
            if i % 10 == 0:
                print(f"  python {i}/{len(todo)} {time.time() - started:.0f}s", flush=True)


def stat_cpp(args, out):
    (out / "cpp_runs").mkdir(exist_ok=True)
    tasks = build_tasks(args, out)
    path = out / "stat_cpp.jsonl"
    done = set()
    if path.exists():
        for line in path.read_text().splitlines():
            r = json.loads(line)
            done.add((r["instance"], r["variant"], r["seed"]))
    todo = [t for t in tasks if (t["name"], t["variant"], t["seed"]) not in done]
    print(f"cpp runs: {len(tasks)} total, {len(todo)} to do", flush=True)
    started = time.time()
    with path.open("a") as stream:
        for i, task in enumerate(todo, 1):
            stream.write(json.dumps(run_cpp_seed(task)) + "\n")
            stream.flush()
            if i % 20 == 0:
                print(f"  cpp {i}/{len(todo)} {time.time() - started:.0f}s", flush=True)


# ----------------------------------------------------------------------------------------------------------
# Re-evaluation layer
# ----------------------------------------------------------------------------------------------------------

def matrix_from_paths(paths, tasks):
    matrix = -np.ones((len(paths), tasks))
    for a, path in enumerate(paths):
        for order, node in enumerate(path[1:-1], 1):
            matrix[a, node] = float(order)
    return matrix


def reeval_layer(args, out, ref):
    cr = ref["cr"]
    summary = {"runs": 0, "solutions": 0, "feasible_checked": 0, "failures": [], "max_abs": 0.0, "max_rel": 0.0,
               "per_variant": {}}
    for file in sorted((out / "cpp_runs").glob("*.json.gz")):
        with gzip.open(file, "rt") as stream:
            run = json.load(stream)
        summary["runs"] += 1
        problem = Problem(ref, run["instance"], run["radius"], run["matched"], run["reward_only"])
        tasks = len(problem.rewards) - 2
        key = ("matched_reward_only" if run["reward_only"] else "matched") if run["matched"] else "native"
        stats = summary["per_variant"].setdefault(key, {"solutions": 0, "feasible_checked": 0, "failures": 0})
        for index, cc in enumerate(run["solutions"]):
            solution = problem.solution(matrix_from_paths(cc["paths"], tasks))
            rows = problem.evaluate_rows([solution])
            py = rows[0]
            summary["solutions"] += 1
            stats["solutions"] += 1
            if not (cc["budget_valid"] and cc["constant_connected"]):
                continue
            summary["feasible_checked"] += 1
            stats["feasible_checked"] += 1
            where = f"{file.name}#{index}"
            bad = []
            if not (py["budget_valid"] and py["constant_connected"]):
                bad.append({"field": "feasibility", "python": [py["budget_valid"], py["constant_connected"]]})
            for field, a, b in [("reward", py["reward"], cc["reward"])] + [(f"score[{i}]", x, y) for i, (x, y) in enumerate(zip(solution.score, cc["score"]))]:
                diff = abs(a - b)
                if diff > ATOL + RTOL * abs(b):
                    bad.append({"field": field, "python": a, "cpp": b})
                else:
                    summary["max_abs"] = max(summary["max_abs"], diff)
                    if abs(b) > 1e-12:
                        summary["max_rel"] = max(summary["max_rel"], diff / abs(b))
            if bad:
                stats["failures"] += 1
                summary["failures"].append({"where": where, "issues": bad})
    (out / "reeval_summary.json").write_text(json.dumps(summary, indent=1))
    print(f"reeval: runs={summary['runs']} feasible_checked={summary['feasible_checked']} failures={len(summary['failures'])}", flush=True)
    return summary


# ----------------------------------------------------------------------------------------------------------
# Statistics and report
# ----------------------------------------------------------------------------------------------------------

def load_jsonl(path):
    return [json.loads(l) for l in path.read_text().splitlines()] if path.exists() else []


def mann_whitney(x, y):
    from scipy.stats import mannwhitneyu

    if len(set(x) | set(y)) <= 1:
        return 1.0
    return float(mannwhitneyu(x, y, alternative="two-sided").pvalue)


def sample(rows, threshold, key="best_reward"):
    out = []
    for r in rows:
        s = r["snapshots"][str(threshold)]
        out.append(0.0 if s[key] is None else float(s[key]) if key == "best_reward" else s[key])
    return np.array(out, dtype=float)


def cell_stats(py_rows, cc_rows, control_rows, alpha, reward_floor=1.0):
    result = {}
    for threshold in THRESHOLDS:
        py = sample(py_rows, threshold)
        cc = sample(cc_rows, threshold)
        se = math.sqrt(py.var(ddof=1) / len(py) + cc.var(ddof=1) / len(cc)) if len(py) > 1 and len(cc) > 1 else 0.0
        margin_rule = max(0.05 * py.mean(), reward_floor, 2 * se)
        diff = float(np.median(cc) - np.median(py))
        entry = {"n_python": len(py), "n_cpp": len(cc), "python_mean": float(py.mean()), "cpp_mean": float(cc.mean()),
                 "python_median": float(np.median(py)), "cpp_median": float(np.median(cc)), "median_diff": diff,
                 "margin_rule": margin_rule, "p_value": mann_whitney(py, cc)}
        entry["python_zero_fraction"] = float(np.mean(py == 0))
        entry["cpp_zero_fraction"] = float(np.mean(cc == 0))
        if control_rows:
            ctrl = sample(control_rows, threshold)
            entry["control_mean"] = float(ctrl.mean())
            entry["control_zero_fraction"] = float(np.mean(ctrl == 0))
            entry["control_median_diff"] = float(np.median(ctrl) - np.median(py))
            entry["control_p_value"] = mann_whitney(py, ctrl)
        entry["margin"] = max(margin_rule, abs(entry.get("control_median_diff", 0.0)))
        entry["pass_median"] = abs(diff) <= entry["margin"]
        entry["pass_mwu"] = entry["p_value"] >= alpha
        entry["pass_rule_only"] = abs(diff) <= margin_rule
        result[str(threshold)] = entry
    py_f = np.mean([r["snapshots"]["1.0"]["feasible"] for r in py_rows])
    cc_f = np.mean([r["snapshots"]["1.0"]["feasible"] for r in cc_rows])
    result["feasibility"] = {"python": float(py_f), "cpp": float(cc_f), "diff": float(cc_f - py_f), "n_python": len(py_rows), "n_cpp": len(cc_rows)}
    py_g = np.array([r["snapshots"]["1.0"]["eligible"] for r in py_rows], dtype=float)
    cc_g = np.array([r["snapshots"]["1.0"]["eligible"] for r in cc_rows], dtype=float)
    result["eligible"] = {"python_median": float(np.median(py_g)), "cpp_median": float(np.median(cc_g)),
                          "p_value": mann_whitney(py_g, cc_g), "pass_mwu": bool(mann_whitney(py_g, cc_g) >= alpha)}
    py_a = np.array([r["snapshots"]["1.0"]["archive_size"] for r in py_rows], dtype=float)
    cc_a = np.array([r["snapshots"]["1.0"]["archive_size"] for r in cc_rows], dtype=float)
    result["archive_size"] = {"python_median": float(np.median(py_a)), "cpp_median": float(np.median(cc_a)),
                              "rel_diff": float(abs(np.median(cc_a) - np.median(py_a)) / max(np.median(py_a), 1e-9))}
    result["archive_size"]["pass"] = result["archive_size"]["rel_diff"] <= 0.20
    py_e = [r["evals_per_s"] for r in py_rows if r["evals_per_s"]]
    cc_e = [r["evals_per_s"] for r in cc_rows if r["evals_per_s"]]
    result["evals_per_s"] = {"python_median": float(np.median(py_e)), "cpp_median": float(np.median(cc_e)),
                             "speedup": float(np.median(cc_e) / np.median(py_e))}
    return result


def statistics_layer(args, out):
    py = load_jsonl(out / "stat_python.jsonl")
    cc = load_jsonl(out / "stat_cpp.jsonl")
    cells = {}
    for variant in ("native", "matched", "matched_reward_only"):
        for name in INSTANCES:
            p = [r for r in py if r["instance"] == name and r["variant"] == variant and r["batch"] == "main"]
            c = [r for r in cc if r["instance"] == name and r["variant"] == variant]
            ctrl = [r for r in py if r["instance"] == name and r["variant"] == variant and r["batch"] == "control"]
            if p and c:
                cells[f"{variant}/{name}"] = cell_stats(p, c, ctrl, args.alpha)
    # Python-vs-Python control: the two batches against each other
    controls = {}
    for variant in ("native", "matched"):
        for name in CONTROL_INSTANCES:
            a = [r for r in py if r["instance"] == name and r["variant"] == variant and r["batch"] == "main"]
            b = [r for r in py if r["instance"] == name and r["variant"] == variant and r["batch"] == "control"]
            if a and b:
                controls[f"{variant}/{name}"] = {str(t): {"median_diff": float(np.median(sample(b, t)) - np.median(sample(a, t))),
                                                          "p_value": mann_whitney(sample(a, t), sample(b, t)),
                                                          "margin_rule": float(max(0.05 * sample(a, t).mean(), 1.0))}
                                                  for t in THRESHOLDS}
    pooled = {}
    for variant in ("native", "matched", "matched_reward_only"):
        p = [r for r in py if r["variant"] == variant and r["batch"] == "main"]
        c = [r for r in cc if r["variant"] == variant]
        if p and c:
            fp = np.mean([r["snapshots"]["1.0"]["feasible"] for r in p])
            fc = np.mean([r["snapshots"]["1.0"]["feasible"] for r in c])
            pooled[variant] = {"python": float(fp), "cpp": float(fc), "diff": float(fc - fp), "pass": abs(fc - fp) <= 0.02}
    summary = {"cap": args.cap, "alpha": args.alpha, "cells": cells, "controls": controls, "pooled_feasibility": pooled}
    (out / "stat_summary.json").write_text(json.dumps(summary, indent=1, default=lambda o: o.item() if hasattr(o, "item") else str(o)))
    return summary


def fmt(x, digits=3):
    return "n/a" if x is None else f"{x:.{digits}g}"


def write_report(args, out):
    exact = json.loads((out / "exact_summary.json").read_text()) if (out / "exact_summary.json").exists() else None
    stat = statistics_layer(args, out) if (out / "stat_python.jsonl").exists() and (out / "stat_cpp.jsonl").exists() else None
    reeval = json.loads((out / "reeval_summary.json").read_text()) if (out / "reeval_summary.json").exists() else None
    lines = ["# top_cc (C++) equivalence validation", "", f"Instances: {', '.join(INSTANCES)} (chao); R/D in {RD_VALUES} (radius = R/D * diameter).", ""]
    verdicts = {}
    if exact:
        ok = not exact["failures"]
        verdicts["exact"] = ok
        lines += ["## Layer 1: exact fixtures", "",
                  f"**{'PASS' if ok else 'FAIL'}**: {exact['compared']} numeric values compared in {len(exact['groups'])} groups; "
                  f"tolerance |a-b| <= 1e-9 + 1e-9|b|.", "",
                  f"- max abs difference over passing values: {exact['max_abs']:.3e}; max relative: {exact['max_rel']:.3e}",
                  f"- failures: {len(exact['failures'])}; borderline flag disagreements (listed, not failed): {len(exact['borderline'])}"]
        if exact.get("per_field_max"):
            lines += ["", "| field | max abs diff | max rel diff |", "|---|---|---|"]
            for k, v in sorted(exact["per_field_max"].items()):
                lines.append(f"| {k} | {v['abs']:.2e} | {v['rel']:.2e} |")
        for f in exact["failures"][:30]:
            lines.append(f"- FAIL {json.dumps(f)}")
        for f in exact["borderline"][:30]:
            lines.append(f"- borderline {json.dumps(f)}")
        lines.append("")
    if stat:
        lines += ["## Layer 2: statistical", "", f"Evaluation cap {stat['cap']}; two-sided Mann-Whitney alpha {stat['alpha']}; "
                  "median margin = max(5% of Python mean, 1 reward unit, 2 SE of the difference of means, |Python-vs-Python control median difference|).", "",
                  "| cell | cap% | py median | cpp median | diff | margin | rule-only margin | MWU p | median | MWU |", "|---|---|---|---|---|---|---|---|---|---|"]
        all_pass = True
        for key, c in stat["cells"].items():
            for t in THRESHOLDS:
                e = c[str(t)]
                all_pass &= e["pass_median"] and e["pass_mwu"]
                lines.append(f"| {key} | {int(t * 100)} | {fmt(e['python_median'])} | {fmt(e['cpp_median'])} | {fmt(e['median_diff'])} | {fmt(e['margin'])} | "
                             f"{fmt(e['margin_rule'])} | {fmt(e['p_value'])} | {'PASS' if e['pass_median'] else 'FAIL'} | {'PASS' if e['pass_mwu'] else 'FAIL'} |")
        lines += ["", "| cell | feasible py | feasible cpp | archive median py | cpp | archive within 20% | feasible-archive median py | cpp | MWU p | evals/s py | evals/s cpp | speedup |", "|---|---|---|---|---|---|---|---|---|---|---|---|"]
        for key, c in stat["cells"].items():
            f, a, s, g = c["feasibility"], c["archive_size"], c["evals_per_s"], c["eligible"]
            all_pass &= a["pass"] and g["pass_mwu"]
            lines.append(f"| {key} | {f['python']:.3f} | {f['cpp']:.3f} | {a['python_median']:g} | {a['cpp_median']:g} | {'PASS' if a['pass'] else 'FAIL'} | "
                         f"{g['python_median']:g} | {g['cpp_median']:g} | {fmt(g['p_value'])} ({'PASS' if g['pass_mwu'] else 'FAIL'}) | "
                         f"{s['python_median']:.0f} | {s['cpp_median']:.0f} | {s['speedup']:.1f}x |")
        lines += ["", "Pooled feasibility-rate difference (threshold 0.02):"]
        for variant, f in stat["pooled_feasibility"].items():
            all_pass &= f["pass"]
            lines.append(f"- {variant}: python {f['python']:.3f}, cpp {f['cpp']:.3f}, diff {f['diff']:+.3f} -> {'PASS' if f['pass'] else 'FAIL'}")
        lines += ["", "Python-vs-Python control (batch of 30 vs batch of 30; median difference, MWU p):"]
        for key, c in stat["controls"].items():
            lines.append(f"- {key}: " + "; ".join(f"{int(float(t) * 100)}%: diff {fmt(v['median_diff'])}, p {fmt(v['p_value'])}" for t, v in c.items()))
        verdicts["statistical"] = all_pass
        failing = [(k, t, c[str(t)]) for k, c in stat["cells"].items() for t in THRESHOLDS if not (c[str(t)]["pass_median"] and c[str(t)]["pass_mwu"])]
        total = sum(len(THRESHOLDS) for _ in stat["cells"])
        late = [f for f in failing if f[1] >= 0.25]
        lines += ["", f"**Statistical layer: {'PASS' if all_pass else 'FAIL'}**: {len(failing)} of {total} trace comparisons fail the protocol criteria "
                  f"({len(late)} at >= 25% of the cap).", ""]
        if failing:
            lines += ["Failing comparisons (mean and fraction of zero-reward runs at that trace point; zero means no feasible solution yet):", ""]
            for key, t, e in failing:
                lines.append(f"- {key} at {t * 100:g}% of cap: median py {fmt(e['python_median'])} vs cpp {fmt(e['cpp_median'])} (margin {fmt(e['margin'])}, MWU p {fmt(e['p_value'])}); "
                             f"mean py {fmt(e['python_mean'])} / python control {fmt(e.get('control_mean'))} / cpp {fmt(e['cpp_mean'])}; "
                             f"zero fraction py {e['python_zero_fraction']:.2f} / control {fmt(e.get('control_zero_fraction'), 2)} / cpp {e['cpp_zero_fraction']:.2f}")
            lines.append("")
    if reeval:
        ok = not reeval["failures"]
        verdicts["reeval"] = ok
        lines += ["## Layer 3: Python re-evaluation of C++ feasible solutions", "",
                  f"**{'PASS' if ok else 'FAIL'}**: {reeval['feasible_checked']} feasible solutions from {reeval['runs']} C++ runs re-evaluated "
                  f"({reeval['solutions']} archive solutions total); max abs diff {reeval['max_abs']:.2e}, max rel {reeval['max_rel']:.2e}.", ""]
        for variant, v in reeval["per_variant"].items():
            lines.append(f"- {variant}: {v['feasible_checked']} checked, {v['failures']} failures")
        for f in reeval["failures"][:30]:
            lines.append(f"- FAIL {json.dumps(f)}")
        lines.append("")
    lines += ["## Protocol details and caveats", "",
              "- One R/D per instance in the statistical layer (2 and 3 at 0.25, 4 and 5 at 0.5); the exact layer uses both R/D values on all four instances.",
              "- Trace points: 2.5, 10, 25, 50 and 100% of the cap. Each C++ trace point is a separate run with --max-evaluations at that fraction "
              "(deterministic prefix); each Python point is a snapshot of the archive when the cap fraction is first reached at a batch start (the C++ rule).",
              "- Evaluations per second are indicative only: Python ran 4 parallel workers on a shared machine, C++ ran serially; Python time excludes snapshots.",
              "- Matched reward-only: 10 seeds on two instances, no control batch.", ""]
    lines += ["## Not validated", "",
              "- Per-seed trajectories and exact operator draws (the Python baseline is not seed-deterministic; the C++ RNG is portable MT19937, not numpy).",
              "- Wall-clock behavior, deadline handling and multi-hour runs; tail events beyond 30 seeds per cell.",
              "- Instances beyond the four smallest; evaluation caps beyond the one used; multi_vis; random speeds/budgets.",
              "- The matched Python evaluator is the TOP-ICC library at 91b1ad6 (src/ overlaid with scripts/topcc/), the revision used for the earlier Python matched results.", ""]
    (out / "report.md").write_text("\n".join(lines))
    verdicts = {k: bool(v) for k, v in verdicts.items()}
    (out / "summary.json").write_text(json.dumps({"verdicts": verdicts, "cap": args.cap}, indent=1))
    print("\n".join(lines[:6]))
    print(json.dumps(verdicts))


# ----------------------------------------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("layer", choices=("prepare-ref", "exact", "stat-python", "stat-cpp", "reeval", "report"))
    parser.add_argument("--out", type=Path, default=PROJECT_ROOT / "results" / "validation-top-cc-cpp")
    parser.add_argument("--binary", default=str(PROJECT_ROOT / "cpp" / "build" / "top_cc"))
    parser.add_argument("--topicc-root", default="/tmp/topicc_ref", help="root holding src/__init__.py of the old TOP-ICC evaluator")
    parser.add_argument("--cap", type=int, default=5000, help="evaluation cap (Python wrapper and --max-evaluations)")
    parser.add_argument("--seeds", type=int, default=30)
    parser.add_argument("--reward-only-seeds", type=int, default=10)
    parser.add_argument("--exact-random", type=int, default=200)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--alpha", type=float, default=0.01)
    parser.add_argument("--no-control", action="store_true")
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    if args.layer == "prepare-ref":
        prepare_ref(out, args.topicc_root)
    elif args.layer == "exact":
        exact_layer(args, out, reference(out, args.topicc_root))
    elif args.layer == "stat-python":
        stat_python(args, out)
    elif args.layer == "stat-cpp":
        stat_cpp(args, out)
    elif args.layer == "reeval":
        reeval_layer(args, out, reference(out, args.topicc_root))
    else:
        write_report(args, out)


if __name__ == "__main__":
    main()
