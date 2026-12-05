"""Regression checks for geometric alignment during budget repair."""

import json
from dataclasses import replace
from pathlib import Path
from time import perf_counter

from topcc.core.repair.budget_repair import (
    _drop_choices,
    preview_solution,
    repair_over_budget,
)
from topcc.core.routing.headings import _speed_fraction, geometric_velocity
from topcc.entities.evaluation.Evaluator import Evaluator
from topcc.entities.problem.Config import Config
from topcc.entities.problem.MotionLimits import MotionLimits
from topcc.entities.problem.Problem import Problem
from topcc.entities.problem.Task import Task
from topcc.entities.routing.Solution import Solution
from topcc.entities.routing.Visit import Visit
from topcc.entities.search.Runner import Runner


ROOT = Path(__file__).resolve().parents[1]


def route(offset=0.0, free=True):
    visits = [
        Visit(f"s{offset}", "START", (0, offset), (1, 0)),
        Visit(f"a{offset}", "TASK", (1, offset), (1, 0), f"a{offset}"),
    ]
    if free:
        visits.append(Visit(f"f{offset}", "FREE", (2, 1 + offset), (1, 0)))
    visits.extend(
        (
            Visit(f"c{offset}", "TASK", (3, 2 + offset), (1, 0), f"c{offset}"),
            Visit(f"e{offset}", "END", (4, 2 + offset), (1, 0)),
        )
    )
    return tuple(visits)


def direct_route():
    return (
        Visit("ds", "START", (0, 0), (1, 0)),
        Visit("de", "END", (4, 2), (1, 0)),
    )


def problem(budgets=(4.2, 5.0)):
    return Problem(
        (
            Task("a0", (1, 0), 1),
            Task("c0", (3, 2), 2),
            Task("a20", (1, 20), 1),
            Task("c20", (3, 22), 2),
        ),
        (0, 0),
        (4, 2),
        budgets,
        (MotionLimits((3, 3), (2, 2)),) * 2,
        ((1, 0), (1, 0)),
    )


def main():
    config = Config(
        max_seconds=60,
        max_evaluations=500,
        comm_range=0.5,
        recurrence_bound=10.0,
        communication_repair_enabled=False,
    )
    instance = problem((2.7, 5.0))
    runner = Runner(instance, config)
    runner.started = perf_counter()
    source = Solution((route(0, free=False), direct_route()))
    initial = preview_solution(runner, source)
    task_choices = _drop_choices(runner, source, initial, "TASK")
    assert task_choices
    task_candidate = task_choices[0][-2]
    changed_heading = task_candidate.routes[0][1].velocity
    expected_heading = geometric_velocity(
        task_candidate.routes[0],
        1,
        instance.limits[0],
        _speed_fraction(source.routes[0][1].velocity, instance.limits[0]),
    )
    assert changed_heading == expected_heading
    assert changed_heading != source.routes[0][1].velocity

    # A zero-length side falls back to the remaining route direction or old velocity.
    degenerate = (
        Visit("s", "START", (0, 0), (1, 0)),
        Visit("p", "TASK", (1, 0), (1, 0), "a0"),
        Visit("q", "FREE", (1, 0), (0, 1)),
        Visit("e", "END", (2, 0), (1, 0)),
    )
    degenerate_velocity = geometric_velocity(
        degenerate, 1, instance.limits[0], 0.5
    )
    assert degenerate_velocity != (0.0, 0.0)
    sharp_turn = (
        Visit("s2", "START", (0, 0), (1, 0)),
        Visit("p2", "TASK", (1, 0), (1, 0), "a0"),
        Visit("q2", "TASK", (1, 1), (1, 0), "c0"),
        Visit("e2", "END", (2, 1), (1, 0)),
    )
    assert geometric_velocity(sharp_turn, 1, instance.limits[0], 1.0) == (
        geometric_velocity(sharp_turn, 1, instance.limits[0], 0.8)
    )

    free_instance = Problem(
        (Task("a0", (1, 0), 1), Task("c0", (3, 2), 2)),
        (0, 0),
        (4, 2),
        (4.2,),
        (instance.limits[0],),
        ((1, 0),),
    )
    free_runner = Runner(free_instance, config)
    free_runner.started = perf_counter()
    free_source = Solution((route(0),))
    free_preview = preview_solution(free_runner, free_source)
    free_repaired, free_record = repair_over_budget(
        free_runner, free_source, free_preview
    )
    assert free_repaired is not None
    assert free_record["free_waypoints_dropped"] == ["f0"]

    repaired, record = repair_over_budget(runner, source, initial)
    assert repaired is not None
    assert record["tasks_dropped"]
    assert record["free_waypoints_dropped"] == []
    assert repaired.routes[1] == source.routes[1]
    fresh_preview = preview_solution(runner, repaired)
    assert fresh_preview.completion_times == tuple(record["final_completion_times"])
    assert fresh_preview.completion_times == tuple(
        sum(row) for row in fresh_preview.connection_times
    )
    assert all(
        usage <= budget + config.budget_tolerance
        for usage, budget in zip(fresh_preview.resource_values, instance.budget_limits)
    )

    parent = runner.evaluator.evaluate(
        Solution((direct_route(), direct_route()))
    )
    assert parent.evaluation.valid
    admitted = runner.evaluate(source, "geometry_regression", parent=parent)
    assert admitted is not None
    cached_eval = admitted.evaluation
    fresh_eval = Evaluator(instance, config).evaluate(admitted).evaluation
    compared_fields = (
        "valid",
        "objectives",
        "completion_times",
        "reached_tasks",
        "trajectories",
        "peak_staleness",
        "comm_violation",
        "communication",
        "visit_times",
        "motion_budget_valid",
        "timelines",
        "contact_index",
        "contact_witnesses",
        "contact_slacks",
    )
    assert all(
        getattr(cached_eval, name) == getattr(fresh_eval, name)
        for name in compared_fields
    )
    assert cached_eval.valid and cached_eval.communication is not None
    assert admitted.key in {item.key for item in runner.archive.front}

    near_boundary = replace(
        instance,
        time_budgets=tuple(
            value - config.budget_tolerance / 2
            for value in fresh_preview.completion_times
        ),
    )
    assert Evaluator(near_boundary, config).check_budgets(
        fresh_preview.completion_times, repaired
    )
    outside = replace(
        instance,
        time_budgets=tuple(
            value - 2 * config.budget_tolerance
            for value in fresh_preview.completion_times
        ),
    )
    assert not Evaluator(outside, config).check_budgets(
        fresh_preview.completion_times, repaired
    )

    result = {
        "suite": "budget-geometry",
        "status": "ok",
        "checks": [
            "task removal changes bisector/cap-aligned heading",
            "degenerate segment retains a nonzero heading",
            "sharp-turn angular cap limits fractions above the corner cap",
            "FREE and cooperative TASK repair recompute previews and preserve other routes",
            "fresh evaluation matches cached communication and trajectory result",
            "repaired candidate is admitted to feasible archive",
            "budget admission boundary respects tolerance",
        ],
        "initial_completion_times": initial.completion_times,
        "repaired_completion_times": fresh_preview.completion_times,
        "archive_front_size": len(runner.archive.front),
    }
    output = ROOT / "results/validation/budget-geometry/result.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
