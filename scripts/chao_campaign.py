"""Construct the solver jobs used by the manuscript's Chao wide29 manifest."""

import csv
import hashlib
import json
import math
import subprocess
import sys
from pathlib import Path

from script_paths import SCRIPT_DIR, TOPICC_ROOT as ROOT, TOPCC_ROOT

DATASET = ROOT / "results/manifests/chao-dataset.json"
INVENTORY = ROOT / "results/manifests/chao-inventory.csv"
SISR_COMMIT = "90e1f7d8a2cb45447a8ad82f33515cc339f523e2"
V_REF = 3.0
TC_RATIOS = {"C0": 0.0, "C1": 0.10, "C2": 0.25, "C3": 0.50, "Off": "inf"}
CHECKPOINTS_600 = (1, 10, 30, 60, 120, 300, 600)



def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def git_revision(cwd=ROOT):
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=cwd, text=True).strip()


def read_inventory():
    with INVENTORY.open(newline="") as handle:
        rows = list(csv.DictReader(handle))
    if len(rows) != 387:
        raise ValueError(f"expected 387 Chao instances, found {len(rows)}")
    return rows


def validator_icc():
    code = (
        f"import json,sys; from pathlib import Path; sys.path.insert(0,{str(SCRIPT_DIR)!r}); "
        "from campaign_validate import validate; p=Path(sys.argv[1]); d=json.loads((p/'result.json').read_text()); "
        "v=validate(p/'result.json'); assert v['validated_count']==len(d.get('front',[])); "
        "assert v['feasible_count']==v['validated_count']"
    )
    return [sys.executable, "-c", code, "{output_dir}"]


def validator_topcc():
    code = (
        f"import json,sys; from pathlib import Path; sys.path.insert(0,{str(SCRIPT_DIR)!r}); "
        "from campaign_validate import validate; p=Path(sys.argv[1]); d=json.loads((p/'result.json').read_text()); "
        "v=validate(p/'result.json'); expected=len(d.get('kinematic_solutions',[])) if d.get('algorithm')=='TOPCC-matched' else len(d.get('solutions',[])); "
        "assert v['validated_count']==expected"
    )
    return [sys.executable, "-c", code, "{output_dir}"]


def validator_sisr():
    code = (
        "import json,sys; from pathlib import Path; p=Path(sys.argv[1]); "
        "import math; r=json.loads((p/'result.json').read_text()); i=json.loads((p/'run-info.json').read_text()); "
        "assert r.get('status') in ('completed','trivial_optimum_reward_zero','infeasible_direct_depot_path','unsupported_postfilter_small_instance'); "
        "assert i.get('validation',{}).get('verified') is True if r.get('status') in ('completed','trivial_optimum_reward_zero') else True; "
        "d=json.loads(Path(i['source_instance']).read_text()) if i.get('source_instance') else None; "
        "assert d is not None or r.get('status') in ('completed','trivial_optimum_reward_zero'); "
        "dist=math.dist(d['start'],d['end']) if d else 0; budget=float(d['agents'][0]['distance_budget']) if d else 0; "
        "reachable=[t for t in d['tasks'] if math.dist(d['start'],t['position'])+math.dist(t['position'],d['end'])<=budget+1e-9] if d else []; "
        "assert r.get('status')!='infeasible_direct_depot_path' or dist>budget+1e-9; "
        "assert r.get('status')!='unsupported_postfilter_small_instance' or (dist<=budget+1e-9 and len(reachable)<4)"
    )
    return [sys.executable, "-c", code, "{output_dir}"]


def chao_context(row):
    instance = ROOT / row["topicc_input"]
    data = json.loads(instance.read_text())
    points = [data["start"], data["end"], *[task["position"] for task in data["tasks"]]]
    diameter = max(math.dist(a, b) for a in points for b in points)
    budget = sum(agent["distance_budget"] for agent in data["agents"]) / len(data["agents"])
    tref = budget / V_REF
    return instance, data, diameter, tref


def topicc_job(row, regime, alpha, seed=42, seconds=600, variant="TOPICC-full", relay_policy=None, objective_mode=None, extra_flags=(), expected_checkpoints=None, expected_overrides=None):
    instance, data, diameter, tref = chao_context(row)
    radius = alpha * diameter
    ratio = TC_RATIOS[regime]
    tc = "inf" if ratio == "inf" else ratio * tref
    command = [
        sys.executable, str(SCRIPT_DIR / "run_experiment.py"), "--", "--instance", str(instance),
        "--seed", str(seed), "--max-seconds", str(seconds), "--max-evaluations", "1000000000",
        "--max-iterations", "1000000000", "--comm-range", f"{radius:.17g}",
        "--recurrence-bound", str(tc),
    ]
    source = (ROOT / "src/core/application/main.py").read_text()
    available = set()
    for flag in ("--relay-policy", "--objective-mode", "--disable", "--disable-pool-selection", "--disable-ruin-recreate"):
        if flag in source:
            available.add(flag)
    if relay_policy is None and "--relay-policy" in available:
        relay_policy = "full"
    if relay_policy:
        if "--relay-policy" not in available:
            raise ValueError("TOP-ICC CLI does not yet support --relay-policy")
        command.extend(["--relay-policy", relay_policy])
    if objective_mode:
        if "--objective-mode" not in available or objective_mode not in source:
            raise ValueError(f"TOP-ICC CLI does not yet support objective mode {objective_mode}")
        command.extend(["--objective-mode", objective_mode])
    command.extend(extra_flags)
    expected = {"comm_range": radius, "recurrence_bound": "inf" if tc == "inf" else tc}
    if relay_policy:
        expected["relay_policy"] = relay_policy
    if objective_mode:
        expected["objective_mode"] = objective_mode
    expected.update(expected_overrides or {})
    identity_config = {"alpha": alpha, "diameter": diameter, "tref": tref, "tc": tc, "regime": regime, "v_ref": V_REF, "variant": variant, "relay_policy": relay_policy, "objective_mode": objective_mode, "extra_flags": list(extra_flags)}
    job = {
        "kind": "topicc", "experiment": "E1", "variant": variant, "instance_id": row["id"],
        "instance": str(instance), "instance_sha256": sha256(instance), "source_sha256": row["source_sha256"],
        "seed": seed, "revision": git_revision(), "config": identity_config,
        "expected_config": expected, "time_limit_seconds": seconds,
        "watchdog_timeout_seconds": seconds + 600, "command": command,
        "validation_command": validator_icc(), "expected_checkpoints": list(expected_checkpoints or ()),
        "regime": regime, "alpha": alpha, "radius": radius, "tref": tref, "tc": tc,
    }
    return job


def topcc_job(row, method, alpha, seed=42, seconds=600):
    instance, data, diameter, tref = chao_context(row)
    radius = alpha * diameter
    cc_python = TOPCC_ROOT / ".venv/bin/python"
    command = [
        str(cc_python), str(SCRIPT_DIR / "topcc_baseline/comparison_runner.py"), "--instance", str(instance),
        "--output-dir", "{output_dir}", "--topicc-root", str(ROOT), "--max-seconds", str(seconds),
        "--seed", str(seed), "--speed", str(V_REF), "--comm-range", f"{radius:.17g}",
    ]
    if method in {"TOPCC-matched", "TOPCC-matched-reward-only"}:
        command.append("--matched")
    if method == "TOPCC-matched-reward-only":
        command.append("--reward-only")
    revision = git_revision(TOPCC_ROOT)
    return {
        "kind": "generic", "experiment": "E3", "variant": method, "instance_id": row["id"],
        "instance": str(instance), "instance_sha256": sha256(instance), "source_sha256": row["source_sha256"],
        "seed": seed, "revision": revision,
        "config": {"alpha": alpha, "radius": radius, "v_ref": V_REF, "seconds": seconds, "matched": method in {"TOPCC-matched", "TOPCC-matched-reward-only"}, "objective_mode": "reward_only" if method == "TOPCC-matched-reward-only" else None},
        "time_limit_seconds": seconds, "watchdog_timeout_seconds": seconds + 600,
        "command": command, "required_artifacts": ["result.json", "run-info.json", "run.log", "reproduce.sh", "README.md"],
        "validation_command": validator_topcc(), "regime": method, "alpha": alpha, "radius": radius,
    }


def sisr_job(row, seed=42, seconds=600):
    instance, data, diameter, tref = chao_context(row)
    command = [
        sys.executable, str(SCRIPT_DIR / "run_sisr_top.py"), "--instance", str(instance),
        "--output-dir", "{output_dir}",
        "--seed", str(seed), "--time-limit-seconds", str(seconds),
    ]
    source_dir = ROOT / "baselines/sisr-top/source"
    if (source_dir / ".git").is_dir():
        command.extend(["--source-dir", str(source_dir)])
    return {
        "kind": "generic", "experiment": "E2", "variant": "SISR-TOP", "instance_id": row["id"],
        "instance": str(instance), "instance_sha256": sha256(instance), "source_sha256": row["source_sha256"],
        "seed": seed, "revision": SISR_COMMIT, "config": {"seed": seed, "seconds": seconds},
        "time_limit_seconds": seconds, "watchdog_timeout_seconds": seconds + 900, "command": command,
        "required_artifacts": ["result.json", "events.jsonl", "run-info.json", "run.log", "neighborhood.log", "reproduce.sh", "README.md"],
        "validation_command": validator_sisr(), "regime": "TOP", "alpha": None,
    }
