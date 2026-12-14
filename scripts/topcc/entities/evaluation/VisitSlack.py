from dataclasses import dataclass


@dataclass(frozen=True)
class VisitSlack:
    agent: int
    budget_slack: float
    by_visit: tuple[float, ...]
