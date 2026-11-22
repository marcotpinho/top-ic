"""Queue independent 900-second variant bundles behind the active rerun."""

import concurrent.futures
import csv
import json
import subprocess
import time
import os
import re
from pathlib import Path

import campaign_registered as campaign
from prepare_uniform900 import BASE, OUT
from campaign_validate import validate


def remaining_external_reservation():
    path = BASE / "matched-rerun-v2/campaign-manifest.json"
    manifest = json.loads(path.read_text())
    return 0 if manifest["status"] in ("complete", "completed_with_failures") else 4


def memory_available():
    output = subprocess.check_output(["memory_pressure", "-Q"], text=True)
    match = re.search(r"free percentage:\s*(\d+)%", output)
    total = int(subprocess.check_output(["sysctl", "-n", "hw.memsize"], text=True))
    return total * int(match.group(1)) / 100 if match else 0


def reuse_completed(row):
    path = Path(row["output"])
    if not (path / "result.json").exists() or not (path / "supervisor.json").exists():
        return None
    metadata = json.loads((path / "supervisor.json").read_text())
    result = json.loads((path / "result.json").read_text())
    cap = result.get("max_seconds", result.get("config", {}).get("max_seconds"))
    if metadata.get("status") == "completed" and cap == 900 and result.get("seed", result.get("config", {}).get("seed")) == row["seed"]:
        return metadata
    return None


def execute_adaptive(rows, ledger, limit):
    pending = list(rows)
    active = {}
    cpu_limit = min(limit, int(subprocess.check_output(["sysctl", "-n", "hw.logicalcpu"], text=True)))
    with concurrent.futures.ThreadPoolExecutor(max_workers=cpu_limit) as pool:
        while pending or active:
            for future in list(active):
                if future.done():
                    row, _ = active.pop(future)
                    try:
                        ledger.append(future.result())
                    except Exception as exc:
                        ledger.append({**row, "status": "failed", "exit_code": -1, "error": repr(exc)})
                    campaign.save(OUT / "execution-ledger.json", ledger)
                    with (OUT / "execution-results.csv").open("w", newline="") as handle:
                        writer = csv.DictWriter(handle, fieldnames=("label", "method", "seed", "seconds", "status", "exit_code"), extrasaction="ignore")
                        writer.writeheader()
                        writer.writerows(ledger)
            external = remaining_external_reservation()
            available = memory_available() if pending else 0
            startup = sum(time.monotonic() - started < 30 for _, started in active.values())
            reserve = startup * 1.2 * 1024**3
            if pending and len(active) + external < cpu_limit and available - reserve >= 3.2 * 1024**3:
                row = pending.pop(0)
                active[pool.submit(campaign.run, row)] = (row, time.monotonic())
            campaign.save(OUT / "scheduler-status.json", {"updated_utc": time.time(), "cpu_limit": cpu_limit, "active_here": len(active), "reserved_for_existing_rerun": external, "pending_here": len(pending), "finished_here": len(ledger), "available_memory_bytes": available, "startup_memory_reservation_bytes": reserve, "memory_rule": "Retain 2 GiB plus 1.2 GiB startup allowance per new worker; one admission per poll"})
            if pending or active:
                time.sleep(3)


def main():
    for variable in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "VECLIB_MAXIMUM_THREADS", "NUMEXPR_NUM_THREADS"):
        os.environ[variable] = "1"
    path = OUT / "campaign-manifest.json"
    manifest = json.loads(path.read_text())
    if manifest["status"] in ("complete", "completed_with_failures"):
        return 0
    campaign.OUT = OUT
    for row in manifest["reused_corrected_900s_runs"]:
        link = OUT / "variants" / row["method"] / row["label"] / f"seed-{row['seed']}"
        link.parent.mkdir(parents=True, exist_ok=True)
        if not link.exists() and not link.is_symlink():
            link.symlink_to(Path(row["output"]), target_is_directory=True)
    ledger_path = OUT / "execution-ledger.json"
    ledger = json.loads(ledger_path.read_text()) if ledger_path.exists() else []
    recorded = {row["output"] for row in ledger}
    for row in manifest["runs"]:
        existing = reuse_completed(row)
        if existing is not None and row["output"] not in recorded:
            ledger.append(existing)
    done = {row["output"] for row in ledger if row.get("status") == "completed"}
    manifest.update(status="running", started_utc=time.time())
    campaign.save(path, manifest)
    execute_adaptive([row for row in manifest["runs"] if row["output"] not in done], ledger, manifest["max_concurrency_total"])
    while remaining_external_reservation():
        time.sleep(15)
    manifest["status"] = "independent_validation"
    campaign.save(path, manifest)
    summaries = []
    reused = [{**row, "status": "reused_completed"} for row in manifest["reused_corrected_900s_runs"]]
    for row in ledger + reused:
        result_path = Path(row["output"]) / "result.json"
        if not result_path.exists():
            summaries.append({"instance": row["label"], "method": row["method"], "seed": row["seed"], "seconds": row["seconds"], "status": row["status"], "reward": None, "Lmax": None, "mean_time": None, "network_rssi": None, "feasible_saved": 0})
            continue
        report = validate(result_path)
        feasible = [item for item in report["reports"] if item["feasible"]]
        best = max(feasible, key=lambda item: (item["reward"], -max(item["route_lengths"])), default=None)
        summaries.append({"instance": row["label"], "method": row["method"], "seed": row["seed"], "seconds": row["seconds"], "status": row["status"], "reward": best["reward"] if best else None, "Lmax": max(best["route_lengths"]) if best else None, "mean_time": sum(best["completion_times"])/len(best["completion_times"]) if best else None, "network_rssi": best["minimum_network_rssi"] if best else None, "feasible_saved": len(feasible)})
    destination = OUT / "analysis"
    destination.mkdir(parents=True, exist_ok=True)
    campaign.save(destination / "summary.json", summaries)
    with (destination / "summary.csv").open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(summaries[0]))
        writer.writeheader()
        writer.writerows(summaries)
    for method in manifest["variants"]:
        campaign.save(OUT / "variants" / method / "index.json", [row for row in summaries if row["method"] == method])
    manifest.update(status="complete" if all(row["status"] == "completed" for row in ledger) else "completed_with_failures", finished_utc=time.time())
    campaign.save(path, manifest)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
