"""Render saved TOP-ICC results: route figures, run plots, animations and manuscript figures.

The renderers consume saved results and analysis tables from the frozen paper
snapshot. Running this module writes to a separate output directory.
"""

from __future__ import annotations

import argparse
import csv
from itertools import combinations
import json
import math
from pathlib import Path
from statistics import mean

import numpy as np
from matplotlib import colormaps, gridspec
from matplotlib import pyplot as plt
from matplotlib.cm import ScalarMappable
from matplotlib.collections import LineCollection
from matplotlib.colors import Normalize, to_rgb
from matplotlib.lines import Line2D
from matplotlib.patches import Patch, Rectangle
from matplotlib.ticker import MultipleLocator, PercentFormatter

from ..application.result_io import read_result
from ..evaluation.communication import components, update_information
from ..evaluation.relay_replay import replay_policies
from ..evaluation.rssi import rssi


ARTICLE_COLORS = (
    "#d62728",
    "#1f77b4",
    "#2ca02c",
    "#9467bd",
    "#8c564b",
    "#17becf",
    "#7f7f7f",
)
COMMUNICATION_COLORS = (
    "#e67e22",
    "#f1c40f",
    "#ff9f43",
    "#d9a400",
    "#f5b041",
    "#f4d03f",
)

def sample_trajectory(trajectory, samples_per_second=20):
    """Sample quadratic position and linear velocity at the same timestamps."""
    positions = []
    velocities = []
    times = []
    for index, piece in enumerate(trajectory["pieces"]):
        duration = piece["duration"]
        local = np.linspace(0, duration, max(3, int(np.ceil(duration * samples_per_second)) + 1))
        if index:
            local = local[1:]  # the preceding piece already supplied this endpoint
        position = np.asarray(piece["position"], dtype=float)
        velocity = np.asarray(piece["velocity"], dtype=float)
        acceleration = np.asarray(piece["acceleration"], dtype=float)
        positions.extend(position + local[:, None] * velocity + .5 * local[:, None] ** 2 * acceleration)
        velocities.extend(velocity + local[:, None] * acceleration)
        times.extend(piece["start_time"] + local)
    if not positions:
        positions = [trajectory["start"]["position"]]
        velocities = [trajectory["start"]["velocity"]]
        times = [0.]
    return np.asarray(positions), np.asarray(velocities), np.asarray(times)


def positions_at_times(trajectory, times):
    positions = np.tile(trajectory["end"]["position"], (len(times), 1)).astype(float)
    positions[times <= 0] = trajectory["start"]["position"]
    for piece in trajectory["pieces"]:
        local = times - piece["start_time"]
        active = (local >= 0) & (local <= piece["duration"])
        elapsed = local[active, None]
        positions[active] = (
            np.asarray(piece["position"])
            + elapsed * np.asarray(piece["velocity"])
            + 0.5 * elapsed**2 * np.asarray(piece["acceleration"])
        )
    return positions


def velocities_at_times(trajectory, times):
    velocities = np.zeros((len(times), 2), dtype=float)
    for piece in trajectory["pieces"]:
        local = times - piece["start_time"]
        active = (local >= 0) & (local <= piece["duration"])
        elapsed = local[active, None]
        velocities[active] = (
            np.asarray(piece["velocity"])
            + elapsed * np.asarray(piece["acceleration"])
        )
    return velocities


def _speed_color(color, velocity, maximum_speed):
    ratio = min(1.0, float(np.linalg.norm(velocity)) / maximum_speed)
    white_fraction = 0.58 * (1.0 - ratio)
    rgb = np.asarray(to_rgb(color))
    return tuple(rgb * (1.0 - white_fraction) + white_fraction)


def agent_color_at_time(
    agent, time, communication, agent_count, velocity, maximum_speed
):
    return _speed_color(ARTICLE_COLORS[agent % len(ARTICLE_COLORS)], velocity, maximum_speed)


def maximum_trajectory_speed(trajectories):
    maximum = max(
        (
            float(np.linalg.norm(velocity))
            for trajectory in trajectories
            for piece in trajectory["pieces"]
            for velocity in (
                np.asarray(piece["velocity"]),
                np.asarray(piece["velocity"])
                + piece["duration"] * np.asarray(piece["acceleration"]),
            )
        ),
        default=0.0,
    )
    return max(maximum, np.finfo(float).eps)


def agent_colors_at_times(
    agent, times, trajectory, communication, agent_count, maximum_speed
):
    velocities = velocities_at_times(trajectory, np.asarray(times))
    return [
        agent_color_at_time(
            agent,
            float(time),
            communication,
            agent_count,
            velocity,
            maximum_speed,
        )
        for time, velocity in zip(times, velocities)
    ]


def draw_task_markers(ax, tasks, reached_tasks, color_by_reward=False, marker_size_scale=1.0):
    """Draw rewards with the marker and color scheme used by TOP-CC."""
    reached = set(reached_tasks)
    collected = [task for task in tasks if task["id"] in reached]
    uncollected = [task for task in tasks if task["id"] not in reached]
    if tasks:
        rewards = [task["reward"] for task in tasks]
        norm = Normalize(
            vmin=min(1.0, min(rewards)), vmax=max(10.0, max(rewards))
        )
        if uncollected:
            ax.scatter(
                [task["position"][0] for task in uncollected],
                [task["position"][1] for task in uncollected],
                c=[task["reward"] for task in uncollected],
                cmap="viridis",
                norm=norm,
                marker="D",
                s=110 * marker_size_scale,
                edgecolors="black",
                linewidths=.7 * np.sqrt(marker_size_scale),
                zorder=2,
                label="PoI",
            )
        if collected:
            ax.scatter(
                [task["position"][0] for task in collected],
                [task["position"][1] for task in collected],
                c=[task["reward"] for task in collected],
                cmap="viridis",
                norm=norm,
                marker="o",
                s=110 * marker_size_scale,
                edgecolors="black",
                linewidths=.7 * np.sqrt(marker_size_scale),
                zorder=4,
                label="Visited PoI",
            )
        return ScalarMappable(norm=norm, cmap=colormaps["viridis"])
    return None


def draw_speed_paths(ax, trajectories, samples_per_second=20, linewidth=3,
                     agent_offset=0, speed_max=None, communication=None,
                     agent_count=None):
    """Draw continuous trajectories with the path style used by TOP-CC."""
    sampled = [sample_trajectory(tr, samples_per_second) for tr in trajectories]
    total_agents = agent_count or len(trajectories)
    maximum_speed = speed_max or maximum_trajectory_speed(trajectories)
    for local_agent, (positions, _, times) in enumerate(sampled):
        agent = agent_offset + local_agent
        color = ARTICLE_COLORS[agent % len(ARTICLE_COLORS)]
        if len(positions) > 1:
            midpoints = (times[:-1] + times[1:]) / 2
            segment_colors = agent_colors_at_times(
                agent,
                midpoints,
                trajectories[local_agent],
                communication,
                total_agents,
                maximum_speed,
            )
            segments = np.stack([positions[:-1], positions[1:]], axis=1)
            ax.add_collection(LineCollection(
                segments,
                colors=segment_colors,
                linewidths=max(5, linewidth),
                zorder=3,
            ))
            ax.plot([], [], color=color, linewidth=max(5, linewidth),
                    label=f"Agent {agent + 1}")
            deltas = np.diff(positions, axis=0)
            lengths = np.linalg.norm(deltas, axis=1)
            moving = np.flatnonzero(lengths > 1e-12)
            if len(moving):
                picks = moving[
                    np.unique(np.linspace(0, len(moving) - 1, min(8, len(moving))).astype(int))
                ]
                directions = deltas[picks] / lengths[picks, None]
                ax.quiver(
                    positions[picks, 0],
                    positions[picks, 1],
                    0.5 * directions[:, 0],
                    0.5 * directions[:, 1],
                    angles="xy",
                    scale_units="xy",
                    scale=1,
                    color=[segment_colors[pick] for pick in picks],
                    width=0.007,
                    headlength=8,
                    headwidth=7,
                    headaxislength=7,
                    zorder=4,
                )
        else:
            ax.scatter(*positions[0], color=color, s=20, zorder=3)
    ax.autoscale_view()
    return sampled, []


def _position_at(trajectory, time):
    """Evaluate one saved quadratic trajectory at a contact timestamp."""
    for piece in trajectory["pieces"]:
        start = piece["start_time"]
        local_time = time - start
        if -1e-9 <= local_time <= piece["duration"] + 1e-9:
            local_time = min(max(local_time, 0.0), piece["duration"])
            return [
                piece["position"][axis]
                + local_time * piece["velocity"][axis]
                + 0.5 * local_time**2 * piece["acceleration"][axis]
                for axis in range(2)
            ]
    return trajectory["end"]["position"]


def _draw_communication_links(ax, solution):
    """Overlay effective contact intervals as links between agent paths."""
    communication = solution.get("communication") or {}
    trajectories = solution.get("trajectories", [])
    labelled = False
    for contact in communication.get("contacts", []):
        first_agent, second_agent = contact["agents"]
        for start, end in contact.get("effective", []):
            midpoint = (start + end) / 2
            first_position = _position_at(trajectories[first_agent], midpoint)
            second_position = _position_at(trajectories[second_agent], midpoint)
            ax.plot(
                [first_position[0], second_position[0]],
                [first_position[1], second_position[1]],
                color="black",
                linestyle=":",
                linewidth=2.2,
                alpha=0.9,
                zorder=6,
                label="Effective communication" if not labelled else None,
            )
            ax.scatter(
                [first_position[0], second_position[0]],
                [first_position[1], second_position[1]],
                color="black",
                marker="x",
                s=35,
                zorder=7,
            )
            labelled = True


def draw_path_map(ax, problem, solution, show_communication=False, task_marker_scale=1.0):
    tasks = problem["tasks"]
    reached = set().union(*(set(ids) for ids in solution.get("reached_tasks", [])))
    task_colors = draw_task_markers(
        ax, tasks, reached, color_by_reward=True, marker_size_scale=task_marker_scale
    )
    ax.scatter(
        *problem["start"], marker="s", color="#ff6361", edgecolors="black",
        s=130, label="Start", zorder=5,
    )
    ax.scatter(
        *problem["end"], marker="X", color="#58508d", edgecolors="black",
        s=130, label="Goal", zorder=5,
    )
    sampled, _ = draw_speed_paths(
        ax,
        solution["trajectories"],
        communication=solution.get("communication"),
    )
    if show_communication:
        _draw_communication_links(ax, solution)
    free_label = True
    for m, route in enumerate(solution["routes"]):
        for visit in route:
            if visit["kind"] != "FREE":
                continue
            ax.scatter(
                *visit["position"],
                marker="D",
                s=100,
                facecolors="none",
                edgecolors="tab:red",
                linewidths=1.5,
                zorder=5,
                label="Free waypoint" if free_label else None,
            )
            ax.annotate(
                f"F{m + 1}",
                visit["position"],
                xytext=(5, 5),
                textcoords="offset points",
                fontsize=8,
            )
            free_label = False
    return sampled, reached, task_colors


class EffectiveContactPanel:
    """Draw saved effective contacts and reveal their history up to a time."""

    def __init__(self, axis, solution, agent_count, horizon):
        self.axis = axis
        self.horizon = float(horizon)
        self.pairs = [
            (first, second)
            for first in range(agent_count)
            for second in range(first + 1, agent_count)
        ]
        self.bars = []
        self.points = []
        self.disconnected = []
        self.active_intervals = {}

        communication = solution.get("communication")
        records = communication.get("contacts") if isinstance(communication, dict) else None
        records = records or []
        has_effective = bool(records) and all("effective" in contact for contact in records)
        records_by_pair = {
            tuple(sorted(map(int, contact["agents"]))): contact
            for contact in records
            if "agents" in contact
        }
        self.available = agent_count == 1 or (
            has_effective
            and all(pair in records_by_pair for pair in self.pairs)
        )

        if self.available:
            self.active_intervals = {
                pair: [tuple(map(float, interval)) for interval in records_by_pair[pair]["effective"]]
                for pair in self.pairs
            }
            self._draw_contacts()
            self._draw_disconnected_periods(agent_count)
        else:
            axis.text(
                0.5, 0.5, "Contact data unavailable", ha="center", va="center",
                transform=axis.transAxes,
            )

        network_row = len(self.pairs)
        axis.set_yticks([*range(len(self.pairs)), network_row])
        axis.set_yticklabels(
            [f"{first + 1}–{second + 1}" for first, second in self.pairs]
            + ["Disconnected"]
        )
        axis.set(
            xlim=(0, max(self.horizon, 1e-9)),
            ylim=(network_row + 0.55, -0.55),
            xlabel="Mission time (s)",
            ylabel="Agent pair",
        )
        axis.set_title("Effective contacts", fontsize=11)
        axis.grid(True, axis="x", alpha=0.2)
        axis.axhline(network_row - 0.5, color="0.7", linewidth=0.8)
        if not self.pairs:
            axis.text(
                0.5, 0.5, "Single agent", ha="center", va="center",
                transform=axis.transAxes,
            )

    def _draw_contacts(self):
        for pair, intervals in self.active_intervals.items():
            row = self.pairs.index(pair)
            for start, end in intervals:
                if end == start:
                    point, = self.axis.plot(
                        [start], [row], marker="|", markersize=12,
                        color="tab:blue", linestyle="None", zorder=4,
                    )
                    self.points.append((pair, start, point))
                else:
                    bar = self.axis.barh(
                        row, end - start, left=start, height=0.58,
                        color="tab:blue", alpha=0.85, zorder=3,
                    )[0]
                    self.bars.append((pair, start, end, bar))

    def _draw_disconnected_periods(self, agent_count):
        if agent_count <= 1:
            return
        breakpoints = sorted({
            0.0,
            self.horizon,
            *(time for intervals in self.active_intervals.values()
              for interval in intervals for time in interval),
        })
        network_row = len(self.pairs)
        for start, end in zip(breakpoints, breakpoints[1:]):
            midpoint = (start + end) / 2
            active_edges = [
                pair for pair, intervals in self.active_intervals.items()
                if any(left <= midpoint <= right for left, right in intervals)
            ]
            if len(components(agent_count, active_edges)) > 1 and end > start:
                patch = self.axis.barh(
                    network_row, end - start, left=start, height=0.58,
                    color="tab:red", alpha=0.75, zorder=2,
                )[0]
                self.disconnected.append((start, end, patch))

    def update(self, time):
        time = min(max(float(time), 0.0), self.horizon)
        for _, start, end, bar in self.bars:
            visible_end = min(end, time)
            bar.set_width(max(0.0, visible_end - start))
            bar.set_visible(visible_end >= start)
        active = set()
        for pair, start, point in self.points:
            point.set_visible(start <= time)
            if np.isclose(time, start, rtol=0.0, atol=1e-9):
                active.add(pair)
        for pair, start, end, _ in self.bars:
            if start <= time <= end:
                active.add(pair)
        for start, end, patch in self.disconnected:
            visible_end = min(end, time)
            patch.set_width(max(0.0, visible_end - start))
            patch.set_visible(visible_end >= start)
        return active


def _create_solution_paths_figure(
    problem,
    solution,
    title,
    show_communication=False,
    communication_rssi_threshold=None,
):
    """Render the white paper layout used by the original TOP-CC visualizer."""
    fig = plt.figure(figsize=(12, 5), facecolor="white", layout="constrained")
    layout = gridspec.GridSpec(1, 2, figure=fig, width_ratios=(1.5, 1))
    side = layout[0, 1].subgridspec(2, 1, height_ratios=(1, 3))
    ax = fig.add_subplot(layout[0, 0])
    legend_axis = fig.add_subplot(side[0])
    communication_axis = fig.add_subplot(side[1])
    sampled, reached, task_colors = draw_path_map(ax, problem, solution, show_communication)
    if task_colors is not None:
        colorbar = fig.colorbar(task_colors, ax=ax, shrink=0.78)
        colorbar.set_label("Reward Value", fontsize=14)
        colorbar.ax.tick_params(labelsize=11)
    horizon = max(
        trajectory["completion_time"] for trajectory in solution["trajectories"]
    )
    min_rssi = solution.get("minimum_pair_rssi")
    if min_rssi is None:
        min_rssi = (solution.get("physical_metrics") or {}).get("minimum_pair_rssi")
    try:
        min_rssi = float(min_rssi)
    except (TypeError, ValueError):
        min_rssi = float("nan")
    title_metrics = f"R: {solution['reward']:g}"
    if np.isfinite(min_rssi):
        title_metrics += f" | MIN RSSI: {min_rssi:.2f}"
    title_metrics += f" | T: {solution['objectives'][1]:.2f} s"
    ax.set(
        title=f"{title_metrics}\n{title}",
        xlabel="x (m)", ylabel="y (m)",
    )
    ax.set_aspect("equal")
    ax.set_facecolor("white")
    ax.grid(True, alpha=0.35)
    legend_axis.axis("off")
    handles, labels = ax.get_legend_handles_labels()
    legend_axis.legend(handles, labels, loc="center", fontsize=9, ncol=2, frameon=False)
    agent_count = len(solution["trajectories"])
    contact_panel = EffectiveContactPanel(
        communication_axis, solution, agent_count, horizon
    )
    return fig, ax, communication_axis, sampled, reached, contact_panel


def draw_solution_paths(
    problem,
    solution,
    title,
    output_path,
    show_communication=False,
    communication_rssi_threshold=None,
):
    fig, _, _, sampled, reached, _ = _create_solution_paths_figure(
        problem, solution, title, show_communication, communication_rssi_threshold
    )
    fig.savefig(output_path, dpi=300, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return sampled, reached


def save_agent_path_panels(
    problem, trajectories, destination, reached_tasks=(), communication=None
):
    """Show coincident routes separately without changing their coordinates."""
    if not trajectories:
        return
    sampled = [sample_trajectory(trajectory) for trajectory in trajectories]
    maximum = max(float(np.linalg.norm(velocities, axis=1).max())
                  for _, velocities, _ in sampled)
    n = len(trajectories)
    fig, axes = plt.subplots(1, n, figsize=(max(6, 4*n), 5), squeeze=False,
                             sharex=True, sharey=True)
    tasks = problem["tasks"]
    for agent, (ax, trajectory) in enumerate(zip(axes[0], trajectories)):
        draw_task_markers(ax, tasks, reached_tasks, color_by_reward=True)
        draw_speed_paths(
            ax,
            [trajectory],
            agent_offset=agent,
            speed_max=maximum,
            communication=communication,
            agent_count=n,
        )
        ax.scatter(*problem["start"], marker="s", color="#ff6361", edgecolors="black", s=100, zorder=5)
        ax.scatter(*problem["end"], marker="X", color="#58508d", edgecolors="black", s=100, zorder=5)
        ax.set_facecolor("white")
        ax.set(title=f"Agent {agent + 1}", xlabel="x (m)", ylabel="y (m)")
        ax.set_aspect("equal", adjustable="box")
        ax.grid(alpha=.2)
        if agent == 0:
            ax.legend(fontsize=7)
    fig.patch.set_facecolor("white")
    fig.tight_layout()
    fig.savefig(Path(destination), dpi=150)
    plt.close(fig)


def plot_execution_time(data: dict, output_dir: Path, elapsed_seconds: float) -> None:
    """Draw disjoint timing regions with area and color proportional to seconds."""
    profile = data.get("statistics", {}).get("profiling", {})
    timings = [
        (name, float(row.get("total_seconds", 0)))
        for name, row in profile.get("neighborhoods", {}).items()
        if row.get("total_seconds", 0) > 0
    ]
    neighborhood_seconds = sum(seconds for _, seconds in timings)
    loop_seconds = max(
        float(profile.get("search_loop_seconds", 0)), neighborhood_seconds
    )
    timings.extend(
        [
            ("Other search work", max(0.0, loop_seconds - neighborhood_seconds)),
            (
                "Initialization / CLI / result serialization",
                max(0.0, elapsed_seconds - loop_seconds),
            ),
        ]
    )
    timings = sorted(
        [(name, seconds) for name, seconds in timings if seconds > 0],
        key=lambda row: row[1], reverse=True,
    )
    fig, (ax, legend) = plt.subplots(
        1, 2, figsize=(15, 8), gridspec_kw={"width_ratios": [1.5, 1]},
        layout="constrained",
    )
    ax.set(xlim=(0, 1), ylim=(0, 1), aspect="equal")
    ax.axis("off")
    legend.axis("off")
    fig.suptitle("Execution time — area and color proportional to duration")
    if not timings:
        ax.text(0.5, 0.5, "No execution timing available", ha="center", va="center")
    else:
        total_seconds = sum(seconds for _, seconds in timings)
        norm = Normalize(vmin=0, vmax=timings[0][1])
        cmap = plt.get_cmap("YlOrRd")

        def draw(rows, x, y, width, height):
            if len(rows) == 1:
                index, (_, seconds) = rows[0]
                color = cmap(norm(seconds))
                ax.add_patch(Rectangle(
                    (x, y), width, height, facecolor=color,
                    edgecolor="white", linewidth=1.5,
                ))
                if width > 0.055 and height > 0.055:
                    ax.text(
                        x + width / 2, y + height / 2, str(index),
                        ha="center", va="center", fontsize=11,
                        color="white" if norm(seconds) > 0.55 else "black",
                    )
                return
            subtotal = sum(row[1][1] for row in rows)
            split = min(
                range(1, len(rows)),
                key=lambda i: abs(sum(row[1][1] for row in rows[:i]) - subtotal / 2),
            )
            fraction = sum(row[1][1] for row in rows[:split]) / subtotal
            if width >= height:
                draw(rows[:split], x, y, width * fraction, height)
                draw(rows[split:], x + width * fraction, y, width * (1 - fraction), height)
            else:
                draw(rows[:split], x, y, width, height * fraction)
                draw(rows[split:], x, y + height * fraction, width, height * (1 - fraction))

        draw(list(enumerate(timings, 1)), 0, 0, 1, 1)
        for index, (name, seconds) in enumerate(timings, 1):
            y = 1 - index / (len(timings) + 1)
            legend.add_patch(Rectangle(
                (0, y - 0.012), 0.035, 0.025,
                facecolor=cmap(norm(seconds)), transform=legend.transAxes,
            ))
            legend.text(
                0.05, y, f"{index}. {name}\n{seconds:.3f} s ({seconds / total_seconds:.1%})",
                va="center", transform=legend.transAxes, fontsize=9,
            )
        fig.colorbar(plt.cm.ScalarMappable(norm=norm, cmap=cmap), ax=ax,
                     shrink=0.7, label="Duration (s)")
        fig.supxlabel(
            f"CLI total: {elapsed_seconds:.3f} s. "
            "Neighborhood totals include generation and evaluation.\n"
            "Other search work includes repair and archive management; plot generation is excluded.",
            fontsize=9,
        )
    try:
        fig.savefig(output_dir / "execution-time-heatmap.png", dpi=180)
    finally:
        plt.close(fig)


def select_path_representatives(data):
    """Choose three reproducible views from the configured-Tc reward/time front."""
    front = data["front"]
    tc = data.get("config", {}).get("recurrence_bound")
    slice_row = next(
        (row for row in data.get("tc_slices", []) if row["tc"] == tc), None
    )
    if slice_row is not None:
        indices = list(slice_row["front_indices"])
    else:
        indices = list(range(len(front)))
    if not indices:
        return {}
    productive = [i for i in indices if front[i]["reward"] > 0]
    if productive:
        indices = productive
    highest = max(
        indices, key=lambda i: (front[i]["reward"], -front[i]["objectives"][1], -i)
    )
    conservative = min(
        indices, key=lambda i: (front[i]["objectives"][1], -front[i]["reward"], i)
    )
    rewards = [front[i]["reward"] for i in indices]
    times = [front[i]["objectives"][1] for i in indices]
    rmin, rmax = min(rewards), max(rewards)
    tmin, tmax = min(times), max(times)
    middle = [i for i in indices if i not in (highest, conservative)] or indices

    def tradeoff_score(i):
        reward_shortfall = (
            (rmax - front[i]["reward"]) / (rmax - rmin) if rmax > rmin else 0.0
        )
        time_excess = (
            (front[i]["objectives"][1] - tmin) / (tmax - tmin) if tmax > tmin else 0.0
        )
        return (
            reward_shortfall**2 + time_excess**2,
            -front[i]["reward"],
            front[i]["objectives"][1],
            i,
        )

    tradeoff = min(middle, key=tradeoff_score)
    return {"max-reward": highest, "tradeoff": tradeoff, "conservative": conservative}


def plot_result(data_orpath, output_dir):
    """Plot saved full trajectories; no straight-line route approximation."""
    data = (
        read_result(data_orpath)
        if isinstance(data_orpath, (str, Path))
        else data_orpath
    )
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    for obsolete_plot in (
        "paths-tradeoff.png",
        "paths-max-reward-budget-only.png",
        "paths-conservative.png",
        "paths-max-reward.png",
        "representative-paths.json",
    ):
        (out / obsolete_plot).unlink(missing_ok=True)
    front = data["front"]
    selected = select_path_representatives(data) if front else {}
    problem = data["problem"]
    if not selected:
        return
    chosen = front[selected["max-reward"]]
    communication_rssi_threshold = data.get("communication_rssi_threshold")
    if communication_rssi_threshold is None and data.get("config", {}).get("comm_range"):
        communication_rssi_threshold = rssi(data["config"]["comm_range"])
    save_path_animation(
        problem,
        chosen,
        out / "paths-animation.mp4",
        communication_rssi_threshold=communication_rssi_threshold,
    )
    sampled, reached = draw_solution_paths(
        problem,
        chosen,
        "Maximum reward",
        out / "paths.png",
        communication_rssi_threshold=communication_rssi_threshold,
    )
    save_agent_path_panels(
        problem,
        chosen["trajectories"],
        out / "agent-paths.png",
        reached,
        chosen.get("communication"),
    )


REGIMES = ("C0", "C1", "C2", "C3", "Off")
RADII = (0.05, 0.10, 0.25, 0.50)
REFERENCE_AGE_BOUNDS = {"C0": 0.0, "C1": 0.1, "C2": 0.25, "C3": 0.5, "Off": math.inf}
ATTAINMENT_RANK = 126
DEADLINE = 1.5
DEADLINE_STYLES = {
    "C0": {"color": "#3b4148", "marker": "o", "zorder": 5},
    "C1": {"color": "#1769aa", "marker": "s", "zorder": 4},
    "C2": {"color": "#c04424", "marker": "^", "zorder": 3},
    "C3": {"color": "#6f4c9b", "marker": "D", "zorder": 2},
    "Off": {"color": "#168276", "marker": "v", "zorder": 1},
}
HULL_COLORS = ("#3b4148", "#1769aa", "#c04424", "#6f4c9b")
HULL_MARKERS = ("o", "s", "^", "D")
SISR_METHODS = ("TOP-ICC Off", "SISR-TOP")
SISR_COLORS = ("#0072B2", "#D55E00")
SISR_CHECKPOINTS = (1, 10, 30, 60, 120, 300, 600)
CONTACT_COLOR = COMMUNICATION_COLORS[0]
ABSENT_CONTACT_COLOR = "#C44E52"


def _apply_communication_plot_style():
    plt.rcParams.update(
        {
            "font.size": 8,
            "axes.labelsize": 8,
            "axes.titlesize": 8,
            "legend.fontsize": 7,
            "xtick.labelsize": 7,
            "ytick.labelsize": 7,
            "lines.linewidth": 1.4,
            "pdf.fonttype": 42,
            "ps.fonttype": 42,
            "savefig.bbox": "tight",
            "savefig.pad_inches": 0.02,
        }
    )


def select_max_reward_route(data):
    """Return the highest-reward saved route, breaking ties by mean completion time."""
    maximum = max(solution["reward"] for solution in data["front"])
    options = [solution for solution in data["front"] if solution["reward"] == maximum]
    return min(options, key=lambda solution: np.mean(solution["completion_times"]))


def _trajectory_position(trajectory, time):
    if time >= trajectory["completion_time"]:
        return np.asarray(trajectory["end"]["position"], dtype=float)
    for piece in trajectory["pieces"]:
        start = piece["start_time"]
        end = start + piece["duration"]
        if start - 1e-9 <= time <= end + 1e-9:
            local = min(piece["duration"], max(0.0, time - start))
            position = np.asarray(piece["position"], dtype=float)
            velocity = np.asarray(piece["velocity"], dtype=float)
            acceleration = np.asarray(piece["acceleration"], dtype=float)
            return position + velocity * local + 0.5 * acceleration * local * local
    return np.asarray(trajectory["start"]["position"], dtype=float)


def _sample_trajectory_positions(trajectory, count=500):
    horizon = trajectory["completion_time"]
    times = np.linspace(0.0, horizon, count)
    positions = np.asarray([_trajectory_position(trajectory, time) for time in times])
    return times, positions


def _save_pdf_and_png(figure, destination):
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(destination.with_suffix(".pdf"))
    figure.savefig(destination.with_suffix(".png"), dpi=400)
    plt.close(figure)


def _read_csv(path):
    with Path(path).open(newline="") as stream:
        return list(csv.DictReader(stream))


def _read_json(path):
    return json.loads(Path(path).read_bytes())


def _save_pdf(figure, output, **options):
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    try:
        figure.savefig(output, **options)
    finally:
        plt.close(figure)
    return output


def _draw_route_panel(axis, result, solution, task_marker_scale=1.0):
    _, _, task_colors = draw_path_map(
        axis, result["problem"], solution, task_marker_scale=task_marker_scale
    )
    return task_colors


def _disconnected_intervals(solution):
    contacts = solution["communication"]["contacts"]
    mission_end = max(solution["completion_times"])
    events = sorted({0.0, mission_end, *(t for contact in contacts
                    for interval in contact["effective"] for t in interval)})
    agent_count = len(solution["trajectories"])
    for start, end in zip(events, events[1:]):
        if end - start <= 1e-9:
            continue
        midpoint = (start + end) / 2
        edges = [contact["agents"] for contact in contacts
                 if any(left < midpoint < right for left, right in contact["effective"])]
        if len(components(agent_count, edges)) > 1:
            yield start, end


@plt.rc_context()
def plot_two_robot_intermittency(result_path, output_prefix, regime_label="C3"):
    """Plot a saved two-robot route and its RSSI timeline as PDF and PNG."""
    output_prefix = Path(output_prefix)
    _apply_communication_plot_style()
    result = read_result(result_path)
    solution = select_max_reward_route(result)
    if len(solution["trajectories"]) != 2:
        raise ValueError("The selected representative must contain exactly two agents")
    fig, (path_ax, radio_ax) = plt.subplots(
        2, 1, figsize=(3.45, 4.7),
        gridspec_kw={"height_ratios": [2.15, 1.0]},
    )
    _draw_route_panel(path_ax, result, solution, task_marker_scale=.16)
    path_ax.set_xlabel("x (m)")
    path_ax.set_ylabel("y (m)")
    path_ax.set_aspect("equal", adjustable="box")
    path_ax.grid(alpha=.2)
    ymin, ymax = path_ax.get_ylim()
    path_ax.set_ylim(ymin, ymax + .9)
    tc = float(result["config"]["recurrence_bound"])
    path_ax.set_title(rf"{regime_label}: $T_c={tc:g}$ s, $Q={solution['reward']:g}$", pad=4)
    path_ax.legend(handles=[
        Line2D([], [], color=ARTICLE_COLORS[i], linewidth=2, label=f"Agent {i + 1}")
        for i in range(2)
    ], loc="upper center", frameon=False, ncol=2, handlelength=1.4,
       borderpad=.2, columnspacing=.8, handletextpad=.35)

    horizon = max(solution["completion_times"])
    times = np.linspace(0.0, horizon, 1000)
    positions = [positions_at_times(trajectory, times)
                 for trajectory in solution["trajectories"]]
    distances = np.linalg.norm(positions[0] - positions[1], axis=1)
    values = np.asarray([rssi(float(distance)) for distance in distances])
    radio_ax.plot(times, values, color="#1f77b4", linewidth=1.3)
    threshold = result.get("communication_rssi_threshold")
    if threshold is None:
        threshold = rssi(float(result["config"]["comm_range"]))
    radio_ax.axhline(threshold, color="black", linestyle="--", linewidth=.8)
    shaded = list(_disconnected_intervals(solution))
    for start, end in shaded:
        radio_ax.axvspan(start, end, color="#c95b5b", alpha=.2, linewidth=0)
    radio_ax.set(xlim=(0, horizon), xlabel="Mission time (s)", ylabel="RSSI (dBm)")
    radio_ax.grid(alpha=.2)
    radio_ax.set_ylim(float(values.min()) - 2, float(values.max()) + 10)
    radio_ax.legend(handles=[
        Line2D([], [], color="#1f77b4", linewidth=1.3, label="Pairwise RSSI"),
        Line2D([], [], color="black", linestyle="--", linewidth=.8, label="Range threshold"),
        Patch(facecolor="#c95b5b", alpha=.2, label="Network disconnected"),
    ], loc="upper center", ncol=3, frameon=False, fontsize=6.2,
       columnspacing=.7, handlelength=1.3, handletextpad=.3)
    fig.subplots_adjust(left=.17, right=.98, top=.96, bottom=.16, hspace=.42)
    output_prefix.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output_prefix.with_suffix(".pdf"), bbox_inches="tight", pad_inches=.03)
    fig.savefig(output_prefix.with_suffix(".png"), dpi=240, bbox_inches="tight", pad_inches=.03)
    plt.close(fig)
    return solution, threshold, shaded

@plt.rc_context()
def plot_route_and_rssi_comparison(
    result_paths, destination, regime_labels=None, task_marker_scale=1.0,
):
    """Plot representative routes and RSSI for several regimes of one instance."""
    _apply_communication_plot_style()
    data = [read_result(path) for path in result_paths]
    if not data or any(result["problem"] != data[0]["problem"] for result in data[1:]):
        raise ValueError("All panels must use the same physical instance")
    radii = [float(result["config"]["comm_range"]) for result in data]
    if not np.allclose(radii, radii[0], rtol=1e-12, atol=1e-12):
        raise ValueError("All panels must use the same communication radius")
    if regime_labels is not None and len(regime_labels) != len(data):
        raise ValueError("Provide one regime label per result")
    solutions = [select_max_reward_route(result) for result in data]
    count = len(data)
    fig, axes = plt.subplots(2, count, figsize=(3.2 * count, 5.2),
                             gridspec_kw={"height_ratios": [2.6, 1]}, squeeze=False)
    points = np.vstack([
        np.asarray([task["position"] for task in data[0]["problem"]["tasks"]]
                   + [data[0]["problem"]["start"], data[0]["problem"]["end"]]),
        *[_sample_trajectory_positions(trajectory)[1] for solution in solutions for trajectory in solution["trajectories"]],
    ])
    minimum, maximum = points.min(axis=0), points.max(axis=0)
    margin = np.maximum(.5, (maximum - minimum) * .06)
    horizon = max(max(solution["completion_times"]) for solution in solutions)
    colors = plt.get_cmap("tab10")
    pairs = list(combinations(range(len(solutions[0]["trajectories"])), 2))
    bounds = []
    for index, (result, solution) in enumerate(zip(data, solutions)):
        ax, radio = axes[0, index], axes[1, index]
        task_colors = _draw_route_panel(ax, result, solution, task_marker_scale)
        tc = result["config"]["recurrence_bound"]
        tc = float("inf") if tc in ("inf", "infinity") else float(tc)
        name = regime_labels[index] if regime_labels else f"case {index + 1}"
        bound = r"\infty" if np.isinf(tc) else f"{tc:.3g}"
        ax.set_title(rf"{name}: $T_c={bound}$ s, $Q={solution['reward']:g}$", fontsize=10)
        ax.set(xlabel="x (m)", xlim=(minimum[0]-margin[0], maximum[0]+margin[0]),
               ylim=(minimum[1]-margin[1], maximum[1]+margin[1]))
        ax.set_aspect("equal", adjustable="box")
        ax.grid(alpha=.2)
        times = np.linspace(0, horizon, 800)
        positions = [positions_at_times(trajectory, times) for trajectory in solution["trajectories"]]
        for pair_index, (first, second) in enumerate(pairs):
            distances = np.linalg.norm(positions[first] - positions[second], axis=1)
            values = [rssi(float(distance)) for distance in distances]
            radio.plot(times, values, color=colors(pair_index), linewidth=1.1)
            bounds.extend(values)
        threshold = result.get("communication_rssi_threshold")
        if threshold is None:
            threshold = rssi(radii[index])
        radio.axhline(threshold, color="black", linestyle="--", linewidth=.8)
        for start, end in _disconnected_intervals(solution):
            radio.axvspan(start, end, color="#c95b5b", alpha=.2, linewidth=0)
        bounds.append(threshold)
        radio.set(xlim=(0, horizon), xlabel="Mission time (s)")
        radio.grid(alpha=.2)
    low, high = min(bounds), max(bounds)
    pad = max((high - low) * .05, 1)
    for radio in axes[1]:
        radio.set_ylim(low-pad, high+pad)
    axes[0, 0].set_ylabel("y (m)")
    axes[1, 0].set_ylabel("RSSI (dBm)")
    pair_handles = [Line2D([], [], color=colors(i), label=f"{a+1}–{b+1}")
                    for i, (a, b) in enumerate(pairs)]
    pair_handles.append(Line2D([], [], color="black", linestyle="--", label="Range threshold"))
    pair_handles.append(Patch(facecolor="#c95b5b", alpha=.2, label="Network disconnected"))
    path_handles = [Line2D([], [], color=ARTICLE_COLORS[i], linewidth=3, label=f"Agent {i+1}")
                    for i in range(len(solutions[0]["trajectories"]))]
    path_handles.extend([
        Line2D([], [], marker="o", color="gray", linestyle="", label="Visited task"),
        Line2D([], [], marker="D", color="gray", linestyle="", label="Unvisited task"),
        Line2D([], [], marker="s", color="#ff6361", linestyle="", label="Start"),
        Line2D([], [], marker="X", color="#58508d", linestyle="", label="Goal"),
    ])
    fig.legend(handles=path_handles + pair_handles, loc="lower center", ncol=6,
               frameon=False, fontsize=8, bbox_to_anchor=(.5, 0))
    colorbar_axis = fig.add_axes((.92, .52, .012, .34))
    fig.colorbar(task_colors, cax=colorbar_axis, label="Task reward")
    fig.subplots_adjust(left=.055, right=.9, bottom=.20, top=.91, hspace=.35, wspace=.25)
    _save_pdf_and_png(fig, destination)

@plt.rc_context()
def plot_temporal_relay_events(
    result, destination, times, agents, solution_index, *, show_contact_timeline=False,
):
    """Plot two events that deliver the same update through an intermediate robot."""
    _apply_communication_plot_style()
    if isinstance(result, (str, Path)):
        result = read_result(result)
    if len(times) != 2 or times[0] >= times[1]:
        raise ValueError("Two chronologically ordered relay event times are required")
    source, relay, receiver = (agent - 1 for agent in agents)
    solution = result["front"][solution_index]
    agent_count = len(solution["trajectories"])
    if len({source, relay, receiver}) != 3 or not all(
        0 <= agent < agent_count for agent in (source, relay, receiver)
    ):
        raise ValueError("Provide three distinct, one-based robot numbers")
    if not solution.get("feasible"):
        raise ValueError("Selected solution is not feasible")
    checkpoints = replay_policies(solution, float(result["config"]["recurrence_bound"]))["full"].checkpoints
    frames = []
    for time in times:
        matches = [point for point in checkpoints if abs(point.time - time) < 1e-8]
        if len(matches) != 1:
            raise ValueError("Each frame must match a unique communication event")
        frames.append(matches[0])
    first, second = frames
    stamp = first.clock[relay][source]
    before_second = max(
        (point for point in checkpoints if point.time < second.time), key=lambda point: point.time
    )
    if not (abs(stamp - times[0]) < 1e-8
            and before_second.clock[receiver][source] < stamp - 1e-8
            and abs(second.clock[receiver][source] - stamp) < 1e-8):
        raise ValueError("The events do not show the same source update transferred through the relay")
    contacts = solution["communication"]["contacts"]
    for time, pair in zip(times, ((source, relay), (relay, receiver))):
        if not any(set(contact["agents"]) == set(pair)
                   and any(left - 1e-8 <= time <= right + 1e-8 for left, right in contact["effective"])
                   for contact in contacts):
            raise ValueError("Required direct contact is absent at an event")
    if show_contact_timeline:
        fig = plt.figure(figsize=(14, 7.4))
        layout = fig.add_gridspec(2, 2, height_ratios=(3, 1.4))
        axes = [fig.add_subplot(layout[0, index]) for index in range(2)]
        timeline = fig.add_subplot(layout[1, :])
        EffectiveContactPanel(
            timeline, solution, len(solution["trajectories"]), max(solution["completion_times"])
        )
        for time in times:
            timeline.axvline(time, color="black", linestyle="--", linewidth=0.8)
    else:
        fig, axes = plt.subplots(1, 2, figsize=(7, 3.6))
    colors = ("#d62728", "#0072B2", "#2ca02c", "#9467bd")
    task_colors = None
    for ax, time, pair, title in zip(
        axes, times, ((source, relay), (relay, receiver)),
        ("(a) Source meets relay", "(b) Relay meets receiver"),
    ):
        if show_contact_timeline:
            task_colors = _draw_route_panel(ax, result, solution)
        else:
            _draw_communication_routes(ax, result, solution)
        positions = [_trajectory_position(trajectory, time) for trajectory in solution["trajectories"]]
        for agent, point in enumerate(positions):
            ax.scatter(*point, color=colors[agent % len(colors)],
                       s=90 if show_contact_timeline else 65,
                       edgecolor="white", linewidth=1.1, zorder=9)
            ax.annotate(str(agent + 1), point, xytext=(5, 5), textcoords="offset points", fontsize=9, weight="bold", zorder=10)
        start, end = (positions[agent] for agent in pair)
        ax.annotate("", xy=end, xytext=start,
                    arrowprops={"arrowstyle": "->", "color": "black", "linewidth": 2.0, "mutation_scale": 16}, zorder=8)
        ax.set(title=f"{title}, t = {time:.2f} s", xlabel="x (m)", ylabel="y (m)")
        ax.set_aspect("equal", adjustable="box")
        if show_contact_timeline:
            ax.grid(alpha=.2)
        else:
            ax.xaxis.set_major_locator(MultipleLocator(5))
    paths = [np.asarray(_trajectory_position(trajectory, time))
             for trajectory in solution["trajectories"] for time in np.linspace(0, max(solution["completion_times"]), 100)]
    points = np.vstack(paths + [np.array(result["problem"]["start"]), np.array(result["problem"]["end"])])
    pad = max(float(np.ptp(points[:, 0])), float(np.ptp(points[:, 1]))) * .08
    for ax in axes:
        ax.set_xlim(float(points[:, 0].min()) - pad, float(points[:, 0].max()) + pad)
        ax.set_ylim(float(points[:, 1].min()) - pad, float(points[:, 1].max()) + pad)
    handles = [
        Line2D([], [], marker="o", color=colors[i % len(colors)], linestyle="", label=f"Agent {i+1}")
        for i in range(agent_count)
    ]
    handles.append(Line2D([], [], color="black", label="Information transfer"))
    if show_contact_timeline:
        handles.append(Line2D([], [], marker="D", color="tab:red", markerfacecolor="none",
                              linestyle="", label="Free waypoint"))
    fig.legend(handles=handles, loc="lower center", ncol=len(handles),
               frameon=False, fontsize=8, bbox_to_anchor=(.5, .01))
    if task_colors is not None:
        colorbar_axis = fig.add_axes((.93, .59, .012, .31))
        colorbar = fig.colorbar(task_colors, cax=colorbar_axis)
        colorbar.set_label("Reward Value", fontsize=14)
        colorbar.ax.tick_params(labelsize=11)
    if show_contact_timeline:
        fig.subplots_adjust(left=.08, right=.91, bottom=.14, top=.94, hspace=.3, wspace=.18)
    else:
        fig.subplots_adjust(left=.08, right=.97, bottom=.22, top=.93, wspace=.26)
    _save_pdf_and_png(fig, destination)

def _record(solution, pair):
    normalized = tuple(sorted(pair))
    for record in solution["communication"]["contacts"]:
        if tuple(sorted(record["agents"])) == normalized:
            return record
    raise ValueError(f"Missing contact pair {normalized}")


def _covers(intervals, start, end):
    cursor = start
    for left, right in sorted(intervals):
        if right < cursor - 1e-9:
            continue
        if left > cursor + 1e-9:
            return False
        cursor = max(cursor, right)
        if cursor >= end - 1e-9:
            return True
    return cursor >= end - 1e-9


def _complement(intervals, horizon):
    gaps = []
    cursor = 0.0
    for start, end in sorted(intervals):
        start = max(0.0, start)
        end = min(horizon, end)
        if start > cursor + 1e-9:
            gaps.append((cursor, start))
        cursor = max(cursor, end)
    if cursor < horizon - 1e-9:
        gaps.append((cursor, horizon))
    return gaps


def _draw_tasks(ax, problem, solution):
    reached = set().union(*(set(tasks) for tasks in solution["reached_tasks"]))
    collected = [task for task in problem["tasks"] if task["id"] in reached]
    uncollected = [task for task in problem["tasks"] if task["id"] not in reached]
    if uncollected:
        ax.scatter(
            [task["position"][0] for task in uncollected],
            [task["position"][1] for task in uncollected],
            s=9,
            color="0.72",
            zorder=1,
        )
    if collected:
        ax.scatter(
            [task["position"][0] for task in collected],
            [task["position"][1] for task in collected],
            s=23,
            marker="D",
            facecolor="#E69F00",
            edgecolor="black",
            linewidth=0.35,
            zorder=5,
        )


def _draw_communication_routes(ax, data, solution):
    _draw_tasks(ax, data["problem"], solution)
    sampled = []
    maximum_speed = maximum_trajectory_speed(solution["trajectories"])
    agent_count = len(solution["trajectories"])
    for agent, trajectory in enumerate(solution["trajectories"]):
        times, positions = _sample_trajectory_positions(trajectory)
        sampled.append((times, positions))
        midpoints = (times[:-1] + times[1:]) / 2
        colors = agent_colors_at_times(
            agent,
            midpoints,
            trajectory,
            solution.get("communication"),
            agent_count,
            maximum_speed,
        )
        ax.add_collection(LineCollection(
            np.stack([positions[:-1], positions[1:]], axis=1),
            colors=colors,
            linewidths=1.8,
            zorder=3,
        ))
        ax.plot([], [], color=ARTICLE_COLORS[agent], label=f"Agent {agent + 1}")
    start = data["problem"]["start"]
    end = data["problem"]["end"]
    ax.scatter(*start, marker="s", s=25, color="black", zorder=6)
    ax.scatter(*end, marker="*", s=42, color="black", zorder=6)
    ax.set_aspect("equal", adjustable="box")
    ax.grid(color="0.88", linewidth=0.45)
    return sampled


def _indirect_interval(solution):
    horizon = max(solution["completion_times"])
    agents = range(len(solution["trajectories"]))
    candidates = []
    for first in agents:
        for second in range(first + 1, len(solution["trajectories"])):
            gaps = _complement(_record(solution, (first, second))["raw"], horizon)
            for relay in agents:
                if relay in (first, second):
                    continue
                first_relay = _record(solution, (first, relay))["raw"]
                second_relay = _record(solution, (second, relay))["raw"]
                for start, end in gaps:
                    if _covers(first_relay, start, end) and _covers(second_relay, start, end):
                        candidates.append((end - start, start, end, first, second, relay))
    if not candidates:
        raise ValueError("No indirect-only interval found")
    return max(candidates)


def _front_solution(data, solution_index):
    if solution_index is not None and not 0 <= solution_index < len(data["front"]):
        raise ValueError("Solution index is outside the saved front")
    return select_max_reward_route(data) if solution_index is None else data["front"][solution_index]


@plt.rc_context()
def plot_indirect_communication(result_path, destination, solution_index=None):
    """Show a saved interval with indirect connectivity and the robot positions."""
    _apply_communication_plot_style()
    data = read_result(result_path)
    solution = _front_solution(data, solution_index)
    _, start, end, first, second, relay = _indirect_interval(solution)
    instant = (start + end) / 2
    figure, (path_ax, time_ax) = plt.subplots(
        1, 2, figsize=(7.16, 2.72), gridspec_kw={"width_ratios": (1.12, 1)}
    )
    _draw_communication_routes(path_ax, data, solution)
    positions = [
        _trajectory_position(trajectory, instant) for trajectory in solution["trajectories"]
    ]
    maximum_speed = maximum_trajectory_speed(solution["trajectories"])
    for agent, position in enumerate(positions):
        color = agent_colors_at_times(
            agent,
            [instant],
            solution["trajectories"][agent],
            solution.get("communication"),
            len(solution["trajectories"]),
            maximum_speed,
        )[0]
        path_ax.scatter(
            *position,
            s=38,
            color=color,
            edgecolor="white",
            linewidth=0.7,
            zorder=8,
        )
        path_ax.annotate(
            str(agent + 1),
            position,
            xytext=(4, 4),
            textcoords="offset points",
            fontsize=7,
            weight="bold",
        )
    for agent in (first, second):
        path_ax.plot(
            [positions[relay][0], positions[agent][0]],
            [positions[relay][1], positions[agent][1]],
            color=CONTACT_COLOR,
            linewidth=1.6,
            zorder=7,
        )
    path_ax.plot(
        [positions[first][0], positions[second][0]],
        [positions[first][1], positions[second][1]],
        color=ABSENT_CONTACT_COLOR,
        linestyle="--",
        linewidth=1.1,
        zorder=6,
    )
    path_ax.set(
        title=rf"(a) Paths and links at $t={instant:.2f}$ s",
        xlabel="$x$ (m)",
        ylabel="$y$ (m)",
    )
    records = sorted(
        solution["communication"]["contacts"], key=lambda item: tuple(item["agents"])
    )
    for row, record in enumerate(records):
        for left, right in record["raw"]:
            time_ax.broken_barh(
                [(left, right - left)],
                (row - 0.28, 0.56),
                facecolors=CONTACT_COLOR,
                edgecolors="none",
            )
    time_ax.axvspan(start, end, color=ABSENT_CONTACT_COLOR, alpha=0.13)
    time_ax.axvline(instant, color="black", linestyle=":", linewidth=0.9)
    time_ax.set(
        title="(b) Direct contact intervals",
        xlabel="Mission time (s)",
        ylabel="Agent pair",
        yticks=range(len(records)),
        yticklabels=[
            f"{record['agents'][0] + 1}--{record['agents'][1] + 1}"
            for record in records
        ],
        xlim=(0.0, max(solution["completion_times"])),
        ylim=(-0.6, len(records) - 0.4),
    )
    time_ax.grid(axis="x", color="0.88", linewidth=0.45)
    time_ax.text(
        (start + end) / 2,
        len(records) - 0.52,
        rf"indirect only: {end - start:.2f} s",
        color=ABSENT_CONTACT_COLOR,
        ha="center",
        va="top",
        fontsize=7,
    )
    handles = [
        Line2D([], [], color=CONTACT_COLOR, linewidth=2, label="Direct link present"),
        Line2D(
            [], [], color=ABSENT_CONTACT_COLOR, linestyle="--", label="External direct link absent"
        ),
    ]
    figure.legend(handles=handles, loc="lower center", ncol=2, frameon=False)
    figure.subplots_adjust(left=0.075, right=0.995, top=0.88, bottom=0.23, wspace=0.28)
    _save_pdf_and_png(figure, destination)


# E4: How does forwarding change peak information age on the same trajectories?
@plt.rc_context()
def plot_relay_replay(result_path, destination, solution_index=None):
    """Compare direct, simultaneous and full information age on a saved route."""
    _apply_communication_plot_style()
    data = read_result(result_path)
    solution = _front_solution(data, solution_index)
    if len(solution["trajectories"]) < 2:
        raise ValueError("A relay comparison requires at least two agents")
    bound = float(data["config"]["recurrence_bound"])
    policies = replay_policies(solution, bound if np.isfinite(bound) else None)
    gain = np.asarray(policies["direct"].pair_peaks) - np.asarray(policies["simultaneous"].pair_peaks)
    np.fill_diagonal(gain, -np.inf)
    receiver, source = np.unravel_index(np.argmax(gain), gain.shape)
    fig, (paths, intervals, ages) = plt.subplots(1, 3, figsize=(11, 3.4), constrained_layout=True)
    _draw_communication_routes(paths, data, solution)
    paths.set(title="(a) Physical trajectories", xlabel="x (m)", ylabel="y (m)")
    paths.legend(frameon=False)
    contacts = solution["communication"]["contacts"]
    labels = []
    for index, contact in enumerate(contacts):
        labels.append("–".join(str(i + 1) for i in contact["agents"]))
        for start, end in contact.get("effective", contact["raw"]):
            intervals.plot([start, end], [index, index], linewidth=4, color=CONTACT_COLOR)
    intervals.set(yticks=range(len(labels)), yticklabels=labels, title="(b) Effective contact intervals",
                  xlabel="Mission time (s)", ylabel="Agent pair")
    for name, policy in policies.items():
        times, values = [], []
        previous = None
        for point in policy.checkpoints:
            if previous is not None:
                middle = (previous.time + point.time) / 2
                edges = [c["agents"] for c in contacts
                         if any(a < middle < b for a, b in c.get("effective", c["raw"]))]
                clock = np.array(previous.clock)
                update_information(clock, point.time, edges, name)
                times.append(point.time)
                values.append(point.time - clock[receiver, source])
            times.append(point.time)
            values.append(point.time - point.clock[receiver][source])
            previous = point
        ages.plot(times, values, linestyle={"direct": "-", "simultaneous": "--", "full": ":"}[name], label=name)
    if np.isfinite(bound):
        ages.axhline(bound, linestyle="--", color="black", label=f"$T_c$ = {bound:.2f} s")
    ages.set(title=f"(c) Age of agent {source + 1} at agent {receiver + 1}",
             xlabel="Mission time (s)", ylabel="Information age (s)")
    ages.legend(frameon=False)
    _save_pdf_and_png(fig, destination)


def _read_deadline_archive_points(row, t_ref, total_reward, raw_results) -> list[dict[str, float | str]]:
    """Read the feasible points from the independently validated archive."""
    instance, regime = row["instance_id"], row["regime"]
    tc = float(row["tc"])
    expected = REFERENCE_AGE_BOUNDS[regime]
    if (math.isinf(expected) and not math.isinf(tc / t_ref)) or (
            not math.isinf(expected) and not math.isclose(tc / t_ref, expected, rel_tol=1e-12, abs_tol=1e-12)):
        raise ValueError(f"{regime} recurrence bound mismatch for {instance}")
    if row["status"] != "completed" or row["has_feasible"] != "True":
        raise ValueError(f"Run not marked completed/feasible for {instance}")
    artifact = Path(row["artifact_dir"])
    if not artifact.is_dir() and "raw" in artifact.parts:
        artifact = raw_results.joinpath(*artifact.parts[artifact.parts.index("raw") + 1:])
    validation = json.loads((artifact / "validation.json").read_text())
    if validation.get("status") != "passed" or validation.get("exit_code") != 0:
        raise ValueError(f"Saved archive validation did not pass for {instance}")
    independent = json.loads((artifact / "independent-validation.json").read_text())
    reports = independent.get("reports", [])
    if (independent.get("validated_count") != len(reports) or independent.get("feasible_count") != len(reports)
            or independent.get("heading_alignment_valid") is not True):
        raise ValueError(f"Independent validation incomplete for {instance}")
    points = []
    for report in reports:
        if not all(report.get(key) is True for key in ("feasible", "budget_valid", "motion_valid")):
            raise ValueError(f"Saved archive contains a failed independent report for {instance}")
        times = [float(value) for value in report["completion_times"]]
        age, bound = float(report["peak_staleness"]), float(report.get("recurrence_bound", tc))
        if (not times or total_reward <= 0 or not math.isclose(bound, tc, rel_tol=1e-10, abs_tol=1e-10)
                or age < -1e-10 or (math.isfinite(tc) and age > tc + 1e-8)):
            raise ValueError(f"Invalid independently validated metrics for {instance}")
        points.append({"instance": instance, "x": mean(times) / t_ref,
                       "q": float(report["reward"]) / total_reward})
    if not points:
        raise ValueError(f"No independently validated points for {instance} {regime}")
    return points

def load_deadline_reward_attainment(snapshot, maps_directory):
    """Rebuild rank-126 curves from the validated frozen search archives."""
    snapshot, maps_directory = Path(snapshot), Path(maps_directory)
    raw_results = snapshot.parents[1] / "rerun-20261205/raw"
    needed = {(radius, regime) for radius in RADII for regime in REGIMES}
    grouped: dict[tuple[float, str], list[dict[str, str]]] = {key: [] for key in needed}
    manifest = {j["job_id"]: j for j in _read_json(snapshot / "manifest.json")["jobs"]}
    for r in _read_json(snapshot / "validated_jobs.json"):
        job = manifest[r["job_id"]]
        if job["variant"] == "TOPICC-full":
            key = (job["alpha"], job["regime"])
            grouped[key].append(dict(r, tc=job["config"]["tc"], has_feasible="True"))
    maps = {}
    for rows in grouped.values():
        for row in rows:
            instance = row["instance_id"]
            if instance not in maps:
                data = _read_json(maps_directory / f"{instance}.json")
                t_ref = mean(float(agent["distance_budget"]) for agent in data["agents"]) / 3.0
                total = sum(float(task["reward"]) for task in data["tasks"])
                maps[instance] = (t_ref, total)
    cell_points = {
        key: [
            point for row in rows for point in
            _read_deadline_archive_points(row, *maps[row["instance_id"]], raw_results)
        ]
        for key, rows in grouped.items()
    }
    for key, rows in grouped.items():
        assert len(rows) == len(set(r["instance_id"] for r in rows))
        assert math.ceil(len(rows) / 2) == ATTAINMENT_RANK
        assert len({point["instance"] for point in cell_points[key]}) == len(rows)

    curves: dict[tuple[float, str], list[tuple[float, float]]] = {}
    for key, eligible in cell_points.items():
        events = sorted({float(point["x"]) for point in eligible})
        values: list[tuple[float, float]] = []
        running: dict[str, float] = {}
        by_time: dict[float, list[dict[str, float | str]]] = {}
        for point in eligible:
            by_time.setdefault(float(point["x"]), []).append(point)
        for x in events:
            for point in by_time[x]:
                instance = str(point["instance"])
                running[instance] = max(running.get(instance, -math.inf), float(point["q"]))
            if len(running) >= ATTAINMENT_RANK:
                values.append((x, sorted(running.values(), reverse=True)[ATTAINMENT_RANK - 1]))
        curves[key] = values

    deadline_values = {}
    for key, points in cell_points.items():
        best = {}
        for point in points:
            if point["x"] <= DEADLINE:
                instance = point["instance"]
                best[instance] = max(best.get(instance, -math.inf), point["q"])
        if len(best) != len(grouped[key]):
            raise ValueError(f"Deadline incumbent missing for {key}")
        deadline_values[key] = sorted(best.values(), reverse=True)[ATTAINMENT_RANK - 1]
    xmax = max(float(point["x"]) for cell in cell_points.values() for point in cell)
    counts = {key: len(rows) for key, rows in grouped.items()}
    return curves, deadline_values, xmax, counts

@plt.rc_context()
def plot_deadline_reward_attainment(curves, deadline_values, xmax, output):
    """Render the attainable reward curves and mark the paper's deadline."""
    from scipy.interpolate import PchipInterpolator

    plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 6.5,
                         "axes.labelsize": 7, "xtick.labelsize": 5.7,
                         "ytick.labelsize": 5.7, "pdf.fonttype": 42, "ps.fonttype": 42})
    ymax = max(y for values in curves.values() for _, y in values)
    ytop = max(0.25, ymax * 1.08)
    fig, axes = plt.subplots(1, 4, figsize=(7.0, 2.1), sharex=True, sharey=True)
    for ax, radius in zip(axes, RADII):
        for regime in REGIMES:
            values = curves[(radius, regime)]
            if not values:
                continue
            event_xs = np.asarray([x for x, _ in values])
            event_ys = np.asarray([y for _, y in values])
            support = event_xs[0]
            # Sample the right-continuous empirical threshold on a shared
            # 0.1 Tref grid, retaining exact support, deadline, and horizon.
            grid = np.arange(math.ceil(support * 10), math.floor(xmax * 10) + 1) / 10.0
            anchors = np.unique(np.concatenate(([support], grid, [DEADLINE, xmax])))
            anchors = anchors[(anchors >= support) & (anchors <= xmax)]
            indices = np.searchsorted(event_xs, anchors, side="right") - 1
            anchor_ys = event_ys[indices]
            dense_xs = np.unique(np.concatenate((
                np.linspace(support, xmax, max(2, int(math.ceil((xmax - support) * 100)) + 1)),
                anchors)))
            dense_ys = PchipInterpolator(anchors, anchor_ys)(dense_xs)
            style = DEADLINE_STYLES[regime]
            ax.plot(dense_xs, dense_ys, color=style["color"], linewidth=1.15,
                    label=regime, zorder=style["zorder"])
            value = deadline_values[(radius, regime)]
            if value is not None:
                ax.scatter([DEADLINE], [value], marker=style["marker"], s=12,
                           facecolor=style["color"], edgecolor="white", linewidth=0.35,
                           zorder=style["zorder"] + 3)
        ax.set_xlim(0.0, xmax)
        ax.set_ylim(0.0, ytop)
        ax.set_yticks(np.arange(0.0, ytop + 1e-8, 0.1))
        ax.set_title(f"$R/D={radius:.2f}$", fontsize=7, pad=4)
        ax.axvline(DEADLINE, color="#707780", linewidth=0.6, zorder=1)
        ax.grid(axis="y", color="#d9dee4", linewidth=0.4)
        ax.set_axisbelow(True)
        ax.spines[["top", "right", "left", "bottom"]].set_visible(False)
        ax.tick_params(axis="both", length=2, width=0.55, color="#555b62", pad=1.5)
    axes[0].set_ylabel("Reward / total reward", labelpad=3)
    fig.supxlabel(r"Mean completion time limit / $T_{\mathrm{ref}}$", fontsize=7, y=0.01)
    handles = [Line2D([0], [0], color=DEADLINE_STYLES[regime]["color"], linewidth=1.15,
                      marker=DEADLINE_STYLES[regime]["marker"], markersize=4,
                      markerfacecolor=DEADLINE_STYLES[regime]["color"], markeredgecolor="white",
                      markeredgewidth=0.35, label=regime) for regime in REGIMES]
    labels = list(REGIMES)
    fig.legend(handles, labels, loc="upper center", bbox_to_anchor=(0.5, 1.04),
               ncol=5, frameon=False, fontsize=6.2, handlelength=1.6,
               columnspacing=1.2, handletextpad=0.4)
    fig.subplots_adjust(left=0.075, right=0.99, bottom=0.19, top=0.82, wspace=0.12)
    return _save_pdf(
        fig, output, bbox_inches="tight",
        metadata={"Title": "E1 reward attainment across recurrence regimes and communication radii"},
    )

@plt.rc_context()
def plot_visited_task_hull_coverage(values, output):
    """Plot the fraction of all rewarded-site hull area covered by visits."""
    plt.rcParams.update({"font.family":"serif", "font.size":8.5, "axes.labelsize":9,
                         "pdf.fonttype":42, "ps.fonttype":42})
    fig, ax = plt.subplots(figsize=(3.4, 2.1), constrained_layout=True)
    x = np.arange(len(REGIMES))
    for i, radius in enumerate(RADII):
        y = [values[radius][c] for c in REGIMES]
        ax.plot(x, y, color=HULL_COLORS[i], marker=HULL_MARKERS[i], linewidth=1.65,
                markersize=4.5, markerfacecolor="white", markeredgewidth=1.1,
                label=fr"$R/D={radius:.2f}$")
    ax.set_ylabel("Visited-task hull area (%)")
    ax.set_xticks(x, REGIMES)
    ax.set_xlabel("Communication regime")
    ax.yaxis.set_major_formatter(PercentFormatter(xmax=1.0, decimals=0))
    ax.yaxis.set_major_locator(MultipleLocator(.04))
    ax.set_ylim(bottom=0, top=max(0.17, 1.06 * max(max(row.values()) for row in values.values())))
    ax.grid(axis="y", color="#d9dde2", linewidth=.65)
    ax.spines[["top", "right"]].set_visible(False)
    ax.tick_params(length=0)
    ax.margins(x=.08)
    ax.legend(frameon=False, ncol=2, loc="lower center", bbox_to_anchor=(.5, 1.01),
              handlelength=1.6, columnspacing=1.0, labelspacing=.25, fontsize=7.8)
    return _save_pdf(fig, output, bbox_inches="tight", metadata={"Title": "E1 rewarded-site hull area fraction"})

@plt.rc_context()
def save_path_animation(
    problem: dict,
    solution: dict,
    output_path: str | Path,
    fps: int = 15,
    playback_seconds: float = 12.0,
    communication_rssi_threshold: float | None = None,
) -> Path:
    """Animate a selected saved solution, including effective links and arrivals."""
    import imageio_ffmpeg
    from matplotlib.animation import FFMpegWriter, FuncAnimation
    from matplotlib.quiver import Quiver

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


@plt.rc_context()
def plot_mean_reward_heatmap(rows, output):
    """Plot the saved mean normalized reward by radio range and age regime."""
    radii = sorted({float(row["alpha"]) for row in rows})
    values = {
        (float(row["alpha"]), row["regime"]): float(row["mean_instance_q"])
        for row in rows
        if row["mean_instance_q"] not in (None, "")
    }
    rewards = np.array([
        [values.get((radius, regime), np.nan) for regime in REGIMES]
        for radius in radii
    ])
    figure, axis = plt.subplots(figsize=(4.5, 2.7), constrained_layout=True)
    heatmap = axis.imshow(rewards, aspect="auto", cmap="RdYlGn")
    for (row, column), reward in np.ndenumerate(rewards):
        if np.isfinite(reward):
            red, green, blue, _ = heatmap.cmap(heatmap.norm(reward))
            luminance = .299 * red + .587 * green + .114 * blue
            axis.text(column, row, f"{reward:.3f}", ha="center", va="center",
                      fontsize=8, color="black" if luminance > .5 else "white")
    axis.set(
        xticks=range(len(REGIMES)), xticklabels=REGIMES,
        yticks=range(len(radii)), yticklabels=[f"{radius:g}" for radius in radii],
        ylabel="Relative radius R/D", xlabel="Communication regime",
    )
    figure.colorbar(heatmap, ax=axis, label="Mean normalized reward")
    return _save_pdf(figure, output, bbox_inches="tight")


def load_sisr_reward_plot_data(directory):
    """Read the normalized checkpoints and align final rewards by instance."""
    directory = Path(directory)
    points = [
        dict(instance=row["instance"], method=row["method"], seconds=int(row["seconds"]),
             q=float(row["q"]) if row["q"] else None)
        for row in _read_csv(directory / "anytime.csv")
    ]
    final_time = SISR_CHECKPOINTS[-1]
    final = {
        (point["instance"], point["method"]): point["q"]
        for point in points
        if point["seconds"] == final_time and point["q"] is not None
    }
    pairs = [
        (final[row["instance"], "SISR-TOP"], final[row["instance"], "TOP-ICC Off"])
        for row in _read_csv(directory / "paired_results.csv")
    ]
    return points, pairs


@plt.rc_context()
def plot_off_vs_sisr_reward(points, final_pairs, output):
    """Plot incumbent reward quartiles and paired final rewards for Off and SISR."""
    plt.rcParams["pdf.fonttype"] = 42
    figure, (anytime, final) = plt.subplots(1, 2, figsize=(5.0, 2.05), layout="constrained")
    for method, color in zip(SISR_METHODS, SISR_COLORS):
        quantiles = np.asarray([
            np.percentile([
                row["q"] for row in points
                if row["method"] == method and row["seconds"] == t and row["q"] is not None
            ], [25, 50, 75])
            for t in SISR_CHECKPOINTS
        ])
        anytime.fill_between(SISR_CHECKPOINTS, quantiles[:, 0], quantiles[:, 2], color=color, alpha=.14)
        anytime.plot(SISR_CHECKPOINTS, quantiles[:, 1], label=method, lw=1.25, color=color)
    anytime.set(xlabel="Search time (s)", ylabel="Reward / total reward", xlim=(0, SISR_CHECKPOINTS[-1]))
    anytime.legend(frameon=False, fontsize=7)

    sisr, topicc = zip(*final_pairs)
    upper = max(max(sisr), max(topicc)) * 1.04
    final.plot([0, upper], [0, upper], "--", color=".45", lw=.8)
    final.scatter(sisr, topicc, s=9, alpha=.55, color=SISR_COLORS[0], linewidths=0)
    final.set(xlim=(0, upper), ylim=(0, upper), xlabel="SISR-TOP normalized reward",
              ylabel="TOP-ICC normalized reward")
    for axis in (anytime, final):
        axis.tick_params(labelsize=7)
        axis.xaxis.label.set_size(8)
        axis.yaxis.label.set_size(8)
        axis.spines[["top", "right"]].set_visible(False)
    return _save_pdf(figure, output, bbox_inches="tight")


@plt.rc_context()
def plot_continuous_connectivity_reward_pairs(rows, output):
    """Plot the paired normalized rewards of TOP-ICC C0 and both TOP-CC baselines."""
    valid = [
        row for row in rows
        if row["paired"] in ("True", True)
        and row["topicc_q"] not in ("", None)
        and row["baseline_q"] not in ("", None)
    ]
    maximum_reward = max(
        (float(row[key]) for row in valid for key in ("topicc_q", "baseline_q")), default=.1
    )
    limit = max(.1, maximum_reward) * 1.05
    figure, axes = plt.subplots(2, 2, figsize=(7.1, 5.5), constrained_layout=True, sharex=True, sharey=True)
    styles = {
        "TOPCC-native": ("#0072B2", "o", "TOP-CC native"),
        "TOPCC-matched": ("#D55E00", "^", "TOP-CC matched"),
    }
    for radius, axis in zip(RADII, axes.flat):
        axis.plot([0, limit], [0, limit], "--", color="gray", linewidth=.8)
        for baseline, (color, marker, label) in styles.items():
            pairs = [row for row in valid if float(row["alpha"]) == radius and row["baseline"] == baseline]
            axis.scatter(
                [float(row["baseline_q"]) for row in pairs],
                [float(row["topicc_q"]) for row in pairs],
                color=color, marker=marker, s=16, alpha=.58, label=f"{label} (n={len(pairs)})",
            )
        axis.set(xlim=(0, limit), ylim=(0, limit), aspect="equal",
                 xlabel="TOP-CC normalized reward", ylabel="TOP-ICC normalized reward",
                 title=f"R/D = {radius:.2f}")
        axis.legend(fontsize=7, frameon=False)
    return _save_pdf(figure, output)


def load_visited_task_hull_coverage(path):
    """Read the paper's mean visited-task hull fraction for each radius and regime."""
    values = {radius: {} for radius in RADII}
    for row in _read_csv(path):
        values[float(row["alpha"])][row["regime"]] = float(row["mean_hull_fraction"])
    if any(set(regimes) != set(REGIMES) for regimes in values.values()):
        raise ValueError("Hull coverage must contain one value per radius and regime")
    return values


def animate_saved_route(result_path, output, solution_index=None, *, fps=15, playback_seconds=12.0):
    """Animate the representative route or a specified saved Pareto-front entry."""
    result = read_result(result_path)
    solution = select_max_reward_route(result) if solution_index is None else result["front"][solution_index]
    threshold = result.get("communication_rssi_threshold")
    if threshold is None and result.get("config", {}).get("comm_range"):
        threshold = rssi(result["config"]["comm_range"])
    return save_path_animation(
        result["problem"], solution, output, fps=fps, playback_seconds=playback_seconds,
        communication_rssi_threshold=threshold,
    )


def render_paper_figures(project_root, output, *, figures=range(1, 9), animations=False):
    """Render the selected numbered figures from the data cited in the manuscript."""
    project_root, output = Path(project_root), Path(output)
    snapshot = project_root / "results/analysis/paper-refresh-20261212"
    extended = snapshot / "extended"
    cases = project_root / "results/2026-12-12"
    for number in figures:
        if number == 1:
            directory = cases / "fig1-ten-rewards-origin"
            regime = _read_json(directory / "figure-selection.json")["selected_regime"]
            result = directory / f"{regime}-600s/result.json"
            plot_two_robot_intermittency(result, output / "fig1-ten-rewards-origin", regime)
            if animations:
                animate_saved_route(result, output / "fig1-ten-rewards-origin.mp4")
        elif number == 2:
            manifest = _read_json(cases / "fig2-agriculture/figure-manifest.json")
            labels = manifest["arguments"]["regime_labels"]
            results = [project_root / manifest["inputs"][regime]["path"] for regime in labels]
            plot_route_and_rssi_comparison(
                results, output / "fig2-agriculture", labels, manifest["arguments"]["task_marker_scale"]
            )
            if animations:
                for regime, result in zip(labels, results):
                    animate_saved_route(result, output / f"fig2-agriculture-{regime}.mp4")
        elif number == 3:
            plot_mean_reward_heatmap(_read_csv(snapshot / "E1/regime_summary.csv"), output / "e1.pdf")
        elif number == 4:
            curves, thresholds, horizon, counts = load_deadline_reward_attainment(
                snapshot, project_root / "maps/chao/official"
            )
            plot_deadline_reward_attainment(curves, thresholds, horizon, output / "e1-aggregate-tradeoff.pdf")
            with (output / "figure_deadline_thresholds.csv").open("w", newline="") as stream:
                writer = csv.writer(stream)
                writer.writerow(["alpha", "regime", "n", "rank", "threshold_at_1_5"])
                for key in sorted(thresholds):
                    writer.writerow([*key, counts[key], ATTAINMENT_RANK, thresholds[key]])
        elif number == 5:
            values = load_visited_task_hull_coverage(extended / "team_hull_summary.csv")
            plot_visited_task_hull_coverage(values, output / "e1-team-dispersion.pdf")
        elif number == 6:
            points, pairs = load_sisr_reward_plot_data(snapshot / "sisr-losses")
            plot_off_vs_sisr_reward(points, pairs, output / "e2.pdf")
        elif number == 7:
            pairs = _read_csv(snapshot / "E3/paired_results.csv")
            plot_continuous_connectivity_reward_pairs(pairs, output / "e3.pdf")
        elif number == 8:
            result = project_root / "results/rerun-20261205/raw/pre-rerun-20261205/3a69f342268e8be95382/result.json"
            plot_temporal_relay_events(
                result, output / "e4", (8.266404863593094, 9.270857262870365), (2, 1, 3), 2,
            )
            if animations:
                animate_saved_route(result, output / "e4.mp4", solution_index=2)
        else:
            raise ValueError(f"Unknown paper figure {number}")


def render_contact_sweep(
    result_paths, output, *, regime_labels=None, relay_frames=None, relay_agents=None,
    solution_index=None, task_marker_scale=1.0,
):
    """Render routes and RSSI, or the two events and contact timeline of a saved relay."""
    if relay_frames is None:
        return plot_route_and_rssi_comparison(result_paths, output, regime_labels, task_marker_scale)
    if len(result_paths) != 1 or relay_agents is None or solution_index is None:
        raise ValueError("Relay frames require one result, a solution index, and source/relay/receiver agents")
    return plot_temporal_relay_events(
        result_paths[0], output, relay_frames, relay_agents, solution_index,
        show_contact_timeline=True,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[3],
                        help="Repository containing the frozen manuscript results")
    parser.add_argument("--output", type=Path, required=True, help="New output directory")
    parser.add_argument("--figures", nargs="+", type=int, choices=range(1, 9))
    parser.add_argument("--animate", action="store_true", help="Also render MP4s for the route figures")
    parser.add_argument("--tc-results", nargs="+", type=Path, help="Saved results for the contact sweep")
    parser.add_argument("--regime-labels", nargs="+", help="One label per contact-sweep result")
    parser.add_argument("--task-marker-scale", type=float, default=1.0)
    parser.add_argument("--relay-frames", nargs=2, type=float, metavar=("FIRST_TIME", "SECOND_TIME"))
    parser.add_argument("--relay-agents", nargs=3, type=int, metavar=("SOURCE", "RELAY", "RECEIVER"))
    parser.add_argument("--indirect-result", type=Path, help="Saved result for the indirect connectivity diagnostic")
    parser.add_argument("--relay-result", type=Path, help="Saved result for the relay policy diagnostic")
    parser.add_argument("--solution-index", type=int, help="Zero-based index in the saved front")
    args = parser.parse_args()
    diagnostic = args.tc_results or args.indirect_result or args.relay_result
    if diagnostic and (args.figures or args.animate):
        parser.error("choose manuscript figures or saved-result diagnostics")
    if (args.regime_labels or args.relay_frames or args.relay_agents) and not args.tc_results:
        parser.error("regime labels and relay event options require --tc-results")
    if args.relay_frames and (len(args.tc_results) != 1 or not args.relay_agents or args.solution_index is None):
        parser.error("relay frames require one result, --relay-agents and --solution-index")
    if args.solution_index is not None and not (args.relay_frames or args.indirect_result or args.relay_result):
        parser.error("--solution-index requires a relay or connectivity diagnostic")
    try:
        args.output.mkdir(parents=True)
    except FileExistsError:
        parser.error(f"output directory already exists: {args.output}")
    plt.switch_backend("Agg")
    if not diagnostic:
        render_paper_figures(args.root, args.output, figures=args.figures or range(1, 9), animations=args.animate)
        return
    if args.tc_results:
        render_contact_sweep(
            args.tc_results, args.output / "tc-contact-sweep", regime_labels=args.regime_labels,
            relay_frames=args.relay_frames, relay_agents=args.relay_agents,
            solution_index=args.solution_index, task_marker_scale=args.task_marker_scale,
        )
    if args.indirect_result:
        plot_indirect_communication(
            args.indirect_result, args.output / "indirect-communication", args.solution_index
        )
    if args.relay_result:
        plot_relay_replay(args.relay_result, args.output / "relay-replay", args.solution_index)


if __name__ == "__main__":
    main()
