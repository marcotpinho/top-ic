import argparse
import json
import math
from pathlib import Path

from campaign_physics import audit


POLICIES = ("direct", "simultaneous", "full")


def re_evaluate(path: Path, output: Path) -> dict:
    data = json.loads(path.read_text())
    problem = data["problem"]
    config = data.get("config", {})
    tc = config.get("recurrence_bound", 0)
    if tc in ("inf", "infinity"):
        tc = math.inf
    gamma = data.get("communication_rssi_threshold")
    reports = []
    for solution_index, solution in enumerate(data.get("front", [])):
        policy_reports = {}
        for policy in POLICIES:
            report = audit(
                solution,
                problem,
                gamma,
                tc,
                allow_velocity_jumps=False,
                relay_policy=policy,
            )
            report["feasible"] = (
                report["motion_valid"]
                and report["budget_valid"]
                and report["cv"] <= 1e-7
            )
            if tc == math.inf:
                report["recurrence_bound"] = "inf"
            policy_reports[policy] = report
        reports.append(
            {
                "solution_index": solution_index,
                "source_reward": solution["reward"],
                "source_relay_policy": config.get("relay_policy", "full"),
                "policies": policy_reports,
            }
        )
    result = {
        "schema_version": 1,
        "source_result": str(path),
        "relay_policies": list(POLICIES),
        "re_evaluated_solutions": len(reports),
        "reports": reports,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description="Re-evaluate saved TOP-ICC routes under all relay policies")
    parser.add_argument("result", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    output = args.output or args.result.with_name("relay-offline.json")
    result = re_evaluate(args.result, output)
    print(json.dumps({"output": str(output), "solutions": result["re_evaluated_solutions"]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
