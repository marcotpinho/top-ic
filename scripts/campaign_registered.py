"""Run the preregistered pilot and selected final protocol with four slots."""

import concurrent.futures
import csv
import hashlib
import json
import math
import os
import platform
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CC = ROOT.parent / "top-cc-comparison-20261116"
OUT = ROOT / "results/2026-11-22/top-icc-vs-top-cc/registered"
PY = str(ROOT / ".venv/bin/python")


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, indent=2))
    temporary.replace(path)


def command(method, instance, seed, seconds, output, radius, common=False):
    if method.startswith("TOPCC"):
        args = [str(CC / ".venv/bin/python"), str(CC / "comparison_runner.py"), "--topicc-root", str(ROOT), "--instance", str(instance), "--output-dir", str(output), "--seed", str(seed), "--max-seconds", str(seconds), "--comm-range", str(radius)]
        if method == "TOPCC-matched":
            args.append("--matched")
        return args
    args = [PY, "scripts/run_experiment.py", "--output-dir", str(output.relative_to(ROOT)), "--", "--instance", str(instance), "--seed", str(seed), "--max-seconds", str(seconds), "--comm-range", str(radius), "--recurrence-bound", "0", "--max-evaluations", "1000000000", "--max-iterations", "1000000000", "--evaluation-workers", "1"]
    if method == "TOPICC-route-only":
        args += ["--structural-decoder", "--disable", "velocity_change", "free_segment"]
    if common:
        args += ["--objective-mode", "reward_length"]
    return args


def job(phase, experiment, label, method, seed, seconds, common=False):
    instance = ROOT / f"maps/chao/official-{label}.json" if label.startswith("C") else OUT / f"inputs/{label}.json"
    data = json.loads(instance.read_text())
    points = [data["start"], data["end"], *[task["position"] for task in data["tasks"]]]
    diameter = max(math.dist(a, b) for a in points for b in points)
    radius = diameter / 4
    output = OUT / phase / experiment / label / method / f"seed-{seed}"
    return {"phase": phase, "experiment": experiment, "instance": str(instance), "label": label, "method": method, "seed": seed, "seconds": seconds, "radius": radius, "output": str(output), "command": command(method, instance, seed, seconds, output, radius, common)}


def run(row):
    output = Path(row["output"])
    output.mkdir(parents=True, exist_ok=True)
    save(output / "supervisor.json", {**row, "status": "running", "started_utc": time.time()})
    started = time.monotonic()
    status = "completed"
    with (output / "supervisor.log").open("w") as log:
        process = subprocess.Popen(["caffeinate", "-i", *row["command"]], cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        save(output / "process.json", {"pid": process.pid, "command": row["command"]})
        try:
            code = process.wait(timeout=row["seconds"] + 180)
        except subprocess.TimeoutExpired:
            import signal

            os.killpg(process.pid, signal.SIGTERM)
            code = process.wait(timeout=15)
            status = "supervisor_timeout"
    record = {**row, "status": status if code == 0 else "failed", "exit_code": code, "wall_seconds_including_exports": time.monotonic() - started}
    if code == 0 and row["method"].startswith("TOPCC"):
        with (output / "export.log").open("w") as log:
            try:
                export = subprocess.run([PY, "scripts/campaign_export.py", str(output)], cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, timeout=120)
                record["export_exit_code"] = export.returncode
            except subprocess.TimeoutExpired:
                record["export_status"] = "timeout"
    record["wall_seconds_including_exports"] = time.monotonic() - started
    save(output / "supervisor.json", record)
    if not (output / "README.md").exists():
        template = (ROOT / "docs/templates/README.md").read_text()
        import re

        template = re.sub(r"\{[A-Z_]+\}", "not produced: see supervisor.json and supervisor.log", template)
        (output / "README.md").write_text(template + "\nExact command: `" + __import__("shlex").join(row["command"]) + "`\n")
    return record


def execute(rows, ledger):
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        futures = {pool.submit(run, row): row for row in rows}
        for future in concurrent.futures.as_completed(futures):
            ledger.append(future.result())
            save(OUT / "execution-ledger.json", ledger)
            with (OUT / "execution-results.csv").open("w", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=("phase", "experiment", "label", "method", "seed", "seconds", "status", "exit_code", "wall_seconds_including_exports"), extrasaction="ignore")
                writer.writeheader()
                writer.writerows(ledger)


def choose(ledger):
    evidence = []
    for row in ledger:
        if row["experiment"] != "E3_matched":
            continue
        path = Path(row["output"]) / "result.json"
        data = json.loads(path.read_text()) if path.exists() else {}
        if row["method"] == "TOPCC-matched":
            feasible = any(s.get("feasible") for s in data.get("kinematic_solutions", []))
            cycles = data.get("statistics", {}).get("iterations", 0)
        else:
            feasible = any(s.get("feasible") for s in data.get("front", []))
            cycles = data.get("statistics", {}).get("iterations", 0)
        evidence.append({"method": row["method"], "label": row["label"], "feasible": feasible, "cycles": cycles, "status": row["status"]})
    return ("A" if evidence and all(e["feasible"] and e["cycles"] >= 1 and e["status"] == "completed" for e in evidence) else "B"), evidence


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    if (OUT / "final_5h/analysis/paper-ready/report.md").exists():
        print("Campaign report already exists; refusing to overwrite completed runs", flush=True)
        return 0
    pilot = [job("pilot_1h", "E3_matched", label, method, 7, 300, True) for label in ("C2", "C3") for method in ("TOPICC-route-only", "TOPCC-matched")]
    pilot += [job("pilot_1h", "E2_native", "C2", method, 42, 300) for method in ("TOPICC-full", "TOPCC-native")]
    pilot += [job("pilot_1h", "E6_ablation", "kinematic-probe", method, 42, 300) for method in ("TOPICC-full", "TOPICC-route-only")]
    manifest = {"status": "E0_gate", "started_utc": time.time(), "max_concurrency": 4, "budget_seconds": 21600, "pilot": pilot, "regime_rule": "A iff every pilot E3 run has feasible solutions and >=1 completed cycle in 300s; otherwise B; no reward comparison", "icc_revision": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(), "cc_revision": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=CC, text=True).strip(), "data": [{"instance": row["instance"], "sha256": hashlib.sha256(Path(row["instance"]).read_bytes()).hexdigest()} for row in pilot], "physical_parameters": {"coordinate_scale_m": 1, "velocity_axis_limit": 3, "acceleration_axis_limit": 1.5, "decoder_fraction": 0.5, "communication_radius_rule": "Euclidean instance diameter / 4", "rssi_tx_power_dbm": -30, "rssi_n": 2, "rssi_dmin_m": 0.1, "noise": False}, "platform": platform.platform()}
    save(OUT / "campaign-manifest.json", manifest)
    manifest["main_frozen_revision"] = "da5d6a22cbf018715623120d952fd8b981fca86a"
    manifest["external_validation_tolerance"] = 1e-7
    save(OUT / "campaign-manifest.json", manifest)
    gate = subprocess.run([PY, "scripts/campaign_e0.py", str(OUT / "pilot_1h/E0_validation")], cwd=ROOT)
    if gate.returncode:
        manifest["status"] = "E0_failed_confirmatory_blocked"
        save(OUT / "campaign-manifest.json", manifest)
        return 1
    manifest["status"] = "pilot_running"
    save(OUT / "campaign-manifest.json", manifest)
    ledger = []
    for experiment in ("E3_matched", "E2_native", "E6_ablation"):
        execute([row for row in pilot if row["experiment"] == experiment], ledger)
    regime, evidence = choose(ledger)
    (OUT / "pilot_1h/pilot-decision.md").write_text("# Registered pilot decision\n\nRegime " + regime + ". Criterion: feasible solutions and at least one complete cycle in every E3 run; relative rewards were not used.\n\n```json\n" + json.dumps(evidence, indent=2) + "\n```\n")
    manifest.update(regime=regime, regime_evidence=evidence, status="final_running")
    seeds = (19, 31, 53, 79) if regime == "A" else (19, 31, 53)
    labels = ("C1", "C2", "C3") if regime == "A" else ("C2", "C3")
    seconds = 480 if regime == "A" else 900
    final = [job("final_5h", "E3_matched", label, method, seed, seconds, True) for label in labels for seed in seeds for method in ("TOPICC-route-only", "TOPCC-matched")]
    final += [job("final_5h", "E2_native", label, method, 19, 600) for label in ("C2", "C3") for method in ("TOPICC-full", "TOPCC-native")]
    final += [job("final_5h", "E6_ablation", "kinematic-probe", method, 31, 600 if regime == "A" else 900) for method in ("TOPICC-full", "TOPICC-route-only")]
    final += [job("final_5h", "E5_rssi", "relay-three", "TOPICC-full", 53, 900)]
    manifest["final"] = final
    manifest["optimization_allocation_seconds"] = sum(row["seconds"] for row in pilot + final)
    manifest["processing_reserve_seconds"] = 1980 if regime == "A" else 2100
    if manifest["optimization_allocation_seconds"] + manifest["processing_reserve_seconds"] > 21600:
        raise RuntimeError("Registered computational allocation exceeds six hours")
    save(OUT / "campaign-manifest.json", manifest)
    for experiment in ("E3_matched", "E2_native", "E6_ablation", "E5_rssi"):
        execute([row for row in final if row["experiment"] == experiment], ledger)
    manifest["status"] = "postprocessing"
    save(OUT / "campaign-manifest.json", manifest)
    result = subprocess.run([PY, "scripts/campaign_analyze.py", str(OUT)], cwd=ROOT)
    manifest["status"] = "complete" if result.returncode == 0 else "postprocessing_failed"
    manifest["finished_utc"] = time.time()
    save(OUT / "campaign-manifest.json", manifest)
    return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
