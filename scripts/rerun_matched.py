"""Repeat only registered E3 runs after correcting the matched adapter."""

import json
import subprocess
import time
from pathlib import Path

import campaign_registered as campaign


def main():
    original = campaign.OUT
    output = original / "matched-rerun-v2"
    if (output / "campaign-manifest.json").exists():
        print("Rerun already registered; refusing to overwrite", flush=True)
        return 0
    ledger = json.loads((original / "execution-ledger.json").read_text())
    rows = []
    for source in ledger:
        if source["experiment"] != "E3_matched":
            continue
        row = dict(source)
        row.pop("status", None)
        row.pop("exit_code", None)
        row.pop("wall_seconds_including_exports", None)
        destination = output / row["phase"] / "E3_matched" / row["label"] / row["method"] / f"seed-{row['seed']}"
        row["output"] = str(destination)
        row["command"] = campaign.command(row["method"], Path(row["instance"]), row["seed"], row["seconds"], destination, row["radius"], common=True)
        rows.append(row)
    manifest = {"status": "running", "started_utc": time.time(), "supersedes": "E3_matched only from the original registered campaign", "unchanged": ["E0", "E2_native", "E4", "E5", "E6_ablation"], "regime": "B", "regime_note": "Preserve original Plan B, seeds, maps, radii and durations; no regime reselection using results", "fixes": ["CV values <=1e-13 normalized to zero before dominance", "archive deduplicates ordered physical routes", "same feasible direct seed as TOP-ICC, timed inside optimization", "real completed-cycle counter distinct from archive-update count"], "icc_revision": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=campaign.ROOT, text=True).strip(), "cc_revision": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=campaign.CC, text=True).strip(), "runs": rows, "max_concurrency": 4}
    campaign.OUT = output
    campaign.save(output / "campaign-manifest.json", manifest)
    template = (campaign.ROOT / "docs/templates/README.md").read_text()
    import re

    template = re.sub(r"\{[A-Z_]+\}", "see campaign-manifest.json", template)
    (output / "README.md").write_text(template + "\nReproduce: `caffeinate -i .venv/bin/python scripts/rerun_matched.py`\n\nThis rerun supersedes only E3. Prior results remain unchanged.\n")
    completed = []
    for phase in ("pilot_1h", "final_5h"):
        campaign.execute([row for row in rows if row["phase"] == phase], completed)
    manifest["status"] = "validating"
    campaign.save(output / "campaign-manifest.json", manifest)
    with (output / "validation.log").open("w") as log:
        validation = subprocess.run([campaign.PY, "scripts/campaign_validate.py", str(output)], cwd=campaign.ROOT, stdout=log, stderr=subprocess.STDOUT)
    summaries = []
    for row in completed:
        result_path = Path(row["output"]) / "result.json"
        report_path = Path(row["output"]) / "independent-validation.json"
        data = json.loads(result_path.read_text()) if result_path.exists() else {}
        audit = json.loads(report_path.read_text()) if report_path.exists() else {}
        feasible = [record for record in audit.get("reports", []) if record["feasible"]]
        best = max(feasible, key=lambda record: (record["reward"], -max(record["route_lengths"])), default=None)
        summaries.append({"phase": row["phase"], "instance": row["label"], "method": row["method"], "seed": row["seed"], "seconds": row["seconds"], "status": row["status"], "reward": best["reward"] if best else None, "Lmax": max(best["route_lengths"]) if best else None, "feasible_saved": len(feasible), "physical_unique": len({str(solution["paths"]) for solution in data.get("solutions", [])}) if row["method"] == "TOPCC-matched" else len(data.get("front", [])), "best_feasible_during_search": max((entry["reward"] for entry in data.get("anytime_history", []) if entry.get("reward") is not None), default=None)})
    campaign.save(output / "analysis/summary.json", summaries)
    import csv

    with (output / "analysis/summary.csv").open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(summaries[0]))
        writer.writeheader()
        writer.writerows(summaries)
    manifest.update(status="complete" if validation.returncode == 0 and all(row["status"] == "completed" for row in completed) else "completed_with_failures", finished_utc=time.time(), validation_exit_code=validation.returncode)
    campaign.save(output / "campaign-manifest.json", manifest)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
