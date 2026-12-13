"""Build the fresh 387-instance, four-radius campaign manifest."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
from collections import Counter
import subprocess
import sys
from pathlib import Path

from script_paths import PROJECT_ROOT, SCRIPT_DIR as SCRIPTS, TOPICC_ROOT as ROOT
MANIFEST_DIR = ROOT / "results/manifests/pre-rerun-20261205"
MANIFEST_PATH = PROJECT_ROOT / "results/manifests/paper-reproduction/chao-wide-29-grid.json"
ORDER_PATH = Path(__file__).with_name("chao-wide-priority-order.json")
OUTPUT_NAMESPACE = "pre-rerun-20261205"
CAMPAIGN_ID = "pre-rerun-20261205-wide29-v1"
ALPHAS = (0.05, 0.10, 0.25, 0.50)
SEED = 42
SECONDS = 600
REGIMES = ("C0", "C1", "C2", "C3", "Off")

if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import chao_campaign as campaign  # noqa: E402
import chao_campaign_jobs as job_runner  # noqa: E402

if Path(campaign.__file__).resolve().parent != SCRIPTS.resolve() or Path(job_runner.__file__).resolve().parent != SCRIPTS.resolve():
    raise RuntimeError("campaign modules did not load from the execution worktree")


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def current_revision(root: Path) -> str:
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()


def clean_tracked_tree(root: Path) -> None:
    changes = subprocess.check_output(
        ["git", "status", "--porcelain", "--untracked-files=no"], cwd=root, text=True
    ).strip()
    if changes:
        raise ValueError("refusing to assign run identity from a dirty tracked checkout")


def topcc_range_validator(radius: float, topcc_root: Path) -> list[str]:
    code = (
        "import importlib.util,json,math,sys; from pathlib import Path; "
        f"src=Path({str((ROOT / 'src').resolve())!r}); "
        "spec=importlib.util.spec_from_file_location('topcc',src/'__init__.py',submodule_search_locations=[str(src)]); "
        "module=importlib.util.module_from_spec(spec); sys.modules['topcc']=module; spec.loader.exec_module(module); "
        f"sys.path.insert(0,{str(SCRIPTS.resolve())!r}); "
        "from campaign_validate import validate; "
        "p=Path(sys.argv[1]); expected=float(sys.argv[2]); "
        "d=json.loads((p/'result.json').read_text()); "
        "assert math.isclose(float(d['communication_range']),expected,rel_tol=0,abs_tol=1e-12); "
        "v=validate(p/'result.json'); "
        "n=len(d.get('kinematic_solutions',[])) if d.get('algorithm')=='TOPCC-matched' else len(d.get('solutions',[])); "
        "assert v['validated_count']==n"
    )
    return [sys.executable, "-c", code, "{output_dir}", f"{radius:.17g}"]


def cell_id(job: dict) -> tuple:
    return (
        job.get("instance_id"), job.get("variant"), job.get("alpha"),
        job.get("regime"), job.get("seed"),
    )


def sisr_status(data: dict) -> tuple[str, int, float, list[float]]:
    budgets = [float(agent["distance_budget"]) for agent in data["agents"]]
    if not budgets or any(not math.isclose(budgets[0], value, rel_tol=0, abs_tol=1e-12) for value in budgets):
        raise ValueError("native SISR-TOP requires a shared route-distance budget")
    direct_distance = math.dist(data["start"], data["end"])
    if direct_distance > budgets[0] + 1e-9:
        return "infeasible_direct_depot_path", 0, direct_distance, budgets
    eligible = [
        task for task in data["tasks"]
        if math.dist(data["start"], task["position"])
        + math.dist(task["position"], data["end"]) <= budgets[0] + 1e-9
    ]
    if not eligible:
        return "trivial_optimum_reward_zero", 0, direct_distance, budgets
    if len(eligible) < 4:
        return "unsupported_postfilter_small_instance", len(eligible), direct_distance, budgets
    return "supported", len(eligible), direct_distance, budgets


def certify_direct_path(row: dict, data: dict, input_path: Path, solver_revision: str, dataset_record: dict) -> dict | None:
    status, retained_tasks, direct_distance, budgets = sisr_status(data)
    tolerance = 1e-9
    if not all(direct_distance > budget + tolerance for budget in budgets):
        return None
    expected_status = dataset_record.get("sisr_compatibility", {}).get("status")
    if status != expected_status or status != "infeasible_direct_depot_path":
        raise ValueError(f"SISR preprocessing does not certify {row['id']}: {status} vs {expected_status}")
    proof = "Every required agent route must connect start to end; the Euclidean lower bound exceeds each individual route-distance budget."
    identity = {
        "instance_id": row["id"],
        "instance_sha256": sha256(input_path),
        "direct_distance": direct_distance,
        "agent_distance_budgets": budgets,
        "retained_task_count_after_sisr_filter": retained_tasks,
        "tolerance": tolerance,
        "proof": proof,
        "sisr_source_revision": campaign.SISR_COMMIT,
        "solver_revision": solver_revision,
    }
    certificate_id = "cert-" + hashlib.sha256(
        json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()[:20]
    return {
        **identity,
        "certificate_id": certificate_id,
        "classification": "certified_direct_path_infeasible",
        "instance_path": str(input_path),
        "diameter": float(row["diameter"]),
        "family": row["family"],
        "agents": int(row["agents"]),
        "tasks": int(row["tasks"]),
        "sisr_expected_status": status,
        "applies_to": ["TOPICC-full", "TOPCC-native", "TOPCC-matched", "SISR-TOP"],
        "preserved_instance_denominator": 387,
    }


def normalize_job(job: dict, solver_revision: str, dataset_records: dict, radius: float | None = None, topcc_root: Path | None = None) -> dict:
    job = dict(job)
    job["mode"] = "real"
    job["validation_label"] = None
    job["cwd"] = str(ROOT.resolve())
    job["output_namespace"] = OUTPUT_NAMESPACE
    job["config"] = dict(job.get("config", {}))
    job["config"]["campaign_id"] = CAMPAIGN_ID
    job["config"]["execution_root"] = str(ROOT.resolve())
    if job.get("variant", "").startswith("TOPICC"):
        job["config"]["topicc_solver_revision"] = solver_revision
    if job.get("variant", "").startswith("TOPCC-"):
        if topcc_root is None:
            raise ValueError("TOP-CC jobs need their clean execution checkout as cwd")
        job["cwd"] = str(topcc_root.resolve())
        job["topicc_physics_revision"] = solver_revision
        job["config"]["topicc_physics_revision"] = solver_revision
        job["config"]["baseline_revision"] = job["revision"]
        if radius is None:
            raise ValueError("TOP-CC grid job is missing its absolute radius")
        job["expected_config"] = {"communication_range": radius}
        job["validation_command"] = topcc_range_validator(radius, topcc_root)
    if job.get("variant") == "SISR-TOP":
        job["config"]["sisr_source_revision"] = campaign.SISR_COMMIT
        job["config"]["sisr_native_status"] = dataset_records[job["instance_id"]]["sisr_compatibility"]["status"]
    job["instance_sha256"] = job_runner.instance_digest(job)
    job_runner.validate_job_identity(job)
    job["job_id"] = job_runner.stable_job_id(job)
    job["output_dir"] = str(job_runner.output_path(job))
    return job


def build_manifest() -> dict:
    clean_tracked_tree(ROOT)
    priority = json.loads(ORDER_PATH.read_text())
    order = priority["instance_order"]
    if len(order) != 387 or len(set(order)) != 387:
        raise ValueError("frozen priority order must contain 387 unique instances")
    if set(priority["priority_instances"]) - set(order):
        raise ValueError("priority set contains IDs outside the frozen instance order")
    inventory_rows = campaign.read_inventory()
    inventory = {row["id"]: row for row in inventory_rows}
    if set(inventory) != set(order):
        raise ValueError("frozen priority order and current inventory differ")
    solver_revision = current_revision(ROOT)
    original_git_revision = campaign.git_revision
    revision_cache = {str(ROOT.resolve()): solver_revision}

    def cached_git_revision(cwd=None):
        key = str(Path(cwd or ROOT).resolve())
        if key not in revision_cache:
            revision_cache[key] = original_git_revision(cwd)
        return revision_cache[key]

    campaign.git_revision = cached_git_revision
    instance_hash_cache: dict[str, str] = {}
    original_instance_digest = job_runner.instance_digest

    def cached_instance_digest(job: dict) -> str | None:
        instance = job.get("instance")
        if not instance:
            return None
        path = Path(instance)
        if not path.is_absolute():
            path = ROOT / path
        key = str(path.resolve())
        if key not in instance_hash_cache:
            instance_hash_cache[key] = original_instance_digest(job)
        return instance_hash_cache[key]

    job_runner.instance_digest = cached_instance_digest
    dataset = json.loads(campaign.DATASET.read_text())
    dataset_records = {row["id"]: row for row in dataset["records"]}
    compatibility_counts = Counter()
    for row in inventory_rows:
        input_path = ROOT / row["topicc_input"]
        status, retained, _, _ = sisr_status(json.loads(input_path.read_text()))
        expected = dataset_records[row["id"]].get("sisr_compatibility", {}).get("status")
        if status != expected:
            raise ValueError(f"native SISR classification mismatch for {row['id']}: {status} vs {expected}")
        compatibility_counts[status] += 1
    expected_compatibility = {
        "infeasible_direct_depot_path": 22,
        "trivial_optimum_reward_zero": 12,
        "unsupported_postfilter_small_instance": 15,
        "supported": 338,
    }
    if dict(compatibility_counts) != expected_compatibility:
        raise ValueError(f"unexpected native SISR eligibility counts: {dict(compatibility_counts)}")
    topcc_root = Path(os.environ.get("TOPCC_RERUN_ROOT", ROOT.parent / "top-cc-rerun-20261205")).resolve()
    campaign.TOPCC_ROOT = topcc_root
    topcc_python = Path(os.environ.get("TOPCC_PYTHON", topcc_root / ".venv/bin/python")).absolute()
    if not (SCRIPTS / "topcc_baseline/comparison_runner.py").is_file():
        raise FileNotFoundError(f"TOP-CC runner missing: {topcc_root}")
    if not topcc_python.is_file():
        raise FileNotFoundError(f"TOP-CC Python environment missing: {topcc_python}; set TOPCC_PYTHON")
    topcc_revision = current_revision(topcc_root)
    sisr_source = ROOT / "baselines/sisr-top/source"
    try:
        sisr_revision = current_revision(sisr_source)
    except (OSError, subprocess.CalledProcessError):
        sisr_revision = None
    if sisr_revision != campaign.SISR_COMMIT:
        raise ValueError("the SISR source checkout is missing or does not match its pinned revision")

    jobs, certificates, certified_cells, groups = [], [], [], []
    jobs_by_cell = {}
    for position, instance_id in enumerate(order):
        row = inventory[instance_id]
        input_path = ROOT / row["topicc_input"]
        if not input_path.is_file() or sha256(input_path) != row["topicc_input_sha256"]:
            raise ValueError(f"official instance hash mismatch: {instance_id}")
        data = json.loads(input_path.read_text())
        certificate = certify_direct_path(row, data, input_path, solver_revision, dataset_records[instance_id])
        if certificate:
            certificates.append(certificate)
        first_job = len(jobs)
        cell_count = 0
        for alpha in ALPHAS:
            for regime in REGIMES:
                job = campaign.topicc_job(
                    row, regime, alpha, SEED, SECONDS,
                    expected_checkpoints=campaign.CHECKPOINTS_600,
                )
                cell_count += 1
                if certificate:
                    certified_cells.append({
                        "instance_id": instance_id, "variant": "TOPICC-full",
                        "regime": regime, "alpha": alpha, "radius": job["radius"],
                        "certificate_id": certificate["certificate_id"],
                        "proof": certificate["proof"],
                    })
                else:
                    job = normalize_job(job, solver_revision, dataset_records)
                    jobs.append(job)
                    jobs_by_cell[cell_id(job)] = job
            for variant in ("TOPCC-native", "TOPCC-matched"):
                job = campaign.topcc_job(row, variant, alpha, SEED, SECONDS)
                job["command"][0] = str(topcc_python)
                cell_count += 1
                if certificate:
                    certified_cells.append({
                        "instance_id": instance_id, "variant": variant,
                        "regime": variant, "alpha": alpha, "radius": job["radius"],
                        "certificate_id": certificate["certificate_id"],
                        "proof": certificate["proof"],
                    })
                else:
                    job = normalize_job(job, solver_revision, dataset_records, float(job["radius"]), topcc_root)
                    jobs.append(job)
                    jobs_by_cell[cell_id(job)] = job
        sisr = campaign.sisr_job(row, SEED, SECONDS)
        cell_count += 1
        if certificate:
            certified_cells.append({
                "instance_id": instance_id, "variant": "SISR-TOP", "regime": "TOP",
                "alpha": None, "radius": None,
                "certificate_id": certificate["certificate_id"],
                "proof": certificate["proof"],
            })
        else:
            sisr = normalize_job(sisr, solver_revision, dataset_records)
            jobs.append(sisr)
            jobs_by_cell[cell_id(sisr)] = sisr
        groups.append({
            "position": position, "instance_id": instance_id,
            "priority": instance_id in set(priority["priority_instances"]),
            "status": "certified_infeasible" if certificate else "scheduled",
            "first_job_index": first_job if len(jobs) > first_job else None,
            "job_count": len(jobs) - first_job,
            "planned_cell_count": cell_count,
            "certificate_id": certificate["certificate_id"] if certificate else None,
        })

    if len(certificates) != 22 or len(certified_cells) != 22 * 29:
        raise ValueError(f"expected 22 certificates/638 cells, found {len(certificates)}/{len(certified_cells)}")
    if len(jobs) != 365 * 29:
        raise ValueError(f"expected 10,585 scheduled jobs, found {len(jobs)}")
    if len(groups) != 387 or sum(group["planned_cell_count"] for group in groups) != 387 * 29:
        raise ValueError("instance grouping does not preserve the full grid")
    if len({job["job_id"] for job in jobs}) != len(jobs):
        raise ValueError("new manifest contains duplicate stable job IDs")
    if len({cell_id(job) for job in jobs}) != len(jobs):
        raise ValueError("new manifest contains duplicate experimental cells")

    e3_pairs, e2_pairs = [], []
    certified_ids = {item["instance_id"]: item for item in certificates}
    for instance_id in order:
        cert = certified_ids.get(instance_id)
        for alpha in ALPHAS:
            for baseline in ("TOPCC-native", "TOPCC-matched"):
                topicc_key = (instance_id, "TOPICC-full", alpha, "C0", SEED)
                baseline_key = (instance_id, baseline, alpha, baseline, SEED)
                topicc = jobs_by_cell.get(topicc_key)
                base = jobs_by_cell.get(baseline_key)
                e3_pairs.append({
                    "instance_id": instance_id, "cluster_id": instance_id,
                    "seed": SEED, "alpha": alpha,
                    "radius": float(inventory[instance_id]["diameter"]) * alpha,
                    "baseline": baseline,
                    "status": "certified_infeasible" if cert else "scheduled",
                    "topicc_job_id": topicc["job_id"] if topicc else None,
                    "baseline_job_id": base["job_id"] if base else None,
                    "certificate_id": cert["certificate_id"] if cert else None,
                })
        topicc_key = (instance_id, "TOPICC-full", 0.50, "Off", SEED)
        sisr_key = (instance_id, "SISR-TOP", None, "TOP", SEED)
        topicc, sisr = jobs_by_cell.get(topicc_key), jobs_by_cell.get(sisr_key)
        e2_pairs.append({
            "instance_id": instance_id, "cluster_id": instance_id,
            "seed": SEED, "alpha": 0.50,
            "radius": float(inventory[instance_id]["diameter"]) * 0.50,
            "reference": "SISR-TOP", "status": "certified_infeasible" if cert else "scheduled",
            "topicc_job_id": topicc["job_id"] if topicc else None,
            "baseline_job_id": sisr["job_id"] if sisr else None,
            "certificate_id": cert["certificate_id"] if cert else None,
        })
    if len(e3_pairs) != 387 * 4 * 2 or len(e2_pairs) != 387:
        raise ValueError("E2/E3 pairing plan has an incomplete denominator")

    return {
        "schema_version": 1,
        "mode": "real",
        "stage": "wide29",
        "campaign_id": CAMPAIGN_ID,
        "created_by_revision": solver_revision,
        "execution_root": str(ROOT.resolve()),
        "output_namespace": OUTPUT_NAMESPACE,
        "recommended_workers": 10,
        "seed": SEED,
        "time_limit_seconds": SECONDS,
        "alphas": list(ALPHAS),
        "regimes": dict(campaign.TC_RATIOS),
        "v_ref": campaign.V_REF,
        "tref_rule": "mean per-agent distance budget / 3 units per second",
        "priority_order_source_sha256": sha256(ORDER_PATH),
        "priority_order_source_manifest_sha256": priority["source_manifest_sha256"],
        "priority_instances": priority["priority_instances"],
        "instance_order": order,
        "instance_groups": groups,
        "topcc_baseline_revision": topcc_revision,
        "topcc_python": str(topcc_python),
        "topicc_physics_revision": solver_revision,
        "sisr_source_revision": campaign.SISR_COMMIT,
        "planned_job_count_before_certificates": 387 * 29,
        "pre_certificate_job_count": 387 * 29,
        "certified_instance_count": len(certificates),
        "certified_cell_count": len(certified_cells),
        "scheduled_job_count": len(jobs),
        "unique_job_count": len(jobs),
        "reuse_policy": "no legacy job IDs, output paths, results, or replay cache reused",
        "pairing": {
            "E2": "one SISR-TOP reference per instance paired with TOPICC-full Off at alpha=0.50",
            "E3": "native/matched TOP-CC paired to TOPICC-full C0 by instance, seed, alpha, and exact absolute communication radius",
            "repeated_measures_cluster": "instance_id",
        },
        "E2_pairs": e2_pairs,
        "E3_pairs": e3_pairs,
        "certificates": certificates,
        "certified_cells": certified_cells,
        "jobs": jobs,
    }


def write_manifest(output: Path = MANIFEST_PATH) -> dict:
    value = build_manifest()
    output = output.resolve()
    if output.exists():
        if json.loads(output.read_text()) != value:
            raise ValueError(f"{output} already exists with different contents; refusing overwrite")
        return value
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(f".{output.name}.tmp")
    temporary.write_text(json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n")
    temporary.replace(output)
    return value


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=MANIFEST_PATH)
    args = parser.parse_args()
    manifest = write_manifest(args.output)
    print(json.dumps({
        "manifest": str(args.output.resolve()),
        "planned_before_certificates": manifest["planned_job_count_before_certificates"],
        "scheduled": manifest["scheduled_job_count"],
        "certified_cells": manifest["certified_cell_count"],
        "e2_pairs": len(manifest["E2_pairs"]),
        "e3_pairs": len(manifest["E3_pairs"]),
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
