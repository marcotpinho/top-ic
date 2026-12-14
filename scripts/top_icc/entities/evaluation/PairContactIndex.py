from dataclasses import dataclass

from .ContactInterval import ContactInterval


@dataclass(frozen=True)
class PairContactIndex:
    intervals: tuple[ContactInterval, ...]
    by_pair: tuple[tuple[int, ...], ...]
    by_agent: tuple[tuple[int, ...], ...]
