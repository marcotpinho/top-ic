#!/usr/bin/env python3
"""Recompute manuscript tables from saved, independently validated campaign results."""

import argparse
import os
from pathlib import Path
import subprocess
import sys

from script_paths import PROJECT_ROOT, SCRIPT_DIR

ANALYSIS = {
    "audit": ("audit_frozen_cohort", "audit_paired_rewards"),
    "reward-length": ("extract_reward_and_route_length", "summarize_reward_and_route_length"),
    "deadline-coverage": ("analyze_deadline_reward_and_coverage", "analyze_paired_deadline_gains"),
    "planning-filter": ("compare_direct_planning_with_route_filtering",),
    "sisr": ("compare_off_with_sisr_top", "count_reachable_tasks"),
    "topcc": ("compare_continuous_connectivity_baselines", "compare_topcc_checkpoints"),
    "relay": ("analyze_relay_on_saved_routes",),
    "free-waypoints": ("replay_free_waypoint_removal", "summarize_free_waypoint_removal"),
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path, default=PROJECT_ROOT / "results/analysis/paper-refresh-20261212")
    parser.add_argument("--checkout", type=Path, default=(PROJECT_ROOT / "results/rerun-20261205").resolve().parent,
                        help="Archived TOP-ICC solver checkout and historical raw data")
    parser.add_argument("--output", type=Path, required=True, help="New analysis destination")
    parser.add_argument("--analyses", choices=tuple(ANALYSIS), nargs="+", default=list(ANALYSIS))
    args = parser.parse_args()
    snapshot, output = args.snapshot.resolve(), args.output.resolve()
    required = ("manifest.json", "ledger.json", "validated_jobs.json", "inventory.csv")
    missing = [name for name in required if not (snapshot / name).is_file()]
    if missing:
        parser.error(f"missing snapshot inputs in {snapshot}: {', '.join(missing)}")
    if output.is_relative_to(snapshot):
        parser.error("choose an output directory outside the frozen snapshot")
    output.mkdir(parents=True)
    env = os.environ.copy()
    env.update(
        TOPICC_PAPER_SNAPSHOT=str(snapshot),
        TOPICC_PAPER_CHECKOUT=str(args.checkout.resolve()),
        TOPICC_PAPER_ANALYSIS_OUTPUT=str(output),
    )
    for name in dict.fromkeys(args.analyses):
        for script in ANALYSIS[name]:
            subprocess.run(
                [sys.executable, str(SCRIPT_DIR / "paper_analysis" / f"{script}.py")],
                cwd=PROJECT_ROOT, env=env, check=True,
            )


if __name__ == "__main__":
    main()
