"""Validate a solution and assemble the TOP-ICC objectives in ordered stages."""

from collections import Counter
from dataclasses import fields, replace
from itertools import pairwise
from math import inf

from ..problem.Config import Config
from ..problem.Problem import Problem
from ...core.evaluation.contacts import set_contact_kernel
from ...core.evaluation.communication import evaluate_communication
from ...core.evaluation.contact_index import (
    build_contact_certificates,
    contacts_at_risk,
)
from ...core.evaluation.rssi import distance_at_rssi
from ...core.evaluation.scheduling import schedule
from ...core.motion.trajectory import AgentTrajectory, MotionError, State, connect
from ...core.motion.connector_reconstruction import reconstruct_connection_suffix
from ..repair.RepairContext import RepairContext
from ..repair.RepairWitness import RepairWitness
from ..routing.Solution import Solution
from ..routing.Visit import Visit
from .Evaluation import Evaluation
from .RouteTimeline import RouteTimeline
from .TimingImpact import TimingImpact
from .VisitSlack import VisitSlack


class Evaluator:
    """Cache complete evaluations by physical solution identity."""

    def __init__(self, problem: Problem, config: Config) -> None:
        set_contact_kernel(config.contact_kernel)
        self.problem = problem
        self.config = config
        self.cache: dict[object, Evaluation] = {}
        self.cache_capacity = config.evaluation_cache_size
        self.route_cache: dict[object, tuple[AgentTrajectory, tuple, RouteTimeline]] = {}
        self.cache_hits = 0
        self.cache_misses = 0
        self.incremental_metrics = Counter()
        self.incremental_divergences = []
        self.incremental_metrics["connector_reconstruction_seconds"] = 0.0
        self.context = (
            repr(problem),
            config.communication_rssi_threshold,
            config.recurrence_bound,
            config.relay_policy,
            config.objective_mode,
            config.budget_tolerance,
        )

    def evaluate(self, solution: Solution, parent: Solution | None = None) -> Solution:
        """Return a scored immutable solution; invalid input has infinite objectives."""
        key = solution.key
        if key in self.cache:
            self.cache_hits += 1
            return replace(solution, evaluation=self.cache[key])
        self.cache_misses += 1
        reusable = (
            self.config.incremental_evaluation
            and parent is not None
            and isinstance(parent.evaluation, Evaluation)
            and parent.evaluation.valid
            and parent.evaluation.evaluation_context == self.context
            and len(parent.routes) == len(solution.routes)
        )
        if reusable:
            from ...core.search.profiling import profiling

            self.incremental_metrics["incremental_evaluations"] += 1
            with profiling(self.incremental_metrics, "incremental_seconds"):
                result = self._safe_evaluate(solution, parent)
            if self.config.verify_incremental:
                with profiling(self.incremental_metrics, "oracle_seconds"):
                    oracle = self._safe_evaluate(solution)
                self.incremental_metrics["oracle_evaluations"] += 1
                differences = [
                    item.name
                    for item in fields(Evaluation)
                    if item.name not in {"timing_impacts", "repair_context"}
                    if getattr(result, item.name) != getattr(oracle, item.name)
                ]
                if differences:
                    self.incremental_metrics["oracle_divergences"] += 1
                    self.incremental_metrics["fallbacks"] += 1
                    if len(self.incremental_divergences) < 20:
                        self.incremental_divergences.append(
                            {"key": repr(key), "fields": differences}
                        )
                    result = oracle
        else:
            if self.config.incremental_evaluation:
                self.incremental_metrics["fallbacks"] += 1
            result = self._safe_evaluate(solution)
        if len(self.cache) >= self.cache_capacity:
            self.cache.pop(next(iter(self.cache)))
            self.incremental_metrics["evaluation_cache_evictions"] += 1
        self.cache[key] = result
        return replace(solution, evaluation=result)

    def _safe_evaluate(
        self, solution: Solution, parent: Solution | None = None
    ) -> Evaluation:
        try:
            result = self._evaluate(solution, parent)
        except (MotionError, ValueError) as exc:
            status = (
                "unresolved" if type(exc).__name__ == "ContactUncertain" else "invalid"
            )
            result = Evaluation(
                False, (inf, inf), (), (), (), str(exc), validation_status=status
            )
        return result

    def _evaluate(
        self, solution: Solution, parent: Solution | None = None
    ) -> Evaluation:
        """Build trajectories and assemble objectives; implements eqs. (1)–(15)."""
        reusable_agents = set()
        timing_impacts = []
        if parent is None:
            timing = self.schedule_solution(solution)
            trajectories, visit_times, timelines = self._build_trajectories(
                solution, timing
            )
        else:
            trajectories, visit_times, timelines = [], [], []
            for agent, route in enumerate(solution.routes):
                if solution.key[agent] == parent.key[agent]:
                    trajectories.append(parent.evaluation.trajectories[agent])
                    visit_times.append(parent.evaluation.visit_times[agent])
                    if parent.evaluation.timelines:
                        timelines.append(parent.evaluation.timelines[agent])
                    else:
                        _, _, timeline = self._build_route_trajectory(agent, route, None)
                        timelines.append(timeline)
                    reusable_agents.add(agent)
                    self.incremental_metrics["routes_reused"] += 1
                else:
                    edit = solution.impact.for_agent(agent) if solution.impact else None
                    if edit is not None and parent.evaluation.timelines:
                        (
                            trajectory,
                            times,
                            timeline,
                            impact,
                            reused,
                            rebuilt,
                        ) = reconstruct_connection_suffix(
                            agent, route, parent, edit, self.problem
                        )
                        self.incremental_metrics["connectors_reused"] += reused
                        self.incremental_metrics["connectors_rebuilt"] += rebuilt
                        timing_impacts.append(impact)
                        self.incremental_metrics["routes_partially_rebuilt"] += 1
                    else:
                        trajectory, times, timeline = self._build_route_trajectory(
                            agent, route, None
                        )
                        self.incremental_metrics["routes_rebuilt"] += 1
                    trajectories.append(trajectory)
                    visit_times.append(times)
                    timelines.append(timeline)
            trajectories = tuple(trajectories)
            visit_times = tuple(visit_times)
            timelines = tuple(timelines)
        reached, owners, reward = self.credit_rewards(solution, visit_times)
        completions = tuple(trajectory.completion_time for trajectory in trajectories)
        feasible = self.check_budgets(completions, solution)
        communication, violation = self.evaluate_links(
            trajectories,
            feasible,
            parent,
            reusable_agents,
            tuple(timing_impacts),
        )
        visit_slacks = tuple(
            VisitSlack(
                agent,
                self.problem.budget_limits[agent] - self.problem.budget_usage(solution.routes, completions)[agent],
                tuple(
                    self.problem.budget_limits[agent] - self.problem.budget_usage(solution.routes, completions)[agent]
                    for _ in solution.routes[agent]
                ),
            )
            for agent, completion in enumerate(completions)
        )
        contact_index = communication.index if communication else None
        contact_witnesses = ()
        contact_slacks = ()
        repair_context = None
        if contact_index is not None:
            radius = self.config.comm_range
            contact_witnesses, contact_slacks = build_contact_certificates(
                contact_index, trajectories, self.problem.limits, radius
            )
            cutoff = (
                min(item.first_changed_time for item in timing_impacts)
                if timing_impacts
                else None
            )
            affected = solution.impact.agents if solution.impact else ()
            at_risk = (
                contacts_at_risk(contact_index, affected, cutoff)
                if affected and cutoff is not None
                else ()
            )
            repair_context = RepairContext(
                solution.impact,
                cutoff,
                at_risk,
                tuple(
                    RepairWitness(
                        identifier,
                        contact_index.intervals[identifier].agents,
                        contact_index.intervals[identifier].start,
                        contact_index.intervals[identifier].end,
                    )
                    for identifier in at_risk
                ),
                tuple(item.budget_slack for item in visit_slacks),
            )
        evaluation = self.assemble_objectives(
            feasible,
            completions,
            reached,
            trajectories,
            visit_times,
            owners,
            reward,
            communication,
            violation,
            timelines=timelines,
            timing_impacts=tuple(timing_impacts),
            visit_slacks=visit_slacks,
            contact_index=contact_index,
            contact_witnesses=contact_witnesses,
            contact_slacks=contact_slacks,
            repair_context=repair_context,
        )
        if self.config.objective_mode == "reward_length":
            evaluation = replace(
                evaluation,
                objectives=(-reward, max(self.problem.route_lengths(solution.routes))),
            )
        elif self.config.objective_mode == "reward_only":
            evaluation = replace(evaluation, objectives=(-reward, 0.0))
        return evaluation

    def schedule_solution(self, solution: Solution) -> tuple:
        """Schedule fixed route connection durations; implements eq. (2)."""
        timing, _ = schedule(
            solution.routes,
            self.problem,
        )
        return timing

    def build_trajectories(
        self, solution: Solution, timing: tuple
    ) -> tuple[tuple, tuple]:
        """Construct piecewise motion and visit times; implements eqs. (2)–(6)."""
        trajectories, visit_times, _ = self._build_trajectories(solution, timing)
        return trajectories, visit_times

    def _build_trajectories(self, solution: Solution, timing: tuple) -> tuple:
        trajectories = []
        visit_times = []
        timelines = []
        for agent, route in enumerate(solution.routes):
            trajectory, times, timeline = self._build_route_trajectory(
                agent, route, timing
            )
            trajectories.append(trajectory)
            visit_times.append(times)
            timelines.append(timeline)
        return tuple(trajectories), tuple(visit_times), tuple(timelines)

    def _build_route_trajectory(
        self, agent: int, route: tuple[Visit, ...], timing: tuple | None
    ) -> tuple:
        """Connect consecutive visits without pauses, eqs. (1)–(4)."""
        key = (
            agent,
            tuple(
                (visit.kind, visit.position, visit.velocity, visit.task_id)
                for visit in route
            ),
        )
        cached = self.route_cache.get(key)
        if cached is not None:
            self.incremental_metrics["route_cache_hits"] += 1
            return cached
        self.incremental_metrics["route_cache_misses"] += 1
        pieces = []
        durations = []
        ranges = []
        elapsed = 0.0
        times = []
        for visit_index, (start, end) in enumerate(pairwise(route)):
            times.append(
                timing[agent][visit_index] if timing is not None else (elapsed, elapsed)
            )
            connection = connect(
                State(start.position, start.velocity),
                State(end.position, end.velocity),
                self.problem.limits[agent],
            )
            first_piece = len(pieces)
            pieces.extend(
                replace(piece, start_time=piece.start_time + elapsed)
                for piece in connection.pieces
            )
            ranges.append((first_piece, len(pieces)))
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
        timeline = RouteTimeline(
            tuple(durations), tuple(ranges), frozen_times, elapsed
        )
        result = trajectory, frozen_times, timeline
        if len(self.route_cache) >= self.config.route_cache_size:
            self.route_cache.pop(next(iter(self.route_cache)))
            self.incremental_metrics["route_cache_evictions"] += 1
        self.route_cache[key] = result
        return result

    def credit_rewards(self, solution: Solution, visit_times: tuple) -> tuple:
        """Credit unique task IDs and first arrivals; implements eq. (7)."""
        reached = []
        owners = {}
        for agent, route in enumerate(solution.routes):
            tasks = set()
            for visit_index, visit in enumerate(route):
                if visit.kind != "TASK":
                    continue
                tasks.add(visit.task_id)
                record = (visit_times[agent][visit_index][0], agent)
                if visit.task_id not in owners or record < owners[visit.task_id]:
                    owners[visit.task_id] = record
            reached.append(frozenset(tasks))
        unique_tasks = set().union(*reached)
        reward = sum(
            task.reward for task in self.problem.tasks if task.id in unique_tasks
        )
        return tuple(reached), owners, reward

    def check_budgets(self, completions: tuple[float, ...], solution: Solution | None = None) -> bool:
        """Check individual completion against B_m; implements eq. (5)."""
        tolerance = self.config.budget_tolerance
        routes = solution.routes if solution is not None else None
        if routes is None:
            return all(completion <= budget + tolerance for completion, budget in zip(completions, self.problem.budget_limits))
        return self.problem.budgets_satisfied(routes, completions, tolerance)

    def evaluate_links(
        self,
        trajectories: tuple,
        feasible: bool,
        parent: Solution | None = None,
        reusable_agents: set[int] | None = None,
        timing_impacts: tuple[TimingImpact, ...] = (),
    ) -> tuple[object | None, float]:
        """Evaluate contacts and ordered-pair constraint violation; eqs. (9)–(15)."""
        if not feasible:
            return None, 0.0
        communication = evaluate_communication(
            trajectories,
            self.config.contact_rssi_threshold,
            self.config.recurrence_bound,
            relay_policy=self.config.relay_policy,
            parent_communication=parent.evaluation.communication if parent else None,
            reusable_agents=reusable_agents,
            parent_horizon=max(parent.evaluation.completion_times) if parent else None,
            metrics=self.incremental_metrics if parent else None,
            timing_impacts=timing_impacts,
        )
        violation = sum(
            max(0.0, peak - self.config.recurrence_bound)
            for receiver, row in enumerate(communication.pair_peaks)
            for source, peak in enumerate(row)
            if receiver != source
        )
        return communication, violation

    def assemble_objectives(
        self,
        feasible: bool,
        completions: tuple,
        reached: tuple,
        trajectories: tuple,
        visit_times: tuple,
        owners: dict,
        reward: float,
        communication: object | None,
        violation: float,
        *,
        timelines: tuple[RouteTimeline, ...] = (),
        timing_impacts: tuple[TimingImpact, ...] = (),
        visit_slacks: tuple[VisitSlack, ...] = (),
        contact_index=None,
        contact_witnesses=(),
        contact_slacks=(),
        repair_context=None,
    ) -> Evaluation:
        """Assemble the two reported minimization objectives and separate CV."""
        objectives = (
            -reward,
            sum(completions) / len(completions),
        )
        first_visitors = tuple(
            (task, agent, time) for task, (time, agent) in sorted(owners.items())
        )
        peak = communication.peak_staleness if communication else None
        reason = "" if feasible else f"Individual {self.problem.budget_unit} budget exceeded"
        return Evaluation(
            feasible,
            objectives,
            completions,
            reached,
            trajectories,
            reason,
            peak,
            first_visitors,
            feasible,
            violation,
            communication,
            visit_times,
            evaluation_context=self.context,
            timelines=timelines,
            timing_impacts=timing_impacts,
            visit_slacks=visit_slacks,
            contact_index=contact_index,
            contact_witnesses=contact_witnesses,
            contact_slacks=contact_slacks,
            repair_context=repair_context,
        )
