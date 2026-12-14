"""Chronological vector-clock propagation with exact-event/left-limit phases."""

import numpy as np

from ...entities.evaluation.CommunicationResult import CommunicationResult
from ...entities.evaluation.ClockCheckpoint import ClockCheckpoint
from ...entities.evaluation.ContactRecord import ContactRecord
from ..motion.trajectory import AgentTrajectory
from .contact_index import build_contact_index
from .contacts import merge_intervals, pair_contacts, pair_contacts_suffix


def components(num_agents: int, edges: list[tuple[int, int]]) -> list[list[int]]:
    parent = list(range(num_agents))

    def root(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for m, n in edges:
        a, b = root(m), root(n)
        if a != b:
            parent[b] = a
    groups = {}
    for m in range(num_agents):
        groups.setdefault(root(m), []).append(m)
    return list(groups.values())


def propagate(clock: np.ndarray, time: float, edges: list[tuple[int, int]]) -> None:
    np.fill_diagonal(clock, time)
    for group in components(len(clock), edges):
        clock[group, :] = np.max(clock[group, :], axis=0)


def update_information(
    clock: np.ndarray,
    time: float,
    edges: list[tuple[int, int]],
    relay_policy: str,
) -> None:
    np.fill_diagonal(clock, time)
    if relay_policy == "full":
        for group in components(len(clock), edges):
            clock[group, :] = np.max(clock[group, :], axis=0)
    elif relay_policy == "direct":
        for first, second in edges:
            clock[first, second] = time
            clock[second, first] = time
    else:
        for group in components(len(clock), edges):
            clock[np.ix_(group, group)] = time


def sweep(
    num_agents: int,
    horizon: float,
    records: list[ContactRecord],
    recurrence_bound: float | None = None,
    relay_policy: str = "full",
    *,
    track_indirect_updates: bool = False,
) -> CommunicationResult:
    if num_agents < 1 or horizon < 0:
        raise ValueError("Invalid mission dimensions")
    if relay_policy not in ("direct", "simultaneous", "full"):
        raise ValueError("Unknown relay policy")
    links = [
        (m, n, s, e)
        for record in records
        for m, n in [record.agents]
        for s, e in record.effective
    ]
    if any(
        not (0 <= m < n < num_agents and 0 <= s <= e <= horizon) for m, n, s, e in links
    ):
        raise ValueError("Invalid effective link")
    breakpoints = sorted({0.0, horizon, *(t for _, _, s, e in links for t in (s, e))})
    clock = np.zeros((num_agents, num_agents))
    history = []
    delta = 0.0
    bottleneck = None
    mask = ~np.eye(num_agents, dtype=bool)
    pair_peaks = np.zeros((num_agents, num_agents))
    excess = 0.0
    previous_ages = np.zeros((num_agents, num_agents))
    checkpoints = []
    indirect_updates = set()

    def apply_update(time, phase, edges):
        before = clock.copy() if track_indirect_updates and relay_policy == "full" else None
        update_information(clock, time, edges, relay_policy)
        if before is not None:
            direct_edges = {tuple(sorted(edge)) for edge in edges}
            membership = {}
            adjacency = [[] for _ in range(num_agents)]
            for first, second in direct_edges:
                adjacency[first].append(second)
                adjacency[second].append(first)
            for group_index, group in enumerate(components(num_agents, edges)):
                for agent in group:
                    membership[agent] = group_index
            changed = np.argwhere(np.abs(clock - before) > 1e-12)
            for receiver, source in changed:
                if receiver == source or tuple(sorted((int(receiver), int(source)))) in direct_edges:
                    continue
                kind = (
                    "simultaneous"
                    if membership[int(receiver)] == membership[int(source)]
                    else "temporal"
                )
                hops = None
                if kind == "simultaneous":
                    distances = {int(receiver): 0}
                    queue = [int(receiver)]
                    while queue and int(source) not in distances:
                        node = queue.pop(0)
                        for other in adjacency[node]:
                            if other not in distances:
                                distances[other] = distances[node] + 1
                                queue.append(other)
                    hops = distances.get(int(source))
                indirect_updates.add(
                    (float(time), phase, kind, int(source), int(receiver), hops)
                )

    def age(time, phase):
        nonlocal delta, bottleneck
        if num_agents == 1:
            return 0.0
        ages = np.where(mask, time - clock, -np.inf)
        value = float(np.max(ages))
        np.maximum(pair_peaks, np.where(mask, ages, 0.0), out=pair_peaks)
        if value > delta:
            receiver, source = np.unravel_index(np.argmax(ages), ages.shape)
            delta = value
            bottleneck = (int(source), int(receiver), float(time), phase)
        return value

    previous = 0.0
    for t in breakpoints:
        if t > previous:
            middle = (previous + t) / 2
            apply_update(
                t,
                "open_interval",
                [(m, n) for m, n, s, e in links if s < middle < e],
            )
        left_ages = np.where(mask, t - clock, 0.0)
        if recurrence_bound is not None and t > previous:
            # Ages are affine between contact events. Integrate the positive
            # part of each directed pair's line exactly, including crossings.
            start = previous_ages[mask] - recurrence_bound
            end = left_ages[mask] - recurrence_bound
            duration = t - previous
            both = np.logical_and(start > 0, end > 0)
            rising = np.logical_and(start <= 0, end > 0)
            falling = np.logical_and(start > 0, end <= 0)
            excess += float(np.sum((start[both] + end[both]) * duration / 2))
            excess += float(
                np.sum(
                    end[rising] ** 2 * duration / (2 * (end[rising] - start[rising]))
                )
            )
            excess += float(
                np.sum(
                    start[falling] ** 2
                    * duration
                    / (2 * (start[falling] - end[falling]))
                )
            )
        left = age(t, "left")
        apply_update(
            t,
            "event",
            [(m, n) for m, n, s, e in links if s <= t <= e],
        )
        exact = age(t, "event")
        history.append((float(t), left, exact))
        active = tuple(
            sorted((m, n) for m, n, s, e in links if s <= t <= e)
        )
        checkpoints.append(
            ClockCheckpoint(
                float(t),
                tuple(tuple(float(value) for value in row) for row in clock),
                active,
            )
        )
        previous = t
        previous_ages = np.where(mask, t - clock, 0.0)
    index = build_contact_index(records, num_agents)
    return CommunicationResult(
        delta,
        tuple(records),
        tuple(history),
        tuple(tuple(float(x) for x in row) for row in clock),
        bottleneck,
        pair_peaks=tuple(tuple(float(x) for x in row) for row in pair_peaks),
        integrated_excess=excess,
        index=index,
        checkpoints=tuple(checkpoints),
        relay_policy=relay_policy,
        indirect_clock_updates=tuple(sorted(indirect_updates)) if track_indirect_updates else (),
    )


def evaluate_communication(
    trajectories: tuple[AgentTrajectory, ...],
    rssi_threshold: float,
    recurrence_bound: float | None = None,
    *,
    relay_policy: str = "full",
    parent_communication: CommunicationResult | None = None,
    reusable_agents: set[int] | None = None,
    parent_horizon: float | None = None,
    metrics: dict | None = None,
    timing_impacts=(),
) -> CommunicationResult:
    horizon = max(t.completion_time for t in trajectories)
    records = []
    reusable = reusable_agents or set()
    previous = (
        {record.agents: record for record in parent_communication.contacts}
        if parent_communication is not None
        else {}
    )
    cutoffs = {impact.agent: impact.first_changed_time for impact in timing_impacts}
    for m in range(len(trajectories)):
        for n in range(m + 1, len(trajectories)):
            old = previous.get((m, n))
            if (
                m in reusable
                and n in reusable
                and old is not None
                and parent_horizon == horizon
            ):
                records.append(old)
                if metrics is not None:
                    metrics["pairs_reused"] += 1
            elif old is not None and parent_horizon is not None:
                affected_times = [
                    cutoffs.get(agent, 0.0) for agent in (m, n) if agent not in reusable
                ]
                cutoff = min(
                    [horizon, parent_horizon, *affected_times]
                    if affected_times
                    else [horizon, parent_horizon]
                )
                prefix = tuple(
                    (start, min(end, cutoff))
                    for start, end in old.effective
                    if start <= cutoff
                )
                suffix = pair_contacts_suffix(
                    trajectories[m],
                    trajectories[n],
                    horizon,
                    rssi_threshold,
                    cutoff,
                )
                combined = merge_intervals((*prefix, *suffix))
                records.append(ContactRecord((m, n), combined, combined))
                if metrics is not None:
                    if prefix:
                        metrics["pairs_partially_rebuilt"] += 1
                        metrics["contact_prefix_intervals_reused"] += len(prefix)
                    else:
                        metrics["pairs_rebuilt"] += 1
            else:
                raw = pair_contacts(
                    trajectories[m], trajectories[n], horizon, rssi_threshold
                )
                records.append(ContactRecord((m, n), raw, raw))
                if metrics is not None:
                    metrics["pairs_rebuilt"] += 1
    return sweep(
        len(trajectories), horizon, records, recurrence_bound, relay_policy
    )
