"""Count individually reachable rewarded tasks on each paired SISR instance."""

import csv
import json
import math
import statistics
from pathlib import Path


from analysis_paths import SNAPSHOT, instance_file, output_directory

here = output_directory('sisr-losses')
with (SNAPSHOT / "manifest.json").open() as stream:
    jobs = {job["job_id"]: job for job in json.load(stream)["jobs"]}

groups = {"loss": [], "tie": [], "win": []}
with (here / "paired_results.csv").open() as source, (here / "reachable_tasks.csv").open("w", newline="") as dest:
    writer = csv.writer(dest)
    writer.writerow(["instance", "reward_comparison", "reachable_rewarded_tasks"])
    for row in csv.DictReader(source):
        with instance_file(jobs[row["sisr_job"]]["instance"]).open() as stream:
            instance = json.load(stream)
        budgets = {agent["distance_budget"] for agent in instance["agents"]}
        assert len(budgets) == 1
        budget = budgets.pop()
        count = sum(
            1 for task in instance["tasks"]
            if task["reward"] > 0
            and math.dist(instance["start"], task["position"])
            + math.dist(task["position"], instance["end"]) <= budget + 1e-9
        )
        difference = float(row["off_reward"]) - float(row["sisr_reward"])
        group = "tie" if difference == 0 else ("loss" if difference < 0 else "win")
        groups[group].append(count)
        writer.writerow([row["instance"], group, count])

for group, counts in groups.items():
    if counts:
        print(group, len(counts), statistics.median(counts))
