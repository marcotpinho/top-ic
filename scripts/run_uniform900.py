"""Queue independent 900-second variant bundles behind the active rerun."""

import concurrent.futures
import csv
import json
import subprocess
import time
from pathlib import Path

import campaign_registered as campaign
from prepare_uniform900 import BASE, OUT
from campaign_validate import validate


def main():
    path = OUT / "campaign-manifest.json"
    manifest = json.loads(path.read_text())
    if manifest["status"] in ("complete", "completed_with_failures"):
        return 0
    manifest["status"] = "waiting_for_active_matched_rerun"
    campaign.save(path, manifest)
    while True:
        previous = json.loads((BASE / "matched-rerun-v2/campaign-manifest.json").read_text())
        if previous["status"] in ("complete", "completed_with_failures"):
            break
        time.sleep(30)
    campaign.OUT = OUT
    for row in manifest["reused_corrected_900s_runs"]:
        link = OUT / "variants" / row["method"] / row["label"] / f"seed-{row['seed']}"
        link.parent.mkdir(parents=True, exist_ok=True)
        if not link.exists():
            link.symlink_to(Path(row["output"]), target_is_directory=True)
    ledger_path = OUT / "execution-ledger.json"
    ledger = json.loads(ledger_path.read_text()) if ledger_path.exists() else []
    done = {row["output"] for row in ledger if row.get("status") == "completed"}
    manifest.update(status="running", started_utc=time.time())
    campaign.save(path, manifest)
    campaign.execute([row for row in manifest["runs"] if row["output"] not in done], ledger)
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
