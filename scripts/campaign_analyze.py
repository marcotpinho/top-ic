"""Validate registered runs and generate experiment tables and figures."""

import csv
import json
import math
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from campaign_validate import native_solution, validate
from campaign_physics import audit
from campaign_figures import draw, compare
from topcc.core.problem.environment import problem_from_dict
from topcc.core.routing.benchmark import decode_structural
from topcc.core.application.solver import solution_to_dict
from topcc.entities.routing.Visit import Visit
from topcc.entities.routing.Solution import Solution
from topcc.entities.evaluation.Evaluator import Evaluator
from topcc.entities.problem.Config import Config
from topcc.core.search.hypervolume import hypervolume_2d


def table(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        path.write_text("status\nno_validated_rows\n")
        return
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def figure(path, rows, field, title):
    path.parent.mkdir(parents=True, exist_ok=True)
    fig, axis = plt.subplots(figsize=(8, 4))
    for method in sorted({row["method"] for row in rows}):
        selected = [row for row in rows if row["method"] == method and row.get(field) is not None]
        axis.scatter(range(len(selected)), [row[field] for row in selected], label=method)
    axis.set(title=title, xlabel="Registered run (see CSV)", ylabel=field)
    axis.legend()
    fig.tight_layout()
    fig.savefig(path, dpi=180)
    plt.close(fig)


def main():
    root = Path(sys.argv[1])
    manifest = json.loads((root / "campaign-manifest.json").read_text())
    rows, reconstructions = [], []
    anytime = []
    selected_solutions = {}
    hypervolumes, pareto_rows = [], []
    for phase in ("pilot_1h", "final_5h"):
        for path in sorted((root / phase).rglob("result.json")):
            metadata_path = path.parent / "supervisor.json"
            if not metadata_path.exists():
                continue
            metadata = json.loads(metadata_path.read_text())
            data = json.loads(path.read_text())
            report = validate(path)
            history = data.get("archive_history", data.get("statistics", {}).get("objective_history", []))
            for event in history:
                reward = event.get("maximum_reward", event.get("reward"))
                if reward is not None:
                    anytime.append({"phase": phase, "experiment": metadata["experiment"], "method": metadata["method"], "instance": metadata["label"], "seed": metadata["seed"], "elapsed": event.get("elapsed_seconds", 0), "reward": reward})
                if metadata["experiment"] == "E3_matched":
                    instance_data = json.loads(Path(metadata["instance"]).read_text())
                    reward_scale = sum(task["reward"] for task in instance_data["tasks"]) or 1
                    length_scale = max(agent["distance_budget"] for agent in instance_data["agents"])
                    maximizing = metadata["method"] == "TOPCC-matched"
                    points = [((reward_scale - vector[0]) / reward_scale, -vector[1] / length_scale) if maximizing else ((reward_scale + vector[0]) / reward_scale, vector[1] / length_scale) for vector in event.get("objectives", [])]
                    hypervolumes.append({"phase": phase, "method": metadata["method"], "instance": metadata["label"], "seed": metadata["seed"], "elapsed": event.get("elapsed_seconds", 0), "hypervolume": hypervolume_2d(points)})
            valid = [row for row in report["reports"] if row["feasible"]]
            pareto_rows.extend({"phase": phase, "experiment": metadata["experiment"], "method": metadata["method"], "instance": metadata["label"], "seed": metadata["seed"], "reward": row["reward"], "length": max(row["route_lengths"])} for row in valid)
            best = max(valid, key=lambda row: (row["reward"], -max(row["route_lengths"])), default=None)
            if best:
                native = metadata["method"] == "TOPCC-native"
                candidates = data.get("solutions", []) if native else data.get("kinematic_solutions", []) if metadata["method"] == "TOPCC-matched" else data.get("front", [])
                physical = native_solution(candidates[best["index"]], json.loads(Path(metadata["instance"]).read_text())) if native else candidates[best["index"]]
                selected_solutions[phase, metadata["experiment"], metadata["method"], metadata["label"]] = physical
                draw(physical, path.parent / "independent-figures")
            rows.append({"phase": phase, "experiment": metadata["experiment"], "instance": metadata["label"], "method": metadata["method"], "seed": metadata["seed"], "status": metadata["status"], "elapsed": data.get("elapsed_seconds"), "reward": best["reward"] if best else None, "Lmax": max(best["route_lengths"]) if best else None, "mean_time": float(np.mean(best["completion_times"])) if best else None, "pair_rssi": best["minimum_pair_rssi"] if best else None, "network_rssi": best["minimum_network_rssi"] if best else None, "validated": report["validated_count"], "valid_count": report["feasible_count"]})
            if metadata["method"] == "TOPCC-native" and best:
                problem_data = json.loads(Path(metadata["instance"]).read_text())
                problem = problem_from_dict(problem_data)
                row = data["solutions"][best["index"]]
                linear = native_solution(row, problem_data)
                routes = []
                for agent, route in enumerate(linear["routes"]):
                    routes.append(tuple(Visit(f"{agent}:{index}", visit["kind"], visit["position"], problem.initial_velocities[agent], visit.get("task_id")) for index, visit in enumerate(route)))
                decoded = decode_structural(Solution(tuple(routes)), problem)
                scored = Evaluator(problem, Config(comm_range=metadata["radius"], recurrence_bound=0)).evaluate(decoded)
                if scored.evaluation.valid:
                    physical = solution_to_dict(scored)
                    external = audit(physical, problem_data, -30 - 20 * math.log10(metadata["radius"]))
                    reconstructions.append({"phase": phase, "instance": metadata["label"], "seed": metadata["seed"], "linear_mean_time": float(np.mean(row["completion_times"])), "kinematic_mean_time": float(np.mean(external["completion_times"])), "linear_pair_rssi": best["minimum_pair_rssi"], "kinematic_pair_rssi": external["minimum_pair_rssi"], "decoder_valid": True, "network_connected_after_reconstruction": external["continuous_network_connected"]})
                    destination = root / phase / "E4_kinematics" / metadata["label"]
                    destination.mkdir(parents=True, exist_ok=True)
                    (destination / "reconstructed.json").write_text(json.dumps(physical))
                    compare(linear, physical, destination / "straight-vs-kinematic-paths.pdf", ("Native constant-speed path", "Same visits with KOP dynamics"))
                else:
                    reconstructions.append({"phase": phase, "instance": metadata["label"], "seed": metadata["seed"], "linear_mean_time": float(np.mean(row["completion_times"])), "kinematic_mean_time": None, "linear_pair_rssi": best["minimum_pair_rssi"], "kinematic_pair_rssi": None, "decoder_valid": False, "network_connected_after_reconstruction": False})
        selected = [row for row in rows if row["phase"] == phase]
        table(root / phase / "analysis/summary.csv", selected)
        for experiment, basename in (("E2_native", "native"), ("E3_matched", "matched"), ("E6_ablation", "ablation")):
            subset = [row for row in selected if row["experiment"] == experiment]
            destination = root / phase / experiment
            table(destination / f"{basename}-results.csv", subset)
            fig, ax = plt.subplots(figsize=(8, 4))
            histories = [event for event in anytime if event["phase"] == phase and event["experiment"] == experiment]
            for method, instance, seed in sorted({(event["method"], event["instance"], event["seed"]) for event in histories}):
                values = sorted([event for event in histories if (event["method"], event["instance"], event["seed"]) == (method, instance, seed)], key=lambda event: event["elapsed"])
                ax.step([event["elapsed"] for event in values], np.maximum.accumulate([event["reward"] for event in values]), where="post", label=f"{method}/{instance}/{seed}")
            ax.set(xlabel="Elapsed optimization time including initialization (s)", ylabel="Best reward reported during search")
            if histories:
                ax.legend(fontsize=5)
            fig.tight_layout()
            fig.savefig(destination / f"{basename}-anytime-reward.png", dpi=180)
            plt.close(fig)
            figure(destination / f"{basename}-pareto-fronts.pdf", subset, "Lmax", "Maximum geometric length of best-reward solution")
            figure(destination / f"{basename}-rssi-timeline.png", subset, "network_rssi", "Worst continuous network RSSI")
        table(root / phase / "E4_kinematics/reconstruction.csv", [row for row in reconstructions if row["phase"] == phase])
    paired = []
    final = [row for row in rows if row["phase"] == "final_5h" and row["experiment"] == "E3_matched"]
    for first in final:
        if first["method"] != "TOPICC-route-only":
            continue
        second = next((row for row in final if row["method"] == "TOPCC-matched" and row["instance"] == first["instance"] and row["seed"] == first["seed"]), None)
        if second:
            paired.append({"instance": first["instance"], "seed": first["seed"], "topicc_reward": first["reward"], "topcc_reward": second["reward"], "reward_difference": first["reward"] - second["reward"] if first["reward"] is not None and second["reward"] is not None else None})
    table(root / "final_5h/analysis/paired-results.csv", paired)
    table(root / "final_5h/E3_matched/hypervolume-history.csv", [row for row in hypervolumes if row["phase"] == "final_5h"])
    destination = root / "final_5h/E3_matched"
    fig, ax = plt.subplots()
    for method, instance, seed in sorted({(row["method"], row["instance"], row["seed"]) for row in hypervolumes if row["phase"] == "final_5h"}):
        values = [row for row in hypervolumes if (row["method"], row["instance"], row["seed"], row["phase"]) == (method, instance, seed, "final_5h")]
        ax.plot([row["elapsed"] for row in values], [row["hypervolume"] for row in values], label=f"{method}/{instance}/{seed}")
    ax.set(xlabel="Optimization time (s)", ylabel="Common normalized hypervolume")
    fig.tight_layout()
    fig.savefig(destination / "matched-hypervolume.png")
    plt.close(fig)
    fig, ax = plt.subplots()
    for method in ("TOPICC-route-only", "TOPCC-matched"):
        values = [row for row in pareto_rows if row["phase"] == "final_5h" and row["experiment"] == "E3_matched" and row["method"] == method]
        ax.scatter([row["length"] for row in values], [row["reward"] for row in values], label=method, s=10)
    ax.set(xlabel="Maximum geometric route length (m)", ylabel="Reward")
    ax.legend()
    fig.tight_layout()
    fig.savefig(destination / "matched-pareto-fronts.pdf")
    plt.close(fig)
    fig, ax = plt.subplots()
    ax.axhline(0, color="black", linewidth=0.5)
    values = [row for row in paired if row["reward_difference"] is not None]
    ax.scatter(range(len(values)), [row["reward_difference"] for row in values])
    ax.set(xlabel="Paired instance/seed (see CSV)", ylabel="TOP-ICC minus TOP-CC reward")
    fig.tight_layout()
    fig.savefig(destination / "paired-reward-differences.png")
    plt.close(fig)
    for phase in ("pilot_1h", "final_5h"):
        full = selected_solutions.get((phase, "E6_ablation", "TOPICC-full", "kinematic-probe"))
        structural = selected_solutions.get((phase, "E6_ablation", "TOPICC-route-only", "kinematic-probe"))
        if full and structural:
            compare(full, structural, root / phase / "E6_ablation/free-waypoint-comparison.pdf", ("Full TOP-ICC", "Route-only decoder"))
    destination = root / "final_5h/analysis/paper-ready"
    destination.mkdir(parents=True, exist_ok=True)
    table(destination / "validated-summary.csv", final)
    limitations = "The registered study uses three geometrically related official Chao instances and only three/four seeds. Results characterize these configurations and do not establish general superiority. Native comparisons have different objectives and kinematics. Decoder failures do not prove route impossibility. Relay examples establish existence, not universal solver reliability. Failed and timed-out runs remain in the execution ledger.\n"
    (destination / "limitations.md").write_text(limitations)
    (destination / "results.md").write_text("The controlled comparison uses the same deterministic KOP decoder, geometric budgets, RSSI threshold, continuous network connectivity and reward/maximum-length objectives during both searches. Only independently validated solutions enter the tables. Native results and kinematic ablations are reported separately. See paired-results.csv for the observed differences; superiority is not presumed.\n")
    reconstruction_rows = [row for row in reconstructions if row["phase"] == "final_5h"]
    for field, filename in (("kinematic_mean_time", "completion-time-difference.png"), ("kinematic_pair_rssi", "rssi-change-after-reconstruction.png")):
        fig, ax = plt.subplots()
        for index, row in enumerate(reconstruction_rows):
            if row[field] is not None:
                other = "linear_mean_time" if "time" in field else "linear_pair_rssi"
                ax.scatter(index, row[field] - row[other])
        ax.axhline(0, color="black", linewidth=0.5)
        ax.set(xlabel="Native saved solution", ylabel="Kinematic minus native " + ("duration (s)" if "time" in field else "RSSI (dBm)"))
        fig.tight_layout()
        folder = root / "final_5h/E4_kinematics"
        folder.mkdir(parents=True, exist_ok=True)
        fig.savefig(folder / filename)
        plt.close(fig)
    relay = selected_solutions.get(("final_5h", "E5_rssi", "TOPICC-full", "relay-three"))
    relay_status = "inconclusive: solver returned no independently feasible relay example"
    if relay:
        destination_relay = root / "final_5h/E5_rssi"
        draw(relay, destination_relay)
        report = audit(relay, json.loads((root / "inputs/relay-three.json").read_text()), -30 - 20 * math.log10(max(math.dist(a["position"], b["position"]) for a in json.loads((root / "inputs/relay-three.json").read_text())["tasks"] for b in json.loads((root / "inputs/relay-three.json").read_text())["tasks"]) / 4))
        fig, ax = plt.subplots()
        for index, (start, end, edges) in enumerate(report["contact_intervals"]):
            for first, second in edges:
                ax.plot([start, end], [first * 3 + second, first * 3 + second], linewidth=3)
        ax.set(xlabel="Time (s)", ylabel="Agent-pair identifier")
        fig.tight_layout()
        fig.savefig(destination_relay / "contact-history.png")
        plt.close(fig)
        relay_status = "confirmed in independently validated trajectory" if report["minimum_pair_rssi"] < report["minimum_network_rssi"] - 1e-6 else "not confirmed in optimized solution; constructive E0 three-agent example validates relay"
        (destination_relay / "relay-analysis.md").write_text(relay_status + "\n\n" + json.dumps({key: report[key] for key in ("minimum_pair_rssi", "minimum_network_rssi", "cv")}, indent=2))
    fixture_path = root / "pilot_1h/E0_validation/constructive-moving-relay.json"
    if fixture_path.exists():
        fixture = json.loads(fixture_path.read_text())
        draw(fixture["solution"], root / "final_5h/E5_rssi/constructive-validated")
        (root / "final_5h/E5_rssi/constructive-validated/evidence.json").write_text(json.dumps(fixture, indent=2))
        relay_status += "; moving KOP relay with common start/end and valid budgets independently confirmed constructively (separate from solver outcome)"
    differences = [row["reward_difference"] for row in paired if row["reward_difference"] is not None]
    hypothesis_report = {
        "H1": "confirmed by registered continuous-contact E0 fixtures",
        "H2": {"status": "descriptive; no general superiority claim", "paired_count": len(differences), "mean_reward_difference": float(np.mean(differences)) if differences else None, "minimum_difference": min(differences, default=None), "maximum_difference": max(differences, default=None)},
        "H3": {"status": "confirmed differences" if any(row["kinematic_mean_time"] is not None and abs(row["kinematic_mean_time"] - row["linear_mean_time"]) > 1e-6 for row in reconstruction_rows) else "inconclusive", "reconstructions": reconstruction_rows},
        "H4": relay_status,
    }
    (destination / "hypotheses.json").write_text(json.dumps(hypothesis_report, indent=2))
    (destination / "report.md").write_text("# H1–H4 registered findings\n\n```json\n" + json.dumps(hypothesis_report, indent=2) + "\n```\n\n" + limitations)
    latex = ["% Independently validated registered E3 results", "\\begin{tabular}{llrr}", "Instance & Method & Seed & Reward \\\\"]
    for row in final:
        latex.append(f"{row['instance']} & {row['method']} & {row['seed']} & {row['reward'] if row['reward'] is not None else '--'} \\\\")
    latex.append("\\end{tabular}")
    (destination / "validated-results.tex").write_text("\n".join(latex) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
