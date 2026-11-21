from dataclasses import dataclass


@dataclass(frozen=True)
class ContactInterval:
    id: int
    agents: tuple[int, int]
    start: float
    end: float
