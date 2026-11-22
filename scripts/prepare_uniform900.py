"""Freeze the expanded Chao campaign with identical optimization time caps."""

import hashlib
import json
import math
import shutil
import subprocess
from pathlib import Path
from zipfile import ZipFile

from campaign_registered import ROOT, CC, PY, command, save
from prepare_chao import read_map

BASE = ROOT / "results/2026-11-22/top-icc-vs-top-cc/registered"
OUT = BASE / "uniform-900s"
SELECTION = {5: ("p5.2.g", "p5.3.k", "p5.4.o", "p5.2.t"), 6: ("p6.2.g", "p6.3.k", "p6.4.n"), 7: ("p7.2.g", "p7.3.k", "p7.4.o")}
METHODS = ("TOPICC-full", "TOPCC-native", "TOPICC-route-only", "TOPCC-matched")


def make_job(instance, label, method, seed, reason):
    data = json.loads(instance.read_text())
    points = [data["start"], data["end"], *[task["position"] for task in data["tasks"]]]
    radius = max(math.dist(a, b) for a in points for b in points) / 4
    output = OUT / "variants" / method / label / f"seed-{seed}"
    return {"phase": "uniform_900s", "experiment": "cross_variant", "label": label, "method": method, "seed": seed, "seconds": 900, "instance": str(instance), "instance_sha256": hashlib.sha256(instance.read_bytes()).hexdigest(), "radius": radius, "reason": reason, "output": str(output), "command": command(method, instance, seed, 900, output, radius, common=method == "TOPICC-route-only")}


def main():
    if (OUT / "campaign-manifest.json").exists():
        raise RuntimeError("Campaign already prepared; do not overwrite its frozen manifest")
    provenance, jobs = [], []
    for group, names in SELECTION.items():
        archive = ROOT / f"benchmarks/chao/official/ChaoTOP{group}.zip"
        archive.parent.mkdir(parents=True, exist_ok=True)
        if not archive.exists():
            subprocess.run(["curl", "-fLsS", "--max-time", "60", f"https://www.mech.kuleuven.be/en/mim/op/instances/ChaoTOP{group}", "-o", str(archive)], check=True)
        with ZipFile(archive) as package:
            for name in names:
                member = next(path for path in package.namelist() if Path(path).name == name + ".txt")
                source = ROOT / f"benchmarks/chao/official/set{group}/{name}.txt"
                source.parent.mkdir(parents=True, exist_ok=True)
                source.write_bytes(package.read(member))
                _, agents, budget, start, end, tasks = read_map(source)
                minimum = min(math.dist(start[:2], task[:2]) + math.dist(task[:2], end[:2]) for task in tasks)
                if minimum > budget:
                    raise ValueError(f"Nontrivially infeasible geometry: {name}")
                instance = ROOT / f"maps/chao/{name}.json"
                subprocess.run([PY, "scripts/prepare_chao.py", str(source), str(instance)], cwd=ROOT, check=True)
                provenance.append({"name": name, "set": group, "tasks": len(tasks), "agents": agents, "budget": budget, "source_url": f"https://www.mech.kuleuven.be/en/mim/op/instances/ChaoTOP{group}", "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(), "instance_sha256": hashlib.sha256(instance.read_bytes()).hexdigest(), "instance": str(instance)})
                jobs.extend(make_job(instance, name, method, seed, "new_problem_set") for seed in (19, 31, 53) for method in METHODS)
    replacements = [make_job(ROOT / f"maps/chao/official-{label}.json", label, method, 19, "replace_deleted_600s_run") for label in ("C2", "C3") for method in ("TOPICC-full", "TOPCC-native")]
    references = [{"label": label, "method": method, "seed": seed, "seconds": 900, "output": str(BASE / "matched-rerun-v2/final_5h/E3_matched" / label / method / f"seed-{seed}")} for label in ("C2", "C3") for seed in (19, 31, 53) for method in ("TOPICC-route-only", "TOPCC-matched")]
    manifest = {"status": "prepared", "seconds_per_run": 900, "max_concurrency_total": 4, "seeds_new_instances": [19, 31, 53], "variants": METHODS, "main_comparison": ["TOPICC-full", "TOPCC-matched"], "selection": "ten verified instances from Chao sets 5,6,7, chosen before solver outcomes", "icc_revision": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(), "cc_revision": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=CC, text=True).strip(), "runs": replacements + jobs, "reused_corrected_900s_runs": references, "replaces_600s_count": len(replacements), "new_runs_count": len(jobs), "new_optimization_budget_seconds": 900 * (len(jobs) + len(replacements)), "provenance": provenance, "note": "Same physical inputs and 900s cap; each variant retains its own optimization objectives. Only common independently validated metrics enter cross-variant comparisons."}
    save(OUT / "campaign-manifest.json", manifest)
    save(OUT / "dataset-provenance.json", provenance)
    import re

    template = (ROOT / "docs/templates/README.md").read_text()
    template = re.sub(r"\{[A-Z_]+\}", "see campaign-manifest.json", template)
    (OUT / "README.md").write_text(template + "\nExecution: `caffeinate -i .venv/bin/python scripts/run_uniform900.py`\n\nEach variant owns its own result folders; summaries do not replace raw solutions.\n")
    print(json.dumps({"replacements": len(replacements), "new_runs": len(jobs), "instance_count": len(provenance)}, indent=2))


if __name__ == "__main__":
    main()
