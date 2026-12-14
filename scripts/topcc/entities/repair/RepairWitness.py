from dataclasses import dataclass


@dataclass(frozen=True)
class RepairWitness:
    contact_id: int
    agents: tuple[int, int]
    start: float
    end: float
