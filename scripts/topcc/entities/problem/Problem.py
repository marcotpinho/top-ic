from dataclasses import dataclass
from math import isfinite

from ...core.problem.config import Vector, moving_velocity, vector
from .MotionLimits import MotionLimits
from .Task import Task


@dataclass(frozen=True)
class Problem:
    tasks: tuple[Task, ...]
    start: Vector
    end: Vector
    time_budgets: tuple[float, ...]
    limits: tuple[MotionLimits, ...]
    initial_velocities: tuple[Vector, ...]
    name: str = "instance"
    schema_version: int = 1
    budget_unit: str = "seconds"

    def __post_init__(self):
        object.__setattr__(self, "tasks", tuple(self.tasks))
        object.__setattr__(self, "start", vector(self.start))
        object.__setattr__(self, "end", vector(self.end))
        object.__setattr__(
            self, "time_budgets", tuple(float(x) for x in self.time_budgets)
        )
        object.__setattr__(self, "limits", tuple(self.limits))
        object.__setattr__(
            self,
            "initial_velocities",
            tuple(vector(v) for v in self.initial_velocities),
        )
        if self.schema_version not in (1, 2):
            raise ValueError("Unsupported instance schema")
        if self.budget_unit not in ("seconds", "distance"):
            raise ValueError("Budget unit must be 'seconds' or 'distance'")
        if not self.time_budgets or any(
            not isfinite(b) or b <= 0 for b in self.time_budgets
        ):
            raise ValueError("Explicit resource budgets must be finite and positive")
        if (
            len(self.limits) != self.num_agents
            or len(self.initial_velocities) != self.num_agents
        ):
            raise ValueError("Per-agent array counts must match")
        if len({t.id for t in self.tasks}) != len(self.tasks):
            raise ValueError("Duplicate task IDs")
        object.__setattr__(
            self,
            "initial_velocities",
            tuple(
                vel if vel != (0.0, 0.0) else moving_velocity(lim, self.start, self.end)
                for vel, lim in zip(self.initial_velocities, self.limits)
            ),
        )
        for vel, lim in zip(self.initial_velocities, self.limits):
            if any(abs(v) > bound for v, bound in zip(vel, lim.velocity)):
                raise ValueError("Initial velocity exceeds axis limit")

    @property
    def num_agents(self):
        return len(self.time_budgets)

    @property
    def task_map(self):
        return {t.id: t for t in self.tasks}

    @property
    def budget_limits(self) -> tuple[float, ...]:
        return self.time_budgets

    def route_lengths(self, routes) -> tuple[float, ...]:
        from math import hypot

        return tuple(
            sum(
                hypot(end.position[0] - start.position[0], end.position[1] - start.position[1])
                for start, end in zip(route, route[1:])
            )
            for route in routes
        )

    def budget_usage(self, routes, completion_times) -> tuple[float, ...]:
        if self.budget_unit == "distance":
            return self.route_lengths(routes)
        return tuple(completion_times)

    def budgets_satisfied(self, routes, completion_times, tolerance=0.0) -> bool:
        return all(
            usage <= limit + tolerance
            for usage, limit in zip(self.budget_usage(routes, completion_times), self.budget_limits)
        )
