from dataclasses import dataclass


@dataclass(frozen=True)
class ContactWitness:
    contact_id: int
    time: float
    distance_margin: float
