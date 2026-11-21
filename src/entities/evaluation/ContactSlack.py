from dataclasses import dataclass


@dataclass(frozen=True)
class ContactSlack:
    contact_id: int
    allowed_early_shift: float
    allowed_late_shift: float
