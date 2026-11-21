from dataclasses import replace

from ...entities.routing.Solution import Solution
from ...entities.search.CandidateImpact import CandidateImpact
from ...entities.search.RouteEdit import RouteEdit


def _physical(visit):
    return visit.kind, visit.position, visit.velocity, visit.task_id


def infer_route_edit(
    parent: Solution, candidate: Solution, agent: int
) -> RouteEdit | None:
    old = parent.routes[agent]
    new = candidate.routes[agent]
    prefix = 0
    while prefix < min(len(old), len(new)) and _physical(old[prefix]) == _physical(new[prefix]):
        prefix += 1
    if prefix == len(old) == len(new):
        return None
    suffix = 0
    while (
        suffix < len(old) - prefix
        and suffix < len(new) - prefix
        and _physical(old[-1 - suffix]) == _physical(new[-1 - suffix])
    ):
        suffix += 1
    old_suffix = len(old) - suffix
    new_suffix = len(new) - suffix
    last = max(prefix, old_suffix - 1, new_suffix - 1)
    return RouteEdit(
        agent,
        prefix,
        last,
        max(0, prefix - 1),
        old_suffix,
        new_suffix,
    )


def infer_candidate_impact(
    parent: Solution, candidate: Solution, agents=None
) -> CandidateImpact | None:
    selected = range(len(parent.routes)) if agents is None else agents
    edits = tuple(
        edit
        for agent in selected
        if (edit := infer_route_edit(parent, candidate, agent)) is not None
    )
    return CandidateImpact(edits) if edits else None


def with_impact(parent: Solution, candidate: Solution, agents=None) -> Solution:
    return replace(candidate, impact=infer_candidate_impact(parent, candidate, agents))
