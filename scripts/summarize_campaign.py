"""Create a compact CSV from saved TOP-ICC/TOP-CC campaign bundles."""

import csv
import json
import sys
from pathlib import Path


def main() -> int:
    root = Path(sys.argv[1])
    rows = []
    for result in sorted(root.rglob("result.json")):
        info_path = result.parent / "run-info.json"
        if info_path.exists() and "topcc_revision" in json.loads(info_path.read_text()):
            continue
        data = json.loads(result.read_text())
        front = data.get("front", [])
        rows.append({
            "run": str(result.parent.relative_to(root)),
            "algorithm": "TOP-ICC",
            "status": data.get("status"),
            "elapsed_seconds": data.get("elapsed_seconds"),
            "evaluations": data.get("statistics", {}).get("evaluated"),
            "best_reward": max((item.get("reward", 0) for item in front), default=None),
            "budget_unit": data.get("problem", {}).get("budget_unit"),
        })
    external = sorted(root.rglob("run-info.json"))
    for info in external:
        info_data = json.loads(info.read_text())
        if "topcc_revision" not in info_data:
            continue
        data = json.loads((info.parent / "result.json").read_text()) if (info.parent / "result.json").exists() else info_data
        best = data.get("best_connected") or {}
        rows.append({"run": str(info.parent.relative_to(root)), "algorithm": "TOP-CC", "status": data.get("status"), "elapsed_seconds": data.get("elapsed_seconds"), "evaluations": data.get("statistics", {}).get("evaluations"), "best_reward": best.get("reward"), "budget_unit": "distance"})
    output = root / "analysis/summary.csv"
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["run", "algorithm", "status", "elapsed_seconds", "evaluations", "best_reward", "budget_unit"])
        writer.writeheader()
        writer.writerows(rows)
    (output.parent / "limitations.md").write_text("# Campaign limitations\n\nThe pilot uses available scenario probes because the Chao source files are not present in this checkout. TOP-CC and TOP-ICC native objectives differ; only matched runs should be used for search-strategy claims. The pilot has one seed per run and is descriptive.\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
