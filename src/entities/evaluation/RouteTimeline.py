from dataclasses import dataclass


@dataclass(frozen=True)
class RouteTimeline:
    connector_durations: tuple[float, ...]
    connector_piece_ranges: tuple[tuple[int, int], ...]
    visit_times: tuple[tuple[float, float], ...]
    completion_time: float
