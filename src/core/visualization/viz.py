"""Portable Pareto and continuous trajectory plots for saved KOP results."""

import json
from pathlib import Path

import numpy as np
from matplotlib import gridspec
from matplotlib import pyplot as plt

from ..application.result_io import read_result
from ..evaluation.communication import components
from .viz_paths import (
    draw_speed_paths,
    draw_task_markers,
    save_agent_path_panels,
)


def plot_execution_time(data: dict, output_dir: Path, elapsed_seconds: float) -> None:
    """Draw disjoint timing regions with area and color proportional to seconds."""
    from matplotlib import pyplot as plt
    from matplotlib.colors import Normalize
    from matplotlib.patches import Rectangle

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


def plot_result(data_orpath, output_dir):
    """Plot saved full trajectories; no straight-line route approximation."""
    from pathlib import Path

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
    from .visualization import save_path_animation

    communication_rssi_threshold = data.get("communication_rssi_threshold")
    if communication_rssi_threshold is None and data.get("config", {}).get("comm_range"):
        from ..evaluation.rssi import rssi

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


def plot_comparison(named_results, output_path):
    fig, ax = plt.subplots(figsize=(9, 6))
    for name, data in named_results:
        front = sorted(data["front"], key=lambda s: s["objectives"][1])
        ax.plot(
            [s["objectives"][1] for s in front],
            [s["reward"] for s in front],
            marker=".",
            label=name,
            alpha=0.8,
        )
    ax.set(
        xlabel="Average completion time (s; minimize)",
        ylabel="Reward (maximize)",
        title="Matched-budget epsilon archive fronts",
    )
    ax.grid(alpha=0.2)
    ax.legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(output_path, dpi=150)
    plt.close(fig)
