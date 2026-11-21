from dataclasses import dataclass


@dataclass(frozen=True)
class ClockCheckpoint:
    time: float
    clock: tuple[tuple[float, ...], ...]
    active_edges: tuple[tuple[int, int], ...]
