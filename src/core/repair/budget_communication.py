"""Local contact preservation when a budget repair removes a FREE visit."""

from typing import TYPE_CHECKING

from ..evaluation.contacts import (
    merge_intervals,
    range_intervals,
    trajectory_pieces,
)

if TYPE_CHECKING:
    from ...entities.search.Runner import Runner


def _contacts(pieces, other, horizon, radius, start, end):
    intervals = []
    other_pieces = trajectory_pieces(other, horizon)
    for first in pieces:
        if first.start_time > end or first.start_time + first.duration < start:
            continue
        for second in other_pieces:
            left = max(start, first.start_time, second.start_time)
            right = min(
                end,
                first.start_time + first.duration,
                second.start_time + second.duration,
            )
            if right < left:
                continue
            a = first.state(max(0.0, left - first.start_time))
            b = second.state(max(0.0, left - second.start_time))
            local = range_intervals(
                tuple(x - y for x, y in zip(a.position, b.position)),
                tuple(x - y for x, y in zip(a.velocity, b.velocity)),
                tuple(x - y for x, y in zip(first.acceleration, second.acceleration)),
                right - left,
                radius,
            )
            intervals.extend((left + s, left + e) for s, e in local)
    return merge_intervals(intervals)


def preserves_local_contacts(
    runner: "Runner",
    old_trajectories: tuple,
    new_trajectories: tuple,
    agent: int,
    old_start: float,
    old_end: float,
    new_start: float,
    new_end: float,
) -> bool:
    horizon = max(
        trajectory.completion_time
        for trajectory in (*old_trajectories, *new_trajectories)
    )
    tolerance = runner.config.contact_tolerance
    for other_agent, other in enumerate(new_trajectories):
        if runner.exhausted():
            return False
        if other_agent == agent:
            continue
        old = _contacts(
            old_trajectories[agent].pieces,
            old_trajectories[other_agent],
            horizon,
            runner.config.comm_range,
            old_start,
            old_end,
        )
        if not old:
            continue
        new = _contacts(
            new_trajectories[agent].pieces,
            other,
            horizon,
            runner.config.comm_range,
            new_start,
            new_end,
        )
        if any(
            not any(c <= a + tolerance and d >= b - tolerance for c, d in new)
            for a, b in old
        ):
            return False
    return True
