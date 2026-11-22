"""Publication figures derived from saved trajectories and independent audits."""

import math
from itertools import combinations

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from campaign_physics import state


def draw(solution, destination):
    destination.mkdir(parents=True, exist_ok=True)
    trajectories = solution["trajectories"]
    horizon = max(t["completion_time"] for t in trajectories)
    times = np.linspace(0, horizon, 500)
    positions = np.array([[state(t, time)[0] for time in times] for t in trajectories])
    speeds = np.array([[np.linalg.norm(state(t, time)[1]) for time in times] for t in trajectories])
    pair, network = [], []
    for index in range(len(times)):
        edges = sorted((np.linalg.norm(positions[a, index] - positions[b, index]), a, b) for a, b in combinations(range(len(trajectories)), 2))
        pair.append(-30 - 20 * math.log10(max(edges[-1][0], 0.1)))
        groups = [{agent} for agent in range(len(trajectories))]
        bottleneck = 0
        for distance, a, b in edges:
            if groups[a] != groups[b]:
                merged = groups[a] | groups[b]
                for agent in merged:
                    groups[agent] = merged
                bottleneck = distance
        network.append(-30 - 20 * math.log10(max(bottleneck, 0.1)))
    fig, ax = plt.subplots(figsize=(6, 4))
    for agent, values in enumerate(positions):
        ax.plot(values[:, 0], values[:, 1], label=f"Agent {agent + 1}")
    ax.set(xlabel="x (m)", ylabel="y (m)", aspect="equal")
    ax.legend()
    fig.tight_layout()
    for name in ("best-routes.png", "relay-network.pdf"):
        fig.savefig(destination / name, dpi=200)
    plt.close(fig)
    fig, ax = plt.subplots(figsize=(6, 3))
    ax.plot(times, pair, label="Worst direct pair")
    ax.plot(times, network, label="Network spanning-tree bottleneck")
    ax.set(xlabel="Time (s)", ylabel="RSSI (dBm)")
    ax.legend()
    fig.tight_layout()
    for name in ("direct-rssi-vs-network-rssi.png", "rssi-timeline.png"):
        fig.savefig(destination / name, dpi=200)
    plt.close(fig)
    fig, ax = plt.subplots(figsize=(6, 3))
    for agent, values in enumerate(speeds):
        ax.plot(times, values, label=f"Agent {agent + 1}")
    ax.set(xlabel="Time (s)", ylabel="Speed (m/s)")
    ax.legend()
    fig.tight_layout()
    fig.savefig(destination / "velocity-profiles.pdf")
    plt.close(fig)


def compare(first, second, destination, titles):
    fig, axes = plt.subplots(1, 2, figsize=(9, 4))
    for solution, ax, title in zip((first, second), axes, titles):
        for agent, trajectory in enumerate(solution["trajectories"]):
            times = np.linspace(0, trajectory["completion_time"], 400)
            positions = np.array([state(trajectory, time)[0] for time in times])
            ax.plot(positions[:, 0], positions[:, 1], label=f"Agent {agent + 1}")
        ax.set(title=title, xlabel="x (m)", ylabel="y (m)", aspect="equal")
    fig.tight_layout()
    fig.savefig(destination)
    plt.close(fig)
