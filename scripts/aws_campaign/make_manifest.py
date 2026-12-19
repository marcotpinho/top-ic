"""Generate the job manifest of an AWS Batch campaign and print its size and cost estimate.

Output (in --out-dir): manifest-000.jsonl, manifest-001.jsonl, ... (one JSON row per job, at most --max-array rows each, which
is the AWS Batch array-job limit) and summary.json. Row i of a file is the job with AWS_BATCH_JOB_ARRAY_INDEX=i.

Campaign `baselines` (default): TOP-CC native and matched (regime C0) on the first N instances of the wide29 priority order
x the R/D values, plus SISR-TOP on the same instances. Campaign `topicc` adds the TOP-ICC age-regime grid.
Prices are {PLACEHOLDER} estimates for c8g.8xlarge in us-east-2 and must be confirmed before use.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from jobspec import RECORD_MODES, job_id_for, row_sha256, validate_row  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
V_REF = 3.0
TC_RATIOS = {"C0": 0.0, "C1": 0.10, "C2": 0.25, "C3": 0.50, "Off": None}
VCPUS_PER_INSTANCE = 32
PRICE_ON_DEMAND = 1.27  # {PLACEHOLDER} USD/h c8g.8xlarge on-demand, us-east-2: confirm
PRICE_SPOT = 0.45  # {PLACEHOLDER} USD/h c8g.8xlarge spot, us-east-2: confirm (varies by AZ and time)


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def git_commit() -> str:
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()


def instance_context(path: Path) -> tuple[float, float]:
    data = json.loads(path.read_text())
    points = [data["start"], data["end"], *[task["position"] for task in data["tasks"]]]
    diameter = max(math.dist(a, b) for a in points for b in points)
    budget = sum(agent["distance_budget"] for agent in data["agents"]) / len(data["agents"])
    return diameter, budget / V_REF


def cli_has(flag: str) -> bool:
    return flag in (ROOT / "cpp/src/cli.cpp").read_text()


def build_rows(args, instance_ids: list[str]) -> list[dict]:
    rows = []
    relay_policy = ["--relay-policy", "full"] if args.campaign == "topicc" and cli_has("--relay-policy") else []
    for instance_id in instance_ids:
        relative = f"maps/chao/official/{instance_id}.json"
        path = args.maps_dir / f"{instance_id}.json"
        diameter, tref = instance_context(path)
        digest = sha256_file(path)

        def row(solver, variant, regime, rd, flags, tc=None):
            item = {
                "campaign": args.campaign_id, "commit": args.commit, "solver": solver, "variant": variant,
                "instance": relative, "instance_id": instance_id, "instance_sha256": digest, "regime": regime,
                "rd": rd, "radius": None if rd is None else rd * diameter, "recurrence_bound": tc,
                "seed": args.seed, "flags": flags, "budget_type": "wall_seconds", "budget_value": args.budget,
            }
            if solver == "topicc":
                item["record_mode"] = args.record_mode_for.get(regime, args.record_mode)
            item["job_id"] = job_id_for(item)
            item["row_sha256"] = row_sha256(item)
            validate_row(item)
            rows.append(item)

        for rd in args.rd:
            if args.campaign == "topicc":
                for regime, ratio in TC_RATIOS.items():
                    tc = "inf" if ratio is None else repr(ratio * tref)
                    row("topicc", "TOPICC-full", regime, rd, relay_policy, tc)
            row("top_cc", "TOPCC-native", "native", rd, ["--speed", repr(V_REF)])
            row("top_cc", "TOPCC-matched", "C0", rd, ["--speed", repr(V_REF), "--matched"])
        row("sisr_top", "SISR-TOP", "TOP", None, [])
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--campaign-id", required=True)
    parser.add_argument("--campaign", choices=("baselines", "topicc"), default="baselines")
    parser.add_argument("--commit", help="40-hex code commit baked into the image (default: HEAD of this checkout)")
    parser.add_argument("--maps-dir", type=Path, default=ROOT / "maps/chao/official")
    parser.add_argument("--order-file", type=Path, default=ROOT / "scripts/chao-wide-priority-order.json")
    parser.add_argument("--instance-count", type=int, default=252, help="first N of the priority order (252 = the paper's cohort)")
    parser.add_argument("--instance-ids", help="comma-separated ids; overrides the priority order")
    parser.add_argument("--rd", default="0.05,0.1,0.25,0.5", help="R/D values")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--record-mode", choices=RECORD_MODES, default="full", help="record mode of the topicc rows")
    parser.add_argument(
        "--record-mode-for", action="append", default=[], metavar="REGIME=MODE",
        help="override the record mode of the topicc rows of one regime (C0, C1, C2, C3, Off); repeatable",
    )
    parser.add_argument("--budget", type=float, default=600.0, help="search budget per job, wall seconds")
    parser.add_argument("--overhead-seconds", type=float, default=45.0, help="{PLACEHOLDER} per-job startup/teardown for the estimate")
    parser.add_argument("--max-array", type=int, default=10000, help="rows per manifest file (Batch array limit)")
    parser.add_argument("--attempts", type=int, default=3)
    parser.add_argument("--price-on-demand", type=float, default=PRICE_ON_DEMAND)
    parser.add_argument("--price-spot", type=float, default=PRICE_SPOT)
    parser.add_argument("--out-dir", type=Path)
    parser.add_argument("--dry-run", action="store_true", help="print the estimate only")
    args = parser.parse_args()

    args.commit = args.commit or git_commit()
    if len(args.commit) != 40 or any(c not in "0123456789abcdef" for c in args.commit):
        parser.error("--commit must be a full 40-hex commit")
    args.rd = [float(value) for value in args.rd.split(",")]
    overrides = {}
    for item in args.record_mode_for:
        regime, _, mode = item.partition("=")
        if regime not in TC_RATIOS or mode not in RECORD_MODES:
            parser.error(f"--record-mode-for expects REGIME=MODE with regime in {list(TC_RATIOS)} and mode in {RECORD_MODES}: {item!r}")
        overrides[regime] = mode
    args.record_mode_for = overrides
    if args.instance_ids:
        ids = args.instance_ids.split(",")
    else:
        ids = json.loads(args.order_file.read_text())["instance_order"][: args.instance_count]
        if len(ids) != args.instance_count:
            parser.error("priority order shorter than --instance-count")
    missing = [i for i in ids if not (args.maps_dir / f"{i}.json").is_file()]
    if missing:
        parser.error(f"instances missing in {args.maps_dir}: {missing[:5]}")

    rows = build_rows(args, ids)
    if len({row["job_id"] for row in rows}) != len(rows):
        raise SystemExit("duplicate job ids in manifest")
    chunks = [rows[i:i + args.max_array] for i in range(0, len(rows), args.max_array)]

    per_solver: dict[str, int] = {}
    for row in rows:
        per_solver[row["variant"]] = per_solver.get(row["variant"], 0) + 1
    vcpu_hours = len(rows) * (args.budget + args.overhead_seconds) / 3600
    instance_hours = vcpu_hours / VCPUS_PER_INSTANCE
    summary = {
        "campaign_id": args.campaign_id, "campaign": args.campaign, "commit": args.commit,
        "jobs": len(rows), "jobs_per_variant": per_solver, "instances": len(ids), "rd_values": args.rd,
        "seed": args.seed, "budget_wall_seconds": args.budget, "manifest_files": len(chunks),
        "vcpu_hours": round(vcpu_hours, 1), "instance_hours_full_packing": round(instance_hours, 1),
        "cost_usd_estimate": {
            "note": "{PLACEHOLDER} prices; full packing, no retries; confirm before use",
            "price_per_hour": {"on_demand": args.price_on_demand, "spot": args.price_spot},
            "on_demand": round(instance_hours * args.price_on_demand, 2),
            "spot": round(instance_hours * args.price_spot, 2),
            f"on_demand_worst_case_x{args.attempts}_attempts": round(instance_hours * args.price_on_demand * args.attempts, 2),
        },
    }
    print(json.dumps(summary, indent=2))
    if args.dry_run:
        return 0
    if not args.out_dir:
        parser.error("--out-dir is required unless --dry-run")
    args.out_dir.mkdir(parents=True, exist_ok=True)
    for index, chunk in enumerate(chunks):
        name = args.out_dir / f"manifest-{index:03d}.jsonl"
        name.write_text("".join(json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n" for row in chunk))
        summary.setdefault("files", []).append({"file": name.name, "rows": len(chunk), "sha256": sha256_file(name)})
    (args.out_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(f"wrote {len(chunks)} manifest file(s) to {args.out_dir}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
