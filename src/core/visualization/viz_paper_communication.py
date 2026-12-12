"""Paper-ready trajectory and temporal-contact figures from saved results."""

from argparse import ArgumentParser
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.collections import LineCollection
from matplotlib.lines import Line2D
import numpy as np

from ..application.result_io import read_result
from ..evaluation.communication import update_information
from ..evaluation.relay_replay import replay_policies
from .viz_paths import (
    ARTICLE_COLORS,
    COMMUNICATION_COLORS,
    agent_colors_at_times,
    communication_rssi_history,
    draw_speed_paths,
    draw_task_markers,
    maximum_trajectory_speed,
)

AGENT_COLORS = ARTICLE_COLORS
CONTACT_COLOR = COMMUNICATION_COLORS[0]
ABSENT_COLOR = "#C44E52"


def _style():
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


def _load(path):
    return read_result(path)


def _representative(data):
    maximum = max(solution["reward"] for solution in data["front"])
    options = [solution for solution in data["front"] if solution["reward"] == maximum]
    return min(options, key=lambda solution: np.mean(solution["completion_times"]))


def _state_position(trajectory, time):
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


def _sample(trajectory, count=500):
    horizon = trajectory["completion_time"]
    times = np.linspace(0.0, horizon, count)
    positions = np.asarray([_state_position(trajectory, time) for time in times])
    return times, positions


def _record(solution, pair):
    normalized = tuple(sorted(pair))
    for record in solution["communication"]["contacts"]:
        if tuple(sorted(record["agents"])) == normalized:
            return record
    raise ValueError(f"Missing contact pair {normalized}")


def _inside(time, intervals):
    return any(start - 1e-9 <= time <= end + 1e-9 for start, end in intervals)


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


def _draw_routes(ax, data, solution):
    _draw_tasks(ax, data["problem"], solution)
    sampled = []
    maximum_speed = maximum_trajectory_speed(solution["trajectories"])
    agent_count = len(solution["trajectories"])
    for agent, trajectory in enumerate(solution["trajectories"]):
        times, positions = _sample(trajectory)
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
        ax.plot([], [], color=AGENT_COLORS[agent], label=f"Agent {agent + 1}")
    start = data["problem"]["start"]
    end = data["problem"]["end"]
    ax.scatter(*start, marker="s", s=25, color="black", zorder=6)
    ax.scatter(*end, marker="*", s=42, color="black", zorder=6)
    ax.set_aspect("equal", adjustable="box")
    ax.grid(color="0.88", linewidth=0.45)
    return sampled


def _draw_contact_on_routes(ax, solution, pair=(0, 1)):
    intervals = _record(solution, pair)["raw"]
    duration = max(solution["completion_times"])
    times = np.linspace(0.0, duration, 420)
    contact_times = [time for time in times if _inside(time, intervals)]
    for agent in pair:
        positions = np.asarray(
            [_state_position(solution["trajectories"][agent], time) for time in contact_times]
        )
        if len(positions):
            ax.scatter(
                positions[:, 0],
                positions[:, 1],
                s=5,
                facecolor=CONTACT_COLOR,
                edgecolor="white",
                linewidth=0.15,
                alpha=0.75,
                zorder=4,
            )
    for start, end in intervals:
        if end - start <= 1e-8:
            continue
        for time in np.linspace(start, end, 4)[1:-1]:
            first = _state_position(solution["trajectories"][pair[0]], time)
            second = _state_position(solution["trajectories"][pair[1]], time)
            ax.plot(
                [first[0], second[0]],
                [first[1], second[1]],
                color=CONTACT_COLOR,
                alpha=0.25,
                linewidth=0.7,
                zorder=2,
            )


def plot_path(result_paths, destination):
    from scripts.saved_campaign import plot_path as generate

    return generate(result_paths, destination)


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
    return _representative(data) if solution_index is None else data["front"][solution_index]


def plot_indirect_communication(result_path, destination, solution_index=None):
    data = _load(result_path)
    solution = _front_solution(data, solution_index)
    _, start, end, first, second, relay = _indirect_interval(solution)
    instant = (start + end) / 2
    figure, (path_ax, time_ax) = plt.subplots(
        1, 2, figsize=(7.16, 2.72), gridspec_kw={"width_ratios": (1.12, 1)}
    )
    _draw_routes(path_ax, data, solution)
    positions = [
        _state_position(trajectory, instant) for trajectory in solution["trajectories"]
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
        color=ABSENT_COLOR,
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
    time_ax.axvspan(start, end, color=ABSENT_COLOR, alpha=0.13)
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
        color=ABSENT_COLOR,
        ha="center",
        va="top",
        fontsize=7,
    )
    handles = [
        Line2D([], [], color=CONTACT_COLOR, linewidth=2, label="Direct link present"),
        Line2D(
            [], [], color=ABSENT_COLOR, linestyle="--", label="External direct link absent"
        ),
    ]
    figure.legend(handles=handles, loc="lower center", ncol=2, frameon=False)
    figure.subplots_adjust(left=0.075, right=0.995, top=0.88, bottom=0.23, wspace=0.28)
    _save(figure, destination)


# E4: How does forwarding change peak information age on the same trajectories?
def plot_relay_replay(result_path, destination, solution_index=None):
    data = _load(result_path)
    solution = _front_solution(data, solution_index)
    if len(solution["trajectories"]) < 2:
        raise ValueError("A relay comparison requires at least two agents")
    bound = float(data["config"]["recurrence_bound"])
    policies = replay_policies(solution, bound if np.isfinite(bound) else None)
    gain = np.asarray(policies["direct"].pair_peaks) - np.asarray(policies["simultaneous"].pair_peaks)
    np.fill_diagonal(gain, -np.inf)
    receiver, source = np.unravel_index(np.argmax(gain), gain.shape)
    fig, (paths, intervals, ages) = plt.subplots(1, 3, figsize=(11, 3.4), constrained_layout=True)
    _draw_routes(paths, data, solution)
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
    _save(fig, destination)


def _save(figure, destination):
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(destination.with_suffix(".pdf"))
    figure.savefig(destination.with_suffix(".png"), dpi=400)
    plt.close(figure)


def main():
    parser = ArgumentParser()
    parser.add_argument("--tc-results", nargs=3)
    parser.add_argument("--indirect-result")
    parser.add_argument("--relay-result", help="Saved result for the trajectory, contacts and age figure")
    parser.add_argument("--solution-index", type=int, help="Zero-based front entry for trajectory figures")
    parser.add_argument("--output-dir", type=Path, default=Path("paper/figures"))
    arguments = parser.parse_args()
    if not any((arguments.tc_results, arguments.indirect_result, arguments.relay_result)):
        parser.error("provide --tc-results, --indirect-result or --relay-result")
    if arguments.solution_index is not None and not (arguments.indirect_result or arguments.relay_result):
        parser.error("--solution-index requires --indirect-result or --relay-result")
    _style()
    if arguments.tc_results:
        plot_path(arguments.tc_results, arguments.output_dir / "tc-contact-sweep")
    if arguments.relay_result:
        plot_relay_replay(arguments.relay_result, arguments.output_dir / "relay-replay", arguments.solution_index)
    if arguments.indirect_result:
        plot_indirect_communication(arguments.indirect_result, arguments.output_dir / "indirect-communication", arguments.solution_index)


if __name__ == "__main__":
    main()
