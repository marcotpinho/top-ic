"""Validate saved TOP-ICC and TOP-CC comparison bundles independently."""

import json
import sys
from pathlib import Path


def main() -> int:
    root = Path(sys.argv[1])
    checked = 0
    failures = []
    for path in sorted(root.rglob("result.json")):
        data = json.loads(path.read_text())
        if data.get("algorithm", "").startswith("TOPCC"):
            best = data.get("best_connected")
            for solution in data.get("solutions", []):
                if solution["budget_valid"] and solution["constant_connected"] and solution["reward"] < 0:
                    failures.append(str(path))
            checked += 1
        elif "front" in data:
            checked += 1
            for solution in data["front"]:
                if solution.get("motion_budget_valid") is False and solution.get("feasible"):
                    failures.append(str(path))
    report = {"checked_bundles": checked, "failures": failures, "valid": not failures}
    output = root / "analysis/independent-validation.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))
    return 0 if report["valid"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
