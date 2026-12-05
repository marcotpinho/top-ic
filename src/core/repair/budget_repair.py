"""Restore explicit resource budgets by minimizing reward per resource saved."""

from collections import Counter
from dataclasses import replace
from itertools import accumulate
from typing import TYPE_CHECKING

from ...entities.repair.RoutePreview import RoutePreview
from ...entities.routing.Solution import Solution
from ..evaluation.scheduling import schedule
from ..motion.trajectory import MotionError, State, connect
from ..neighborhoods.common import edited
from ..routing.headings import _speed_fraction, geometric_velocity
from ..routing.benchmark import decode_structural
from ..search.profiling import profiling
from .budget_communication import preserves_local_contacts

if TYPE_CHECKING:
    from ...entities.search.Runner import Runner


def preview_solution(runner: "Runner", solution: Solution) -> RoutePreview:
    """Compute route times once without reward or communication evaluation."""
    with profiling(runner.profile, "budget_precheck_seconds"):
        timing, durations = schedule(solution.routes, runner.problem)
        completions = tuple(route[-1][0] for route in timing)
        return RoutePreview(completions, durations, runner.problem.budget_usage(solution.routes, completions))


def _preview_removal(
    runner: "Runner",
    current: RoutePreview,
    candidate: Solution,
    agent: int,
    index: int,
) -> RoutePreview:
    with profiling(runner.profile, "budget_precheck_seconds"):
        old = current.connection_times[agent]
        route = candidate.routes[agent]
        first = max(0, index - 2)
        last = min(index, len(route) - 2)
        changed = tuple(
            connect(
                State(route[edge].position, route[edge].velocity),
                State(route[edge + 1].position, route[edge + 1].velocity),
                runner.problem.limits[agent],
            ).duration
            for edge in range(first, last + 1)
        )
        durations = (*old[:first], *changed, *old[index + 2 :])
        completion = sum(durations)
        completions = list(current.completion_times)
        completions[agent] = completion
        resources = runner.problem.budget_usage(candidate.routes, tuple(completions))
        return RoutePreview(
            tuple(completions),
            tuple(
                durations if item == agent else row
                for item, row in enumerate(current.connection_times)
            ),
            resources,
        )


def _drop_choices(
    runner: "Runner", solution: Solution, current: RoutePreview, kind: str
) -> list[tuple[float, float, float, int, int, Solution, RoutePreview]]:
    """Rank removals within the current FREE or TASK repair phase."""
    choices: list[tuple[float, float, float, int, int, Solution, RoutePreview]] = []
    task_counts = Counter(
        visit.task_id
        for route in solution.routes
        for visit in route
        if visit.kind == "TASK"
    )
    rewards = {task.id: task.reward for task in runner.problem.tasks}
    trajectories = None
    for agent, route in enumerate(solution.routes):
        budget = runner.problem.budget_limits[agent]
        if current.resource_values[agent] <= budget + runner.config.budget_tolerance:
            continue
        for visit_index, visit in enumerate(route[1:-1], 1):
            if runner.exhausted():
                return choices
            if visit.kind != kind:
                continue
            candidate_route = (*route[:visit_index], *route[visit_index + 1 :])
            candidate = edited(solution, agent, candidate_route)
            if runner.config.structural_decoder:
                candidate = replace(
                    decode_structural(candidate, runner.problem),
                    impact=None,
                )
            elif runner.config.optimize_velocities:
                aligned = list(candidate.routes[agent])
                for neighbor in (visit_index - 1, visit_index):
                    if 0 < neighbor < len(aligned) - 1:
                        visit = aligned[neighbor]
                        velocity = geometric_velocity(
                            aligned,
                            neighbor,
                            runner.problem.limits[agent],
                            _speed_fraction(
                                visit.velocity, runner.problem.limits[agent]
                            ),
                        )
                        if velocity != visit.velocity:
                            aligned[neighbor] = replace(visit, velocity=velocity)
                routes = list(candidate.routes)
                routes[agent] = tuple(aligned)
                candidate = replace(
                    candidate, routes=tuple(routes), evaluation=None, impact=None
                )
            try:
                preview = _preview_removal(
                    runner, current, candidate, agent, visit_index
                )
            except (MotionError, ValueError):
                preview = None
            finally:
                runner.counts["budget_repair_probes"] += 1
            if preview is None:
                continue
            resource_saved = (
                current.resource_values[agent] - preview.resource_values[agent]
            )
            if resource_saved <= runner.config.budget_tolerance:
                continue
            if kind == "FREE":
                runner.counts["budget_free_contact_checks"] += 1
                try:
                    with profiling(runner.profile, "budget_contact_check_seconds"):
                        if trajectories is None:
                            timing = tuple(
                                tuple(
                                    (time, time)
                                    for time in accumulate(durations, initial=0.0)
                                )
                                for durations in current.connection_times
                            )
                            trajectories, _ = runner.evaluator.build_trajectories(
                                solution, timing
                            )
                        candidate_timing = tuple(
                            tuple(
                                (time, time)
                                for time in accumulate(durations, initial=0.0)
                            )
                            for durations in preview.connection_times
                        )
                        candidate_trajectories, _ = runner.evaluator.build_trajectories(
                            candidate, candidate_timing
                        )
                        first = max(0, visit_index - 2)
                        last = min(visit_index + 1, len(route) - 2)
                        new_last = min(visit_index, len(candidate.routes[agent]) - 2)
                        preserves = preserves_local_contacts(
                            runner,
                            trajectories,
                            candidate_trajectories,
                            agent,
                            sum(current.connection_times[agent][:first]),
                            sum(current.connection_times[agent][: last + 1]),
                            sum(preview.connection_times[agent][:first]),
                            sum(preview.connection_times[agent][:new_last + 1]),
                        )
                except (MotionError, ValueError):
                    preserves = False
                if not preserves:
                    runner.counts["budget_free_contact_rejections"] += 1
                    continue
            reward_lost = (
                rewards[visit.task_id]
                if visit.kind == "TASK" and task_counts[visit.task_id] == 1
                else 0.0
            )
            ratio = reward_lost / resource_saved
            choices.append(
                (
                    ratio,
                    reward_lost,
                    -resource_saved,
                    agent,
                    visit_index,
                    candidate,
                    preview,
                )
            )
    return choices


def repair_over_budget(
    runner: "Runner", solution: Solution, preview: RoutePreview
) -> tuple[Solution | None, dict]:
    """Drop locally contact-preserving FREE visits first, then TASK visits.

    FREE removals preserve contacts on the edited segment as a local heuristic.
    TASK removals minimize reward lost per second saved. No communication
    propagation is evaluated before the candidate meets the time budgets.
    """
    with profiling(runner.profile, "budget_repair_seconds"):
        current_solution = solution
        current = preview
        dropped: list[str] = []
        free_dropped: list[str] = []
        total_reward_lost = 0.0
        for kind in ("FREE", "TASK"):
            while any(
                usage > budget + runner.config.budget_tolerance
                for usage, budget in zip(
                    current.resource_values, runner.problem.budget_limits
                )
            ):
                if runner.exhausted():
                    break
                choices = _drop_choices(runner, current_solution, current, kind)
                if not choices:
                    break
                _, reward_lost, _, agent, visit_index, candidate, candidate_preview = (
                    min(choices)
                )
                visit = current_solution.routes[agent][visit_index]
                if visit.kind == "TASK":
                    dropped.append(visit.task_id)
                else:
                    free_dropped.append(visit.id)
                total_reward_lost += reward_lost
                current_solution, current = candidate, candidate_preview
        within_budgets = all(
            usage <= budget + runner.config.budget_tolerance
            for usage, budget in zip(
                current.resource_values, runner.problem.budget_limits
            )
        )
    record = {
        "free_removal_policy": "local_contact_preservation",
        "initial_completion_times": list(preview.completion_times),
        "final_completion_times": list(current.completion_times),
        "tasks_dropped": dropped,
        "free_waypoints_dropped": free_dropped,
        "team_reward_lost": total_reward_lost,
        "within_budgets": within_budgets,
    }
    return (current_solution if within_budgets else None), record
