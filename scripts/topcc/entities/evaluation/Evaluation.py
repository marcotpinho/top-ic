from dataclasses import dataclass

from ..motion.AgentTrajectory import AgentTrajectory
from ..repair.RepairContext import RepairContext
from .CommunicationResult import CommunicationResult
from .ContactSlack import ContactSlack
from .ContactWitness import ContactWitness
from .PairContactIndex import PairContactIndex
from .RouteTimeline import RouteTimeline
from .TimingImpact import TimingImpact
from .VisitSlack import VisitSlack


@dataclass(frozen=True)
class Evaluation:
    valid: bool
    objectives: tuple[float, ...]
    completion_times: tuple[float, ...]
    reached_tasks: tuple[frozenset[str], ...]
    trajectories: tuple[AgentTrajectory, ...]
    reason: str = ""
    peak_staleness: float | None = None
    first_visitors: tuple[tuple[str, int, float], ...] = ()
    motion_budget_valid: bool = False
    comm_violation: float = 0.0
    communication: CommunicationResult | None = None
    visit_times: tuple = ()
    validation_status: str = "valid"
    evaluation_context: tuple = ()
    timelines: tuple[RouteTimeline, ...] = ()
    timing_impacts: tuple[TimingImpact, ...] = ()
    visit_slacks: tuple[VisitSlack, ...] = ()
    contact_index: PairContactIndex | None = None
    contact_witnesses: tuple[ContactWitness, ...] = ()
    contact_slacks: tuple[ContactSlack, ...] = ()
    repair_context: RepairContext | None = None

    @property
    def reward(self) -> float:
        return -self.objectives[0]
