from math import hypot

from ...entities.evaluation.ContactInterval import ContactInterval
from ...entities.evaluation.ContactSlack import ContactSlack
from ...entities.evaluation.ContactWitness import ContactWitness
from ...entities.evaluation.PairContactIndex import PairContactIndex


def build_contact_index(records, num_agents: int) -> PairContactIndex:
    intervals = []
    by_pair = []
    by_agent = [[] for _ in range(num_agents)]
    for record in records:
        ids = []
        for start, end in record.effective:
            identifier = len(intervals)
            intervals.append(ContactInterval(identifier, record.agents, start, end))
            ids.append(identifier)
            for agent in record.agents:
                by_agent[agent].append(identifier)
        by_pair.append(tuple(ids))
    return PairContactIndex(
        tuple(intervals),
        tuple(by_pair),
        tuple(tuple(ids) for ids in by_agent),
    )


def contacts_at_risk(
    index: PairContactIndex, agents: tuple[int, ...], cutoff: float
) -> tuple[int, ...]:
    selected = set()
    for agent in agents:
        selected.update(index.by_agent[agent])
    return tuple(
        identifier
        for identifier in sorted(selected)
        if index.intervals[identifier].end >= cutoff
    )


def build_contact_certificates(index, trajectories, limits, radius: float):
    witnesses = []
    slacks = []
    for interval in index.intervals:
        time = (interval.start + interval.end) / 2
        first, second = interval.agents
        a = trajectories[first].state(time).position
        b = trajectories[second].state(time).position
        distance = hypot(a[0] - b[0], a[1] - b[1])
        speed_bound = hypot(*limits[first].velocity) + hypot(*limits[second].velocity)
        temporal = min(time - interval.start, interval.end - time)
        margin = max(0.0, radius - distance)
        certified = temporal if speed_bound <= 0 else min(temporal, margin / speed_bound)
        witnesses.append(ContactWitness(interval.id, time, margin))
        slacks.append(ContactSlack(interval.id, certified, certified))
    return tuple(witnesses), tuple(slacks)
