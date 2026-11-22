"""Run the scheduled end-of-window campaign review exactly once."""

import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path


def main():
    root = Path(__file__).resolve().parents[1]
    campaign = root / "results/2026-11-22/top-icc-vs-top-cc/registered"
    receipt = campaign / "analysis/timer-review.json"
    if receipt.exists():
        return 0
    manifest_path = campaign / "campaign-manifest.json"
    manifest = json.loads(manifest_path.read_text())
    status = manifest.get("status")
    receipt.parent.mkdir(parents=True, exist_ok=True)
    report = {"reviewed_at": datetime.now().astimezone().isoformat(), "campaign_status": status, "manifest": str(manifest_path), "analysis_exit_code": None}
    uniform = campaign / "uniform-900s/campaign-manifest.json"
    if uniform.exists():
        replacement = json.loads(uniform.read_text())
        report["uniform_900s_status"] = replacement.get("status")
        report["note"] = "600-second runs were removed and replaced by the uniform-900s campaign. Its supervisor writes independently validated per-variant indexes and summary; old aggregate tables must not be regenerated."
    elif status in ("complete", "postprocessing_failed"):
        with (receipt.parent / "timer-analysis.log").open("w") as log:
            result = subprocess.run([sys.executable, str(root / "scripts/campaign_analyze.py"), str(campaign)], cwd=root, stdout=log, stderr=subprocess.STDOUT)
        report["analysis_exit_code"] = result.returncode
    else:
        report["note"] = "Campaign is incomplete at the six-hour review; inspect execution-ledger.json and supervisor logs. Its own supervisor retains responsibility for final analysis."
    ledger_path = campaign / "execution-ledger.json"
    ledger = json.loads(ledger_path.read_text()) if ledger_path.exists() else []
    report["completed_runs"] = sum(row.get("status") == "completed" for row in ledger)
    report["failed_runs"] = [row for row in ledger if row.get("status") != "completed"]
    receipt.write_text(json.dumps(report, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
