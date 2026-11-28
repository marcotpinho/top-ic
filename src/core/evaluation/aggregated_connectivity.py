from math import isfinite


def _connected(num_agents: int, edges: set[tuple[int, int]]) -> bool:
    if num_agents <= 1:
        return True
    reached = {0}
    while True:
        added = {
            second for first, second in edges if first in reached
        } | {first for first, second in edges if second in reached}
        updated = reached | added
        if updated == reached:
            return len(reached) == num_agents
        reached = updated


def evaluate_time_aggregated_connectivity(
    num_agents: int,
    horizon: float,
    records,
    window_length: float,
) -> dict:
    if num_agents < 1 or horizon < 0 or not isfinite(window_length) or window_length <= 0:
        raise ValueError("Invalid time-aggregated connectivity dimensions")
    if window_length > horizon:
        return {
            "criterion": "liu_time_aggregated_connectivity",
            "window_boundary": "closed",
            "window_length": window_length,
            "horizon": horizon,
            "status": "no_full_windows",
            "connected_for_all_full_windows": None,
            "windows_checked": 0,
            "windows": [],
        }
    last_start = horizon - window_length
    events = {0.0, last_start}
    intervals = [
        (record.agents, start, end)
        for record in records
        for start, end in record.effective
    ]
    for _, start, end in intervals:
        for event in (start - window_length, end):
            if 0 <= event <= last_start:
                events.add(float(event))
    ordered = sorted(events)
    sample_starts = set(ordered)
    sample_starts.update(
        (left + right) / 2 for left, right in zip(ordered, ordered[1:])
    )
    windows = []
    for start_time in sorted(sample_starts):
        edges = {
            tuple(sorted(agents))
            for agents, contact_start, contact_end in intervals
            if contact_end >= start_time
            and contact_start <= start_time + window_length
        }
        windows.append(
            {
                "start": start_time,
                "end": start_time + window_length,
                "union_edges": [list(edge) for edge in sorted(edges)],
                "connected": _connected(num_agents, edges),
            }
        )
    return {
        "criterion": "liu_time_aggregated_connectivity",
        "window_boundary": "closed",
        "window_length": window_length,
        "horizon": horizon,
        "status": "checked",
        "connected_for_all_full_windows": all(row["connected"] for row in windows),
        "windows_checked": len(windows),
        "windows": windows,
    }
