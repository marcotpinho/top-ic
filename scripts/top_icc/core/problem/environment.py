"""Versioned instances with explicit time or geometric distance budgets."""
import json
from dataclasses import asdict
from pathlib import Path
from ...entities.problem.MotionLimits import MotionLimits
from ...entities.problem.Problem import Problem
from ...entities.problem.Task import Task


def problem_from_dict(data):
    schema = data.get("schema_version")
    unit = data.get("budget_unit")
    if schema not in (1, 2) or unit not in ("seconds", "distance"):
        raise ValueError("Expected schema_version 1/2 and budget_unit='seconds' or 'distance'")
    if schema == 1 and unit != "seconds":
        raise ValueError("Schema 1 always means temporal budget; use schema 2 for distance")
    agents = data["agents"]
    field = "distance_budget" if unit == "distance" else "time_budget"
    if any(field not in agent for agent in agents):
        raise ValueError(f"Every agent must provide {field} for budget_unit={unit}")
    return Problem(tuple(Task(str(t["id"]), t["position"], float(t["reward"])) for t in data["tasks"]),
                   data["start"], data["end"], tuple(a[field] for a in agents),
                   tuple(MotionLimits(a.get("velocity_axis_limit", (3,3)), a.get("acceleration_axis_limit", (1.5,1.5))) for a in agents),
                   tuple(a.get("initial_velocity", (0,0)) for a in agents), data.get("name", "instance"),
                   schema, unit)


def problem_to_dict(problem):
    field = "distance_budget" if problem.budget_unit == "distance" else "time_budget"
    return {"schema_version": problem.schema_version, "budget_unit": problem.budget_unit, "name": problem.name,
            "start": problem.start, "end": problem.end, "tasks": [asdict(t) for t in problem.tasks],
            "agents": [{field: b, "velocity_axis_limit": l.velocity, "acceleration_axis_limit": l.acceleration,
                        "initial_velocity": v} for b,l,v in zip(problem.time_budgets,problem.limits,problem.initial_velocities)]}


def load_problem_instance(path):
    if Path(path).suffix != ".json":
        raise ValueError("Legacy text maps require explicit conversion to a seconds-budget JSON instance")
    return problem_from_dict(json.loads(Path(path).read_text()))


def save_problem_instance(problem, path):
    Path(path).write_text(json.dumps(problem_to_dict(problem), indent=2)+"\n")


def smoke_problem(agents=1):
    return Problem((Task("a", (2.,2.), 5.),Task("b", (4.,-1.), 8.),Task("c", (6.,2.), 3.)),
                   (0.,0.), (8.,0.), (14.,)*agents, (MotionLimits(),)*agents, ((0.,0.),)*agents, "smoke")
