"""Complete the twelve-instance, four-variant, three-seed experiment grid."""

import json

from prepare_uniform900 import OUT, ROOT, METHODS, make_job, save


def main():
    path = OUT / "campaign-manifest.json"
    manifest = json.loads(path.read_text())
    jobs = manifest["runs"]
    known = {(row["label"], row["method"], row["seed"]) for row in jobs + manifest["reused_corrected_900s_runs"]}
    labels = ["C2", "C3", *[row["name"] for row in manifest["provenance"]]]
    added = []
    for label in labels:
        instance = ROOT / f"maps/chao/official-{label}.json" if label in ("C2", "C3") else ROOT / f"maps/chao/{label}.json"
        for method in METHODS:
            for seed in (19, 31, 53):
                if (label, method, seed) not in known:
                    row = make_job(instance, label, method, seed, "complete_common_seed_grid")
                    jobs.append(row)
                    added.append(row)
                    known.add((label, method, seed))
    expected = {(label, method, seed) for label in labels for method in METHODS for seed in (19, 31, 53)}
    if known != expected or len(known) != 144:
        raise RuntimeError("Experiment grid is not exactly 12*4*3")
    manifest.update(status="prepared", runs=jobs, max_concurrency_total=10, memory_adaptive=True, seeds_all_instances=[19, 31, 53], total_required_runs=144, scheduled_here=len(jobs), referenced_runs=len(manifest["reused_corrected_900s_runs"]), new_optimization_budget_seconds=sum(row["seconds"] for row in jobs), problem_aliases={"C2": "p4.3.k", "C3": "p4.3.b"})
    save(path, manifest)
    print(json.dumps({"total": len(known), "already_referenced": 12, "queued_here": len(jobs), "added_missing": len(added)}, indent=2))


if __name__ == "__main__":
    main()
