from dataclasses import dataclass

from .ClockCheckpoint import ClockCheckpoint
from .ContactRecord import ContactRecord
from .PairContactIndex import PairContactIndex


@dataclass(frozen=True)
class CommunicationResult:
    peak_staleness: float
    contacts: tuple[ContactRecord, ...]
    history: tuple[tuple[float, float, float], ...]
    final_clock: tuple[tuple[float, ...], ...]
    bottleneck: tuple[int, int, float, str] | None
    numerical_status: str = "resolved"
    pair_peaks: tuple[tuple[float, ...], ...] = ()
    integrated_excess: float = 0.0
    index: PairContactIndex | None = None
    checkpoints: tuple[ClockCheckpoint, ...] = ()
    relay_policy: str = "full"
    indirect_clock_updates: tuple[tuple[float, str, str, int, int, int | None], ...] = ()
