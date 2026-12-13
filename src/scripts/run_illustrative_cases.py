#!/usr/bin/env python3
"""Prepare and run the two distance-budget illustrations in the manuscript."""

import argparse
import json
from pathlib import Path
import shlex
import subprocess
import sys

from chao_campaign import TC_RATIOS, V_REF
from script_paths import PROJECT_ROOT, SCRIPT_DIR, TOPICC_ROOT

# Preserve the recorded radii for the two cases at R/D = 0.25.
CASES = {
    "fig1-ten-rewards-origin": (
        "maps/probes/ten_rewards_origin/instance.json", "instance-distance90.json",
        "5.099019513592785", ("C2", "C3"),
    ),
    "fig2-agriculture": (
        "maps/scenarios/05_agriculture.json", "05_agriculture-distance.json",
        "61.213321408109366", ("C0", "C1", "C2", "C3", "Off"),
    ),
}


def distance_instance(path):
    data = json.loads(path.read_bytes())
    data["schema_version"] = 2
    data["budget_unit"] = "distance"
    for agent in data["agents"]:
        agent["distance_budget"] = agent.pop("time_budget") * V_REF
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="New directory under the selected checkout's results")
    parser.add_argument("--case", choices=tuple(CASES), action="append", help="Repeat to choose specific cases")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    output = args.output.resolve()
    results = (TOPICC_ROOT / "results").resolve()
    if not output.is_relative_to(results) or output == results:
        parser.error("--output must name a new directory below the checkout's results/")
    if output.exists():
        parser.error(f"output directory already exists: {output}")
    for case in dict.fromkeys(args.case or CASES):
        source, name, radius, regimes = CASES[case]
        converted = output / case / name
        data = distance_instance(PROJECT_ROOT / source)
        budgets = [agent["distance_budget"] for agent in data["agents"]]
        reference_time = sum(budgets) / len(budgets) / V_REF
        if not args.dry_run:
            converted.parent.mkdir(parents=True)
            converted.write_text(json.dumps(data, indent=2) + "\n")
        for regime in regimes:
            ratio = TC_RATIOS[regime]
            cap = "inf" if ratio == "inf" else str(ratio * reference_time)
            command = [
                sys.executable, str(SCRIPT_DIR / "run_experiment.py"),
                "--output-dir", str(output / case / (regime + "-600s")), "--",
                "--instance", str(converted), "--seed", "42", "--max-seconds", "600",
                "--max-evaluations", "1000000000", "--max-iterations", "1000000000",
                "--evaluation-workers", "1", "--comm-range", radius, "--recurrence-bound", cap,
                "--relay-policy", "full", "--objective-mode", "reward_time",
            ]
            print(shlex.join(command), flush=True)
            if not args.dry_run:
                subprocess.run(command, cwd=TOPICC_ROOT, check=True)


if __name__ == "__main__":
    main()
