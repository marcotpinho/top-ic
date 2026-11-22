"""Freeze official data provenance and controlled derived probe inputs."""

import hashlib
import json
import math
from pathlib import Path

from campaign_registered import OUT, ROOT, save


def main():
    import re

    OUT.mkdir(parents=True, exist_ok=True)
    template = (ROOT / "docs/templates/README.md").read_text()
    template = template.replace("{MAP_NAME}", "Official Chao controlled campaign").replace("{RUN_LABEL}", "Registered six-hour protocol")
    template = re.sub(r"\{[A-Z_]+\}", "see campaign-manifest.json and execution-ledger.json", template)
    (OUT / "README.md").write_text(template + "\nPreparation: `.venv/bin/python scripts/campaign_prepare.py`\n\nExecute: `caffeinate -i .venv/bin/python scripts/campaign_registered.py`\n\nThe supervisor executes the exploratory pilot before selecting and launching the registered final schedule. Earlier unregistered results are excluded.\n")
    records = []
    for label in ("C1", "C2", "C3"):
        path = ROOT / f"maps/chao/official-{label}.json"
        data = json.loads(path.read_text())
        source = ROOT / data["source_metadata"]["source_file"]
        records.append({"label": label, "file": str(path.relative_to(ROOT)), "sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "source": str(source.relative_to(ROOT)), "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(), "agents": len(data["agents"]), "vertices": len(data["tasks"]) + 2, "budget": data["agents"][0]["distance_budget"]})
    save(OUT / "dataset-provenance.json", {"source_url": "https://www.mech.kuleuven.be/en/mim/op/instances/ChaoTOP4", "format_url": "https://www.mech.kuleuven.be/en/mim/op/instances/TOPformat", "archive_sha256": hashlib.sha256((ROOT / "benchmarks/chao/official/ChaoTOP4.zip").read_bytes()).hexdigest(), "distance": "Euclidean float64, no rounding; one coordinate unit = one metre", "selection": "same 100-vertex geometry: C1 original two-agent largest budget t; C2 original three-agent median k; C3 original three-agent smallest budget admitting the direct path and one task (b). Infeasible candidate a preserved in registered-preflight-infeasible-C3; selection uses geometry, not rewards found by solvers.", "records": records, "legacy_note": "Earlier maps 1.txt-5.txt have inconsistent declared counts and are unverified local probes, excluded from confirmation."})
    import csv

    with (OUT / "dataset-provenance.csv").open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(records[0]))
        writer.writeheader()
        writer.writerows(records)
    data = json.loads((ROOT / "maps/probes/ten_rewards_far_relay/instance.json").read_text())
    points = [data["start"], data["end"], *[task["position"] for task in data["tasks"]]]
    diameter = max(math.dist(a, b) for a in points for b in points)
    data.update(schema_version=2, budget_unit="distance", name="derived-kinematic-probe")
    for agent in data["agents"]:
        agent.pop("time_budget", None)
        agent["distance_budget"] = diameter * 2
    data["derivation"] = "Task coordinates/rewards retained; new geometric budget = 2*diameter; not a conversion of temporal budget"
    save(OUT / "inputs/kinematic-probe.json", data)
    data = {"schema_version": 2, "budget_unit": "distance", "name": "controlled-three-corridor-relay", "start": [0, 0], "end": [24, 0], "tasks": [], "agents": [{"distance_budget": 60, "velocity_axis_limit": [3, 3], "acceleration_axis_limit": [1.5, 1.5], "initial_velocity": [0, 0]} for _ in range(3)], "derivation": "Deterministic controlled three-agent probe; not a Chao instance"}
    for corridor in range(3):
        for index in range(6):
            data["tasks"].append({"id": f"relay-{corridor}-{index}", "position": [3 + index * 3.5 + 0.4 * math.sin(index + corridor), (corridor - 1) * 5 + math.sin(index * 1.3 + corridor)], "reward": 1 + ((index + corridor * 2) % 5)})
    save(OUT / "inputs/relay-three.json", data)
    print(json.dumps(records, indent=2))


if __name__ == "__main__":
    main()
