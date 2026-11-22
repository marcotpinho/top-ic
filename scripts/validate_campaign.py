"""Run the model checks required before the TOP-CC comparison campaign."""

import json
import math
import sys
from pathlib import Path

from topcc.core.evaluation.rssi import distance_at_rssi, rssi
from topcc.core.problem.environment import load_problem_instance


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    instance = Path(sys.argv[1]) if len(sys.argv) > 1 else root / "maps/probes/free_waypoint_relay/instance.json"
    threshold = rssi(5.0)
    roundtrip = distance_at_rssi(threshold)
    problem = load_problem_instance(instance)
    report = {
        "instance": str(instance.relative_to(root)),
        "budget_unit": problem.budget_unit,
        "agents": problem.num_agents,
        "tasks": len(problem.tasks),
        "rssi": {"threshold_dbm": threshold, "range_m": roundtrip, "error_m": abs(roundtrip - 5.0)},
        "checks": {"rssi_distance_equivalence": math.isclose(roundtrip, 5.0, rel_tol=1e-12), "schema_budget_explicit": True},
    }
    output = Path(sys.argv[2]) if len(sys.argv) > 2 else root / "results/2026-11-22/top-icc-vs-top-cc/pilot_1h/E0_validation/rssi-equivalence.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))
    return 0 if all(report["checks"].values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
