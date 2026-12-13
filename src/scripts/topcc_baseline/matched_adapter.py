"""Evaluate native TOP-CC route proposals with the TOP-ICC physical model."""

import importlib
import importlib.util
import sys

import numpy as np

from topcc.archive import Archive

FEASIBILITY_TOLERANCE = 1e-13


def normalized_violation(value):
    return 0.0 if value <= FEASIBILITY_TOLERANCE else value


def route_key(solution):
    return tuple(tuple(int(node) for node in path) for path in solution.get_solution_paths())


class MatchedArchive(Archive):
    """Preserve native archive policy over unique physical route proposals."""

    def __init__(self, config):
        super().__init__(config)
        self.duplicates_removed = 0
        self.reward_only = False

    def select_solution_to_optimize(self, iteration):
        if not self.reward_only:
            return super().select_solution_to_optimize(iteration)
        use_front = np.random.random() < self.front_selection_prob or not self.dominated
        candidates = self._get_available_candidates(self.front if use_front else self.dominated)
        solution = self._select_by_reward(candidates)
        solution.visited = True
        return solution

    def _fast_non_dominated_sort(self, solutions):
        unique = {}
        for solution in solutions:
            key = route_key(solution)
            if key in unique:
                self.duplicates_removed += 1
            else:
                unique[key] = solution
        return super()._fast_non_dominated_sort(list(unique.values()))


def load_common(root):
    name = "topicc_common"
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, root / "src/__init__.py", submodule_search_locations=[str(root / "src")])
        package = importlib.util.module_from_spec(spec)
        sys.modules[name] = package
        spec.loader.exec_module(package)
    return lambda module: importlib.import_module(name + "." + module)


class KinematicEvaluator:
    def __init__(self, root, instance, radius, reward_only=False):
        modules = load_common(root)
        self.problem = modules("core.problem.environment").problem_from_dict(instance)
        self.Visit = modules("entities.routing.Visit").Visit
        self.Solution = modules("entities.routing.Solution").Solution
        self.decode = modules("core.routing.benchmark").decode_structural
        config = modules("entities.problem.Config").Config(comm_range=radius, recurrence_bound=0, objective_mode="reward_length", structural_decoder=True)
        self.evaluator = modules("entities.evaluation.Evaluator").Evaluator(self.problem, config)
        self.reward_only = reward_only
        self.serialize = modules("core.application.solver").solution_to_dict
        self.evaluations = 0
        self.history = []
        self.saved = {}

    def evaluate(self, solutions):
        from time import perf_counter

        for source in solutions if isinstance(solutions, list) else [solutions]:
            self.evaluations += 1
            routes = []
            for agent, path in enumerate(source.get_solution_paths()):
                velocity = self.problem.initial_velocities[agent]
                route = [self.Visit(f"{agent}:start", "START", self.problem.start, velocity)]
                for index in path[1:-1]:
                    task = self.problem.tasks[int(index)]
                    route.append(self.Visit(f"{agent}:{task.id}", "TASK", task.position, velocity, task.id))
                route.append(self.Visit(f"{agent}:end", "END", self.problem.end, velocity))
                routes.append(tuple(route))
            decoded = self.decode(self.Solution(tuple(routes)), self.problem)
            scored = self.evaluator.evaluate(decoded)
            evaluation = scored.evaluation
            cv = normalized_violation(evaluation.comm_violation) if evaluation.valid else float("inf")
            source.constraint_violation = cv
            source.score = (evaluation.reward if evaluation.valid else 0.0, 0.0 if self.reward_only else -max(self.problem.route_lengths(decoded.routes)))
            if evaluation.valid:
                self.saved[repr(source.get_solution_paths())] = scored
                if len(self.saved) > 4096:
                    self.saved.pop(next(iter(self.saved)))
            self.history.append({"time": perf_counter(), "reward": evaluation.reward if evaluation.valid and cv <= 1e-13 else None, "cv": cv if cv != float("inf") else None})


def constraint_dominates(first, second):
    a = normalized_violation(getattr(first, "constraint_violation", float("inf")))
    b = normalized_violation(getattr(second, "constraint_violation", float("inf")))
    if a != b:
        return a < b
    return all(x >= y for x, y in zip(first.score, second.score)) and any(x > y for x, y in zip(first.score, second.score))
