from dataclasses import dataclass


@dataclass(frozen=True)
class TimingImpact:
    agent: int
    first_changed_connector: int
    first_changed_time: float
    old_completion_time: float
    new_completion_time: float
    visit_deltas: tuple[float, ...]

    @property
    def completion_delta(self) -> float:
        return self.new_completion_time - self.old_completion_time
