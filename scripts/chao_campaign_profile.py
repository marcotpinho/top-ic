"""Measure TOP-ICC campaign bundle throughput and memory for a worker count."""

import argparse
import json
import re
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def utc_now():
    return datetime.now(UTC).isoformat()


def descendants(root_pid):
    rows = subprocess.check_output(["ps", "-Ao", "pid,ppid,rss,command"], text=True).splitlines()[1:]
    parsed = []
    for line in rows:
        fields = line.strip().split(None, 3)
        if len(fields) == 4:
            parsed.append((int(fields[0]), int(fields[1]), int(fields[2]), fields[3]))
    pids = {root_pid}
    while True:
        expanded = pids | {pid for pid, parent, _, _ in parsed if parent in pids}
        if expanded == pids:
            break
        pids = expanded
    return [row for row in parsed if row[0] in pids]


def available_memory():
    output = subprocess.check_output(["memory_pressure"], text=True)
    match = re.search(r"The system has (\d+)", output)
    free = re.search(r"System-wide memory free percentage:\s*(\d+)%", output)
    if not match or not free:
        return None
    total = int(match.group(1))
    percent = int(free.group(1))
    return {"total_bytes": total, "free_percent": percent, "estimated_available_bytes": total * percent // 100}


def write_readme(label, workers):
    directory = ROOT / "results/validation" / label
    directory.mkdir(parents=True, exist_ok=True)
    template = (ROOT / "docs/templates/README.md").read_text()
    template = template.replace("{MAP_NAME}", "Chao campaign worker profile")
    template = template.replace("{RUN_LABEL}", f"production-builder pilot at {workers} workers")
    template = re.sub(r"\{[A-Z_]+\}", "measured from validated production jobs", template)
    command = f".venv/bin/python scripts/chao_campaign_profile.py --label {label} --workers {workers}"
    (directory / "README.md").write_text(template + f"\n\nReproduction command: `{command}`.\n")


def run_profile(label, workers):
    directory = ROOT / "results/validation" / label
    directory.mkdir(parents=True, exist_ok=True)
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    solver_diff = subprocess.check_output(["git", "diff", "--", "src/core/application", "src/entities/problem/Config.py", "src/entities/search", "scripts/run_experiment.py"], cwd=ROOT, text=True)
    commands = [[sys.executable, "scripts/chao_campaign.py", "--mode", "reduced", "--label", label, "--workers", str(workers), "run", stage] for stage in ("pilot", "wide")]
    samples, stage_times, codes = [], [], []
    environment = __import__("os").environ.copy()
    environment["CHAO_CAMPAIGN_DISABLE_ASTRA"] = "1"
    for index, command in enumerate(commands):
        log_path = directory / f"resource-profile-stage-{index + 1}.log"
        started = time.monotonic()
        with log_path.open("w") as log:
            process = subprocess.Popen(command, cwd=ROOT, env=environment, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
            while process.poll() is None:
                procs = descendants(process.pid)
                memory = available_memory()
                samples.append({"stage": ("pilot", "wide")[index], "elapsed_seconds": time.monotonic() - started, "active_processes": len(procs), "solver_processes": sum("run_experiment.py" in row[3] and "caffeinate" not in row[3] for row in procs), "rss_sum_bytes": sum(row[2] for row in procs) * 1024, "memory": memory})
                time.sleep(1)
            codes.append(process.wait())
        stage_times.append(time.monotonic() - started)
    elapsed = sum(stage_times)
    final_revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    manifest_path = directory / "manifests/chao-pilot.json"
    ledger_path = directory / "manifests/job-ledger.json"
    manifest = json.loads(manifest_path.read_text()) if manifest_path.is_file() else {"jobs": []}
    ledger = json.loads(ledger_path.read_text()).get("jobs", {}) if ledger_path.is_file() else {}
    search, bundle, valid = [], [], 0
    stage_jobs = []
    for stage in ("pilot", "wide"):
        path = directory / "manifests" / f"chao-{stage}.json"
        if path.is_file(): stage_jobs.extend(json.loads(path.read_text()).get("jobs", []))
    for job in stage_jobs:
        from chao_campaign_jobs import stable_job_id
        normalized = {**job, "mode": "reduced", "validation_label": label}
        row = ledger.get(stable_job_id(normalized), {})
        if row.get("status") != "completed": continue
        valid += 1
        attempt = row.get("attempts", [])[-1] if row.get("attempts") else {}
        bundle.append(attempt.get("elapsed_seconds", 0))
        artifact = Path(row.get("artifact_dir", ""))
        info_path = artifact / "run-info.json"
        if info_path.is_file(): search.append(json.loads(info_path.read_text()).get("elapsed_seconds", 0))
    planned = len(stage_jobs)
    code = max(codes, default=1)
    result = {"schema_version": 1, "status": "passed" if code == 0 and valid == planned and revision == final_revision else "failed", "repository_revision": revision, "revision_unchanged": revision == final_revision, "solver_tree_diff_sha256": __import__("hashlib").sha256(solver_diff.encode()).hexdigest(), "workers": workers, "started_utc": utc_now(), "stage_wall_seconds": dict(zip(("pilot", "wide"), stage_times)), "wall_seconds": elapsed, "jobs_planned": planned, "jobs_validated": valid, "validated_jobs_per_second": valid / elapsed if elapsed else 0, "mean_search_process_seconds_including_initialization": sum(search) / len(search) if search else None, "mean_bundle_wall_seconds_including_export_validation": sum(bundle) / len(bundle) if bundle else None, "mean_export_validation_seconds": (sum(bundle) - sum(search)) / len(search) if search and len(search) == len(bundle) else None, "peak_process_tree_rss_sum_bytes": max((sample["rss_sum_bytes"] for sample in samples), default=None), "minimum_memory_free_percent": min((sample["memory"]["free_percent"] for sample in samples if sample["memory"]), default=None), "minimum_estimated_available_bytes": min((sample["memory"]["estimated_available_bytes"] for sample in samples if sample["memory"]), default=None), "samples": samples, "commands": commands, "exit_codes": codes}
    output = directory / "resource-profile.json"
    output.write_text(json.dumps(result, indent=2) + "\n")
    write_readme(label, workers)
    return result


def compare(source_label, target_label, workers):
    source = ROOT / "results/validation" / source_label
    target = ROOT / "results/validation" / target_label
    p4 = json.loads((source / "resource-profile.json").read_text()) if (source / "resource-profile.json").is_file() else None
    profile = json.loads((target / "resource-profile.json").read_text())
    if not p4:
        raise ValueError(f"source resource profile is missing: {source_label}")
    def profile_record(label):
        path = ROOT / "results/validation" / label / "resource-profile.json"
        if path.is_file(): return json.loads(path.read_text())
        folder = ROOT / "results/validation" / label
        state = json.loads((folder / "campaign-state.json").read_text())
        stage = state["stages"]["wide"]
        start = datetime.fromisoformat(stage["started_utc"]); end = datetime.fromisoformat(stage["finished_utc"])
        manifest = json.loads((folder / "manifests/chao-wide.json").read_text())
        ledger = json.loads((folder / "manifests/job-ledger.json").read_text())["jobs"]
        from chao_campaign_jobs import stable_job_id
        jobs = [{**job, "mode": "reduced", "validation_label": label} for job in manifest["jobs"]]
        records = [ledger.get(stable_job_id(job), {}) for job in jobs]
        search, bundles = [], []
        for record in records:
            if record.get("status") != "completed": continue
            attempt = record.get("attempts", [])[-1] if record.get("attempts") else {}
            bundles.append(attempt.get("elapsed_seconds", 0))
            info_path = Path(record.get("artifact_dir", "")) / "run-info.json"
            if info_path.is_file(): search.append(json.loads(info_path.read_text()).get("elapsed_seconds", 0))
        elapsed = (end - start).total_seconds()
        return {"status": "passed" if len(search) == len(jobs) else "failed", "workers": 10, "jobs_planned": len(jobs), "jobs_validated": len(search), "wall_seconds": elapsed, "validated_jobs_per_second": len(search) / elapsed if elapsed else 0, "mean_search_process_seconds_including_initialization": sum(search) / len(search) if search else None, "mean_bundle_wall_seconds_including_export_validation": sum(bundles) / len(bundles) if bundles else None, "mean_export_validation_seconds": (sum(bundles) - sum(search)) / len(search) if search and len(search) == len(bundles) else None, "peak_process_tree_rss_sum_bytes": None, "minimum_memory_free_percent": None, "minimum_estimated_available_bytes": None}
    p4 = profile_record(source_label)
    profiles = [p4, profile]
    low = next((row for row in profiles if row.get("workers") == workers), None)
    high = next((row for row in profiles if row.get("workers") != workers), None)
    if low and high and low.get("validated_jobs_per_second") is not None and high.get("validated_jobs_per_second") is not None:
        ten_headroom = high.get("minimum_estimated_available_bytes")
        sufficient_memory = ten_headroom is not None and ten_headroom >= available_memory()["total_bytes"] * 0.20
        recommended = workers if low["validated_jobs_per_second"] >= high["validated_jobs_per_second"] * 0.9 or not sufficient_memory else high["workers"]
    else:
        recommended = workers
    same_revision = p4.get("repository_revision") == profile.get("repository_revision") and p4.get("revision_unchanged") is True and profile.get("revision_unchanged") is True
    result = {"schema_version": 1, "status": "passed" if p4.get("status") == "passed" and profile.get("status") == "passed" and same_revision else "failed", "repository_revision": p4.get("repository_revision"), "revision_unchanged": same_revision, "hardware": {"logical_cpus": __import__("os").cpu_count(), "memory_bytes": available_memory()["total_bytes"]}, "profiles": [{"label": source_label, **{key: p4.get(key) for key in ("workers", "jobs_planned", "jobs_validated", "wall_seconds", "validated_jobs_per_second", "mean_search_process_seconds_including_initialization", "mean_bundle_wall_seconds_including_export_validation", "mean_export_validation_seconds", "peak_process_tree_rss_sum_bytes", "minimum_memory_free_percent", "minimum_estimated_available_bytes")}}, {"label": target_label, **{key: profile.get(key) for key in ("workers", "jobs_planned", "jobs_validated", "wall_seconds", "validated_jobs_per_second", "mean_search_process_seconds_including_initialization", "mean_bundle_wall_seconds_including_export_validation", "mean_export_validation_seconds", "peak_process_tree_rss_sum_bytes", "minimum_memory_free_percent", "minimum_estimated_available_bytes")}}], "recommended_workers": recommended, "recommendation_rule": "choose the lower measured worker count when it reaches at least 90% of higher-count validated throughput or the higher-count profile leaves less than 20% memory available; otherwise use the higher count"}
    destination = ROOT / "results/validation/chao-campaign-reduced-p4/resource-profile.json"
    destination.write_text(json.dumps(result, indent=2) + "\n")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--label", default="chao-campaign-profile-w4")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--compare-source", default="chao-campaign-reduced-p4")
    parser.add_argument("--recommended-workers", type=int)
    parser.add_argument("--compare-only", action="store_true")
    args = parser.parse_args()
    if args.workers < 1:
        parser.error("workers must be positive")
    if args.compare_only:
        result = compare(args.compare_source, args.label, args.recommended_workers or args.workers)
        print(json.dumps(result, indent=2))
        return 0 if result["status"] == "passed" else 1
    profile = run_profile(args.label, args.workers)
    if args.recommended_workers:
        result = compare(args.compare_source, args.label, args.recommended_workers)
        print(json.dumps(result, indent=2))
    else:
        print(json.dumps(profile, indent=2))
    return 0 if profile["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
