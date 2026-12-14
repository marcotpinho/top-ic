from dataclasses import dataclass

from ..search.CandidateImpact import CandidateImpact
from .RepairWitness import RepairWitness


@dataclass(frozen=True)
class RepairContext:
    impact: CandidateImpact | None
    first_affected_time: float | None
    at_risk_contact_ids: tuple[int, ...]
    witnesses: tuple[RepairWitness, ...]
    remaining_budget_slack: tuple[float, ...]
