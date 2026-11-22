"""Common deterministic structural decoder for controlled comparisons."""

from dataclasses import replace

from ...entities.routing.Solution import Solution
from .headings import geometric_velocity


def decode_structural(solution, problem):
    routes = []
    for agent, source in enumerate(solution.routes):
        route = [visit for visit in source if visit.kind != "FREE"]
        for index, visit in enumerate(route):
            velocity = (
                problem.initial_velocities[agent]
                if index in (0, len(route) - 1)
                else geometric_velocity(route, index, problem.limits[agent], 0.5)
            )
            route[index] = replace(visit, velocity=velocity)
        routes.append(tuple(route))
    return Solution(tuple(routes))
