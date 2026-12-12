"""Animate the saved route plot over mission time."""

from pathlib import Path

import numpy as np
from matplotlib import pyplot as plt
from matplotlib.animation import FFMpegWriter, FuncAnimation
import imageio_ffmpeg
from matplotlib.collections import LineCollection
from matplotlib.colors import Normalize
from matplotlib.quiver import Quiver

from .viz import _create_solution_paths_figure
from .viz_paths import ARTICLE_COLORS, positions_at_times


def save_path_animation(
    problem: dict,
    solution: dict,
    output_path: str | Path,
    fps: int = 15,
    playback_seconds: float = 12.0,
    communication_rssi_threshold: float | None = None,
) -> Path:
    if fps <= 0 or playback_seconds <= 0:
        raise ValueError("Animation fps and playback duration must be positive")

    figure, path_axis, _, sampled, _, contact_panel = _create_solution_paths_figure(
        problem, solution, "Maximum reward",
        communication_rssi_threshold=communication_rssi_threshold,
    )
    horizon = max(route["completion_time"] for route in solution["trajectories"])
    times = np.linspace(0.0, horizon, max(2, round(fps * playback_seconds) + 1))
    trajectories = [item for item in path_axis.collections if isinstance(item, LineCollection)]
    arrows = [item for item in path_axis.collections if isinstance(item, Quiver)]
    if len(trajectories) != sum(len(positions) > 1 for positions, _, _ in sampled):
        raise ValueError("Could not associate the route plot with the saved trajectories")

    route_segments = [line.get_segments() for line in trajectories]
    route_colors = [line.get_colors().copy() for line in trajectories]
    route_times = [sample_times for positions, _, sample_times in sampled if len(positions) > 1]
    agent_positions = [
        positions_at_times(trajectory, times) for trajectory in solution["trajectories"]
    ]
    markers = [
        path_axis.scatter([], [], color=ARTICLE_COLORS[index % len(ARTICLE_COLORS)],
                          edgecolor="white", linewidth=.8, s=60, zorder=8)
        for index in range(len(agent_positions))
    ]
    contact_links = {
        (first, second): path_axis.plot(
            [], [], color="#333333", linewidth=0.9, alpha=0.75, zorder=6
        )[0]
        for first in range(len(agent_positions))
        for second in range(first + 1, len(agent_positions))
    }
    original_title = path_axis.get_title()
    final_time_label = f"T: {solution['objectives'][1]:.2f} s"
    tasks = problem["tasks"]
    arrivals = {
        task_id: float(time)
        for task_id, _, time in solution.get("first_visitors", [])
    }
    if not arrivals:
        for route, visit_times in zip(solution.get("routes", []), solution.get("visit_times", [])):
            for visit, visit_time in zip(route, visit_times):
                if visit.get("kind") == "TASK":
                    task_id = visit["task_id"]
                    arrivals[task_id] = min(arrivals.get(task_id, float("inf")), float(visit_time[0]))
    for collection in path_axis.collections:
        if collection.get_label() in ("PoI", "Visited PoI"):
            collection.set_visible(False)
    task_markers = []
    if tasks:
        rewards = [task["reward"] for task in tasks]
        norm = Normalize(vmin=min(1.0, min(rewards)), vmax=max(10.0, max(rewards)))
        for marker, zorder in (("D", 2), ("o", 4)):
            task_markers.append(path_axis.scatter(
                [], [], c=[], cmap="viridis", norm=norm, marker=marker,
                s=110, edgecolors="black", linewidths=.7, zorder=zorder,
            ))
    for arrow in arrows:
        arrow.set_visible(False)

    def update(frame):
        time = times[frame]
        for visited, artist in enumerate(task_markers):
            selected = [task for task in tasks if (arrivals.get(task["id"], float("inf")) <= time) == bool(visited)]
            artist.set_offsets(np.asarray([task["position"] for task in selected]).reshape(-1, 2))
            artist.set_array(np.asarray([task["reward"] for task in selected]))
        for line, segments, colors, segment_times in zip(
            trajectories, route_segments, route_colors, route_times
        ):
            count = int(np.searchsorted(segment_times[1:], time, side="right"))
            line.set_segments(segments[:count])
            line.set_colors(colors[:count])
        for marker, positions in zip(markers, agent_positions):
            marker.set_offsets(positions[frame].reshape(1, 2))
        active_pairs = contact_panel.update(time)
        active_pairs = {tuple(sorted(pair)) for pair in active_pairs}
        current_positions = np.asarray([positions[frame] for positions in agent_positions])
        for pair, line in contact_links.items():
            if pair in active_pairs:
                first, second = pair
                line.set_data(
                    current_positions[[first, second], 0],
                    current_positions[[first, second], 1],
                )
                line.set_visible(True)
            else:
                line.set_visible(False)
        for arrow in arrows:
            arrow.set_visible(frame == len(times) - 1)
        path_axis.set_title(original_title.replace(final_time_label, f"T: {time:.2f} s"))

    destination = Path(output_path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    plt.rcParams["animation.ffmpeg_path"] = imageio_ffmpeg.get_ffmpeg_exe()
    try:
        animation = FuncAnimation(figure, update, frames=len(times), interval=1000 / fps)
        animation.save(destination, writer=FFMpegWriter(fps=fps, codec="libx264", extra_args=["-pix_fmt", "yuv420p"]), dpi=100)
    finally:
        plt.close(figure)
    return destination
