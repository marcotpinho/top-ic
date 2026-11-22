"""Incremental reconstruction of a route trajectory after a local edit."""

from dataclasses import replace
from itertools import pairwise

from ...entities.evaluation.RouteTimeline import RouteTimeline
from ...entities.evaluation.TimingImpact import TimingImpact
from ...entities.motion.AgentTrajectory import AgentTrajectory
from ...entities.motion.State import State
from ...entities.routing.Visit import Visit
from ...entities.search.RouteEdit import RouteEdit
from ...entities.routing.Solution import Solution
from ...entities.problem.Problem import Problem
from .trajectory import connect


def reconstruct_connection_suffix(
    agent: int,
    route: tuple[Visit, ...],
    parent: Solution,
    edit: RouteEdit,
    problem: Problem,
) -> tuple[AgentTrajectory, tuple, RouteTimeline, TimingImpact, int, int]:
    """Reuse connectors before the first edit and rebuild the remaining suffix."""
    old_trajectory = parent.evaluation.trajectories[agent]
    old_timeline = parent.evaluation.timelines[agent]
    connector = min(max(0, edit.first_changed_connector), len(route) - 2)
    piece_end = old_timeline.connector_piece_ranges[connector][0]
    pieces = list(old_trajectory.pieces[:piece_end])
    durations = list(old_timeline.connector_durations[:connector])
    ranges = list(old_timeline.connector_piece_ranges[:connector])
    times = list(old_timeline.visit_times[: connector + 1])
    elapsed = times[-1][0]
    rebuilt = 0
    for start, end in pairwise(route[connector:]):
        connection = connect(
            State(start.position, start.velocity),
            State(end.position, end.velocity),
            problem.limits[agent],
        )
        rebuilt += 1
        piece_start = len(pieces)
        pieces.extend(
            replace(piece, start_time=piece.start_time + elapsed)
            for piece in connection.pieces
        )
        ranges.append((piece_start, len(pieces)))
        durations.append(connection.duration)
        elapsed += connection.duration
        times.append((elapsed, elapsed))
    trajectory = AgentTrajectory(
        tuple(pieces),
        elapsed,
        State(route[0].position, route[0].velocity),
        State(route[-1].position, route[-1].velocity),
    )
    frozen_times = tuple(times)
    timeline = RouteTimeline(tuple(durations), tuple(ranges), frozen_times, elapsed)
    old_completion = old_timeline.completion_time
    impact = TimingImpact(
        agent,
        connector,
        old_timeline.visit_times[connector][0],
        old_completion,
        elapsed,
        tuple(
            frozen_times[index][0] - old_timeline.visit_times[index][0]
            for index in range(min(len(frozen_times), len(old_timeline.visit_times)))
        ),
    )
    return trajectory, frozen_times, timeline, impact, connector, rebuilt
