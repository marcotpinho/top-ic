"""Reward, duration and geometric-distance projections of validated archives."""

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
from matplotlib import pyplot as plt
from matplotlib.cm import ScalarMappable
from matplotlib.colors import Normalize
from matplotlib.lines import Line2D


def plot_reward_time_distance(rows, destination):
    methods = ("TOPICC-full", "TOPCC-matched", "TOPCC-native", "TOPICC-route-only")
    markers = dict(zip(methods, ("o", "^", "D", "s")))
    instances = sorted({row["instance"] for row in rows})
    plt.rcParams.update({"pdf.fonttype": 42, "ps.fonttype": 42})
    figure, axes = plt.subplots(4, 3, figsize=(11.4, 10.8), facecolor="white")
    norm = Normalize(0, 1)
    for axis, instance in zip(axes.flat, instances):
        subset = [row for row in rows if row["instance"] == instance]
        for method in methods:
            selected = [row for row in subset if row["method"] == method]
            if selected:
                axis.scatter([row["mean_time_s"] for row in selected], [row["reward"] for row in selected], c=[row["distance_fraction"] for row in selected], norm=norm, cmap="viridis", marker=markers[method], s=18, alpha=0.75, edgecolors="0.25", linewidths=0.25)
        axis.set_title(instance, fontsize=14, pad=5)
        low_time = min(row["mean_time_s"] for row in subset)
        high_time = max(row["mean_time_s"] for row in subset)
        margin = max(0.1, (high_time - low_time) * 0.06)
        axis.set_xlim(max(0, low_time - margin), high_time + margin)
        axis.set_ylim(0, max(row["reward"] for row in subset) * 1.08)
        axis.tick_params(labelsize=11)
        axis.grid(alpha=0.2)
    figure.subplots_adjust(left=0.08, right=0.89, bottom=0.115, top=0.965, hspace=0.4, wspace=0.32)
    figure.supxlabel("Mean completion time (s; minimize)", x=0.48, y=0.065, fontsize=15)
    figure.supylabel("Team reward (maximize)", x=0.01, fontsize=15)
    colorbar = figure.colorbar(ScalarMappable(norm=norm, cmap="viridis"), cax=figure.add_axes((0.915, 0.19, 0.018, 0.67)))
    colorbar.set_label(r"Geometric distance $L_{\max}/B^L$", fontsize=13, labelpad=9)
    colorbar.ax.tick_params(labelsize=11)
    handles = [Line2D([], [], marker=markers[method], linestyle="none", color="0.5", markeredgecolor="0.25", markersize=7, label=method) for method in methods]
    figure.legend(handles=handles, loc="lower center", bbox_to_anchor=(0.49, 0.015), ncol=4, frameon=False, fontsize=12, columnspacing=1.1)
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    for suffix in ("pdf", "png"):
        figure.savefig(destination.with_suffix("." + suffix), dpi=300, bbox_inches="tight", pad_inches=0.04)
    plt.close(figure)
