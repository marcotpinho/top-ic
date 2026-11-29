"""Plan and run the staged Chao TOP-ICC campaign."""

import argparse
import csv
import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
JOBS = SCRIPTS / "chao_campaign_jobs.py"
DATASET = ROOT / "results/manifests/chao-dataset.json"
INVENTORY = ROOT / "results/manifests/chao-inventory.csv"
PILOT_SELECTION = ROOT / "results/manifests/chao-pilot.json"
TEMPORAL_SELECTION = ROOT / "results/manifests/chao-temporal-sample.json"
TOPCC_ROOT = ROOT.parent / "top-cc-comparison-20261116"
SISR_COMMIT = "90e1f7d8a2cb45447a8ad82f33515cc339f523e2"
V_REF = 3.0
TC_RATIOS = {"C0": 0.0, "C1": 0.10, "C2": 0.25, "C3": 0.50, "Off": "inf"}
ALPHAS = (0.10, 0.25, 0.50)
CHECKPOINTS_600 = (1, 10, 30, 60, 120, 300, 600)
CHECKPOINTS_3600 = CHECKPOINTS_600 + (1800, 3600)
SEEDS = (42, 19, 31, 53, 71)
STAGES = ("pilot", "wide", "baselines", "confirmatory", "controlled", "extended", "e4", "e6", "temporal", "postprocess")
REDUCED_GATE_LABEL = "chao-campaign-reduced-p4"


def utc_now():
    return datetime.now(UTC).isoformat()


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temporary.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")
    temporary.replace(path)


def git_revision(cwd=ROOT):
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=cwd, text=True).strip()


def read_inventory():
    with INVENTORY.open(newline="") as handle:
        rows = list(csv.DictReader(handle))
    if len(rows) != 387:
        raise ValueError(f"expected 387 Chao instances, found {len(rows)}")
    return rows


def validate_inventory():
    dataset = json.loads(DATASET.read_text())
    rows = read_inventory()
    if dataset.get("instance_count") != len(rows) or len(dataset.get("records", [])) != len(rows):
        raise ValueError("dataset JSON and CSV inventory counts differ")
    for row in rows:
        path = ROOT / row["topicc_input"]
        if not path.is_file() or sha256(path) != row["topicc_input_sha256"]:
            raise ValueError(f"TOP-ICC input hash mismatch for {row['id']}")
        data = json.loads(path.read_text())
        if data.get("budget_unit") != "distance":
            raise ValueError(f"non-geometric Chao input: {row['id']}")
    pilot = json.loads(PILOT_SELECTION.read_text())
    if len(pilot.get("records", [])) != 18:
        raise ValueError("pilot selection must contain 18 deterministic instances")
    return rows


def mode_paths(mode, label):
    if mode == "real":
        base = ROOT / "results/manifests"
    else:
        base = ROOT / "results/validation" / label
    return base, base / "campaign-state.json"


def load_state(mode, label):
    _, path = mode_paths(mode, label)
    if path.exists():
        state = json.loads(path.read_text())
        if state.get("mode") != mode:
            raise ValueError(f"state file belongs to {state.get('mode')} mode")
        return state
    return {"schema_version": 1, "mode": mode, "validation_label": label, "created_utc": utc_now(), "stages": {}}


def save_state(mode, label, state):
    _, path = mode_paths(mode, label)
    state["updated_utc"] = utc_now()
    atomic_json(path, state)


def manifest_path(mode, label, stage):
    base, _ = mode_paths(mode, label)
    folder = base / "manifests" if mode != "real" else base
    folder.mkdir(parents=True, exist_ok=True)
    name = "chao-pilot-jobs.json" if mode == "real" and stage == "pilot" else f"chao-{stage}.json"
    return folder / name


def validator_icc():
    code = (
        "import json,sys; from pathlib import Path; sys.path.insert(0,'scripts'); "
        "from campaign_validate import validate; p=Path(sys.argv[1]); d=json.loads((p/'result.json').read_text()); "
        "v=validate(p/'result.json'); assert v['validated_count']==len(d.get('front',[])); "
        "assert v['feasible_count']==v['validated_count']"
    )
    return [sys.executable, "-c", code, "{output_dir}"]


def validator_topcc():
    code = (
        "import json,sys; from pathlib import Path; sys.path.insert(0,'scripts'); "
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
        sys.executable, "scripts/run_experiment.py", "--", "--instance", str(instance),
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
        str(cc_python), str(TOPCC_ROOT / "comparison_runner.py"), "--instance", str(instance),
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
        sys.executable, "scripts/run_sisr_top.py", "--instance", str(instance),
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


def dedupe(jobs):
    import chao_campaign_jobs as job_runner
    unique = {}
    for job in jobs:
        key = job_runner.stable_job_id(job)
        unique.setdefault(key, job)
    return list(unique.values())


def build_pilot(mode="real", label="", reduced_seconds=60):
    selected = json.loads(PILOT_SELECTION.read_text())["records"]
    inventory = {row["id"]: row for row in read_inventory()}
    rows = [{**inventory[row["id"]], **row} for row in selected]
    alphas = ALPHAS
    seconds = 60
    if mode != "real":
        rows = rows[:1]
        alphas = (0.25,)
        seconds = reduced_seconds
    jobs = []
    for row in rows:
        for alpha in alphas:
            for regime in TC_RATIOS:
                job = topicc_job(row, regime, alpha, 42, seconds, expected_checkpoints=(1,) if mode != "real" else (1, 10, 30, 60))
                job["pilot_sample"] = "main"
                jobs.append(job)
    sample = rows[0]
    if mode == "real":
        for regime in TC_RATIOS:
            job = topicc_job(sample, regime, 0.25, 42, 600, expected_checkpoints=CHECKPOINTS_600)
            job["pilot_sample"] = "600s_validation"
            jobs.append(job)
    return {"schema_version": 1, "mode": mode, "validation_label": label if mode != "real" else None, "stage": "pilot", "protocol": {"pilot_instances": [row["id"] for row in rows], "alphas": list(alphas), "regimes": TC_RATIOS, "v_ref": V_REF, "seconds": seconds, "600s_sample_instance": sample["id"] if mode == "real" else None}, "jobs": dedupe(jobs)}


def load_frozen(mode="real", label=""):
    path = ROOT / "results/manifests/chao-frozen-parameters.json" if mode == "real" else mode_paths(mode, label)[0] / "frozen-parameters.json"
    if not path.exists():
        raise ValueError("pilot parameters have not been frozen")
    config = json.loads(path.read_text())
    if config.get("protocol_hash") != protocol_hash():
        raise ValueError("frozen parameters do not match the current approved protocol")
    return config


def protocol_hash():
    payload = {"dataset": sha256(DATASET), "inventory": sha256(INVENTORY), "pilot": sha256(PILOT_SELECTION), "v_ref": V_REF, "tc_ratios": TC_RATIOS, "alpha_candidates": ALPHAS}
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def alpha_metrics_from_pilot(mode="real", label=""):
    import chao_campaign_jobs as job_runner
    manifest = json.loads(manifest_path(mode, label, "pilot").read_text())
    inventory = {row["id"]: row for row in json.loads(PILOT_SELECTION.read_text())["records"]}
    alphas = sorted({job["alpha"] for job in manifest["jobs"] if job.get("pilot_sample") == "main"})
    by_alpha = {alpha: [] for alpha in alphas}
    exclusions = {alpha: [] for alpha in alphas}
    resolved = {}
    ledger_root = ROOT / "results/manifests" if mode == "real" else ROOT / "results/validation" / label / "manifests"
    ledger_path = ledger_root / "job-ledger.json"
    ledger = json.loads(ledger_path.read_text()).get("jobs", {}) if ledger_path.exists() else {}
    def evidence(job):
        job.update(mode=mode, validation_label=label if mode != "real" else None)
        import chao_campaign_jobs as runner
        record = ledger.get(runner.stable_job_id(job), {})
        if record.get("status") != "completed":
            return None, f"job status {record.get('status', 'missing')}"
        output = Path(record.get("artifact_dir", ""))
        complete, error = runner.validate_complete(job, output)
        return (output if complete else None), (None if complete else error)
    for job in manifest["jobs"]:
        if job.get("pilot_sample") != "main" or job["regime"] not in {"Off", "C2"}:
            continue
        c2_job = next((candidate for candidate in manifest["jobs"] if candidate["instance_id"] == job["instance_id"] and candidate["alpha"] == job["alpha"] and candidate["regime"] == "C2" and candidate["time_limit_seconds"] == job["time_limit_seconds"]), None)
        if job["regime"] == "C2":
            continue
        instance = inventory[job["instance_id"]]
        if not c2_job:
            exclusions[job["alpha"]].append({"instance": job["instance_id"], "reason": "paired C2 job missing"})
            continue
        c2_bound = c2_job["tc"]
        output, problem = evidence(job)
        if output is None:
            exclusions[job["alpha"]].append({"instance": job["instance_id"], "reason": problem or "Off job incomplete"})
            continue
        result = json.loads((output / "result.json").read_text())
        incumbent = result.get("best_feasible_incumbent")
        if not incumbent:
            exclusions[job["alpha"]].append({"instance": job["instance_id"], "reason": "no viable Off incumbent"})
            continue
        peak = incumbent.get("peak_staleness")
        if peak is None:
            exclusions[job["alpha"]].append({"instance": job["instance_id"], "reason": "Off incumbent lacks observed Amax"})
            continue
        by_alpha[job["alpha"]].append({"instance": job["instance_id"], "off_peak_staleness": peak, "c2_bound": c2_bound, "exceeds_c2": peak > c2_bound})
    scores = []
    expected_count = len(manifest["protocol"]["pilot_instances"])
    minimum_viable = max(1, math.ceil(expected_count / 2))
    for alpha in alphas:
        values = by_alpha[alpha]
        fraction = sum(row["exceeds_c2"] for row in values) / len(values) if values else None
        scores.append({"alpha": alpha, "fraction_off_viable_exceeds_c2": fraction, "off_viable_count": len(values), "off_expected_count": expected_count, "coverage": len(values) / expected_count, "minimum_viable_count": minimum_viable, "eligible": len(values) >= minimum_viable, "exclusions": exclusions[alpha], "observations": values})
    if not any(score["eligible"] for score in scores):
        raise ValueError(f"no alpha has the minimum viable Off coverage ({minimum_viable}/{expected_count}); exclusions are recorded and missing values were not imputed")
    return scores


def freeze_parameters(mode="real", label=""):
    scores = alpha_metrics_from_pilot(mode, label)
    tie_order = {alpha: index for index, alpha in enumerate((0.25, 0.10, 0.50))}
    chosen = min((score for score in scores if score["eligible"]), key=lambda row: (abs(row["fraction_off_viable_exceeds_c2"] - 0.5), tie_order[row["alpha"]]))
    value = {
        "schema_version": 1, "created_utc": utc_now(), "alpha": chosen["alpha"],
        "selection_rule": "minimize absolute distance of fraction of viable Off incumbents with observed Amax > C2 bound from 0.5; ties 0.25, 0.10, 0.50",
        "alpha_scores": scores, "v_ref": V_REF, "tc_ratios": TC_RATIOS,
        "tref_rule": "mean per-agent distance budget / 3 units per second",
        "protocol_hash": protocol_hash(), "pilot_manifest_sha256": sha256(manifest_path(mode, label, "pilot")), "mode": mode,
        "status": "frozen",
    }
    path = ROOT / "results/manifests/chao-frozen-parameters.json" if mode == "real" else mode_paths(mode, label)[0] / "frozen-parameters.json"
    if path.exists():
        current = json.loads(path.read_text())
        for field in ("alpha", "selection_rule", "alpha_scores", "protocol_hash"):
            if current.get(field) != value.get(field):
                raise ValueError("frozen parameters already exist and differ; refusing to overwrite")
        return current
    atomic_json(path, value)
    return value


def build_wide(mode="real", label="", seconds=600, rows=None):
    frozen = load_frozen(mode, label)
    rows = rows or read_inventory()
    alpha = frozen["alpha"]
    jobs = []
    for row in rows:
        for regime in TC_RATIOS:
            jobs.append(topicc_job(row, regime, alpha, 42, seconds, expected_checkpoints=CHECKPOINTS_600 if seconds >= 600 else (1,)))
    return {"schema_version": 1, "mode": mode, "validation_label": label if mode != "real" else None, "stage": "wide", "frozen_parameters": frozen, "unique_job_count": len(dedupe(jobs)), "jobs": dedupe(jobs)}


def build_baselines(mode="real", label="", seconds=600, rows=None):
    frozen = load_frozen(mode, label)
    rows = rows or read_inventory()
    alpha = frozen["alpha"]
    jobs = []
    for row in rows:
        jobs.append(sisr_job(row, 42, seconds))
        jobs.append(topcc_job(row, "TOPCC-native", alpha, 42, seconds))
        jobs.append(topcc_job(row, "TOPCC-matched", alpha, 42, seconds))
    return {"schema_version": 1, "mode": mode, "validation_label": label if mode != "real" else None, "stage": "baselines", "frozen_parameters": frozen, "unique_job_count": len(dedupe(jobs)), "jobs": dedupe(jobs)}


def completed_reward(job, mode="real", label=""):
    import chao_campaign_jobs as job_runner
    normalized = {**job, "mode": mode, "validation_label": label if mode != "real" else None}
    ledger_root = ROOT / "results/manifests" if mode == "real" else ROOT / "results/validation" / label / "manifests"
    ledger = json.loads((ledger_root / "job-ledger.json").read_text()).get("jobs", {}) if (ledger_root / "job-ledger.json").is_file() else {}
    record = ledger.get(job_runner.stable_job_id(normalized), {})
    if record.get("status") != "completed":
        return None
    path = Path(record.get("artifact_dir", "")) / "result.json"
    complete, _ = job_runner.validate_complete(normalized, path.parent)
    if not complete:
        return None
    if not path.is_file():
        return None
    data = json.loads(path.read_text())
    if job["variant"] == "SISR-TOP":
        value = data.get("SolutionStats", {}).get("TotalScore")
        return float(value) if value is not None else None
    if job["variant"].startswith("TOPCC"):
        solutions = data.get("solutions", [])
        values = [row.get("reward") for row in solutions if row.get("budget_valid") and (row.get("constant_connected") or job["variant"] == "TOPCC-native")]
        return float(max(values)) if values else None
    incumbent = data.get("best_feasible_incumbent")
    if incumbent and incumbent.get("reward") is not None:
        return float(incumbent["reward"])
    return None


def select_confirmatory(mode="real", label=""):
    manifest = json.loads(manifest_path(mode, label, "wide").read_text())
    records = json.loads(DATASET.read_text())["records"]
    folder = ROOT / "results/manifests" if mode == "real" else ROOT / "results/validation" / label / "manifests"
    csv_path = folder / "chao-wide-rewards.csv"
    rows = []
    for job in manifest["jobs"]:
        if job.get("variant") != "TOPICC-full" or job.get("regime") not in {"C0", "Off"}:
            continue
        reward = completed_reward(job, mode, label)
        if reward is not None:
            rows.append({"instance_id": job["instance_id"], "regime": job["regime"], "reward": reward})
    with csv_path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=("instance_id", "regime", "reward"))
        writer.writeheader()
        writer.writerows(rows)
    sys.path.insert(0, str(SCRIPTS))
    from chao_campaign_data import select_confirmatory as choose
    selected = choose(records, csv_path)
    value = {"schema_version": 1, "selection_rule": "pre-registered deterministic C0/Off sensitivity quantiles with family/agent diversity; missing rewards excluded and reported", "source_csv": str(csv_path.relative_to(ROOT)), "source_csv_sha256": sha256(csv_path), "selected": selected, "missing_pair_count": sum(1 for record in records if not any(r["instance_id"] == record["id"] and r["regime"] == "C0" and r["reward"] != "" for r in rows) or not any(r["instance_id"] == record["id"] and r["regime"] == "Off" and r["reward"] != "" for r in rows))}
    path = folder / "chao-confirmatory-selection.json"
    if path.exists() and json.loads(path.read_text()) != value:
        raise ValueError("confirmatory selection already exists and differs; refusing to overwrite")
    atomic_json(path, value)
    return value


def build_confirmatory():
    frozen = load_frozen()
    selection = json.loads((ROOT / "results/manifests/chao-confirmatory-selection.json").read_text())
    records = {row["id"]: row for row in read_inventory()}
    jobs = []
    for selected in selection["selected"]:
        row = records[selected["id"]]
        for seed in SEEDS[1:]:
            for regime in TC_RATIOS:
                jobs.append(topicc_job(row, regime, frozen["alpha"], seed, 600, expected_checkpoints=CHECKPOINTS_600))
            jobs.append(sisr_job(row, seed, 600))
            jobs.extend(topcc_job(row, method, frozen["alpha"], seed, 600) for method in ("TOPCC-native", "TOPCC-matched"))
    return {"schema_version": 1, "mode": "real", "stage": "confirmatory", "selection": selection, "jobs": dedupe(jobs)}


def support_flags():
    source = (ROOT / "src/core/application/main.py").read_text()
    return {flag: flag in source for flag in ("--relay-policy", "reward_only", "--disable-pool-selection", "--disable-ruin-recreate", "--communication-repair-rounds", "--disable", "--fixed-velocities", "--disable-free-moves", "--disable-communication-repair", "--disable-pool")}


def real_gates(stage):
    blockers = []
    try:
        validate_inventory()
    except Exception as error:
        blockers.append(f"dataset integrity: {error}")
    branch = subprocess.check_output(["git", "branch", "--show-current"], cwd=ROOT, text=True).strip()
    if branch != "top-icc-vs-top-cc":
        blockers.append(f"expected experimental branch top-icc-vs-top-cc, found {branch}")
    if stage == "pilot" or stage in STAGES[1:]:
        evidence = ROOT / "results/validation/critical-contract-gates.json"
        if not evidence.is_file():
            blockers.append("critical contract validation evidence missing: results/validation/critical-contract-gates.json")
        else:
            data = json.loads(evidence.read_text())
            if data.get("status") != "passed" or data.get("revision") != git_revision():
                blockers.append("critical contract validation evidence is not passed for current revision")
        reduced = ROOT / "results/validation" / REDUCED_GATE_LABEL
        reduced_state = reduced / "campaign-state.json"
        profile = reduced / "resource-profile.json"
        provenance = reduced / "analysis/provenance.json"
        if not reduced_state.is_file():
            blockers.append(f"reduced end-to-end campaign evidence missing: {reduced_state.relative_to(ROOT)}")
        else:
            required_reduced = {"pilot", "wide", "baselines", "confirmatory", "extended", "controlled", "e4", "e6", "temporal", "postprocess"}
            state = json.loads(reduced_state.read_text())
            statuses = state.get("stages", {})
            missing_stages = sorted(stage for stage in required_reduced if statuses.get(stage, {}).get("status") not in {"completed", "completed_with_failures"})
            if missing_stages:
                blockers.append(f"reduced campaign is incomplete: {', '.join(missing_stages)}")
            ledger_path = reduced / "manifests/job-ledger.json"
            if ledger_path.is_file():
                ledger = json.loads(ledger_path.read_text()).get("jobs", {})
                import chao_campaign_jobs as job_runner
                incomplete = []
                for stage_name in required_reduced:
                    stage_file = manifest_path("reduced", REDUCED_GATE_LABEL, stage_name)
                    if not stage_file.is_file():
                        incomplete.append(f"{stage_name}:manifest_missing")
                        continue
                    for job in json.loads(stage_file.read_text()).get("jobs", []):
                        normalized = {**job, "mode": "reduced", "validation_label": REDUCED_GATE_LABEL}
                        job_id = job_runner.stable_job_id(normalized)
                        record = ledger.get(job_id, {})
                        if record.get("status") != "completed" and not scientific_exclusion_certificate(job_id, job, record):
                            incomplete.append(job_id)
                if incomplete:
                    blockers.append(f"reduced campaign has {len(incomplete)} unvalidated or failed jobs in current manifests")
            else:
                blockers.append("reduced campaign job ledger is missing")
        if not profile.is_file():
            blockers.append(f"resource profile comparison missing: {profile.relative_to(ROOT)}")
        else:
            profile_data = json.loads(profile.read_text())
            if profile_data.get("status") != "passed" or not profile_data.get("recommended_workers"):
                blockers.append("resource profile did not produce a recommended worker count")
        if not provenance.is_file():
            blockers.append("reduced end-to-end analysis provenance is missing")
        else:
            provenance_data = json.loads(provenance.read_text())
            if provenance_data.get("mode") != "reduced" or provenance_data.get("validation_label") != REDUCED_GATE_LABEL:
                blockers.append("reduced analysis provenance does not match the required validation label")
    if stage in {"wide", "confirmatory", "extended", "e4", "e6", "temporal", "postprocess"}:
        if not (TOPCC_ROOT / ".venv/bin/python").exists():
            blockers.append("TOP-CC comparison checkout/environment missing")
    if stage in {"baselines", "confirmatory", "extended"}:
        sisr_gate = ROOT / "results/manifests/sisr-preflight.json"
        if not sisr_gate.exists():
            blockers.append("SISR source/build/I-O/anytime preflight not complete")
        elif json.loads(sisr_gate.read_text()).get("status") != "passed":
            blockers.append("SISR preflight did not pass")
    if stage == "e4" and not support_flags()["--relay-policy"]:
        blockers.append("TOP-ICC CLI does not yet implement relay-policy ablations")
    if stage == "controlled" and not support_flags()["reward_only"]:
        blockers.append("TOP-ICC reward_only objective is not supported")
    if stage == "controlled" and not (TOPCC_ROOT / "comparison_runner.py").is_file():
        blockers.append("TOP-CC matched reward-only adapter is unavailable")
    if stage == "e6" and not all(support_flags()[flag] for flag in ("--fixed-velocities", "--disable-free-moves", "--disable-communication-repair", "--disable-pool")):
        blockers.append("TOP-ICC CLI ablation controls are incomplete")
    if stage == "postprocess" and not (SCRIPTS / "chao_campaign_analysis.py").exists():
        blockers.append("E1-E6 analysis/export adapter is not present")
    return blockers


def build_real_stage(stage):
    if stage == "pilot":
        return build_pilot()
    if stage == "wide":
        return build_wide()
    if stage == "baselines":
        return build_baselines()
    if stage == "confirmatory":
        return build_confirmatory()
    if stage == "extended":
        frozen = load_frozen()
        selection = json.loads((ROOT / "results/manifests/chao-confirmatory-selection.json").read_text())
        records = {row["id"]: row for row in read_inventory()}
        jobs = []
        for selected in selection["selected"]:
            row = records[selected["id"]]
            jobs.append(topicc_job(row, "Off", frozen["alpha"], 42, 3600, expected_checkpoints=CHECKPOINTS_3600))
            jobs.append(topicc_job(row, "C0", frozen["alpha"], 42, 3600, expected_checkpoints=CHECKPOINTS_3600))
            jobs.append(sisr_job(row, 42, 3600))
            jobs.append(topcc_job(row, "TOPCC-matched", frozen["alpha"], 42, 3600))
        return {"schema_version": 1, "mode": "real", "stage": stage, "selection": selection, "jobs": dedupe(jobs)}
    if stage == "controlled":
        if not support_flags()["reward_only"]:
            raise ValueError("blocked: TOP-ICC CLI has no exclusive reward_only objective")
        selection = json.loads((ROOT / "results/manifests/chao-confirmatory-selection.json").read_text())
        inventory = {row["id"]: row for row in read_inventory()}
        alpha = load_frozen()["alpha"]
        jobs = []
        for selected in selection["selected"]:
            row = inventory[selected["id"]]
            for seed in SEEDS:
                jobs.append(topicc_job(row, "Off", alpha, seed, 600, variant="TOPICC-reward-only", objective_mode="reward_only", expected_checkpoints=CHECKPOINTS_600))
                jobs.append(topicc_job(row, "C0", alpha, seed, 600, variant="TOPICC-route-only-reward-only", objective_mode="reward_only", extra_flags=("--route-only",), expected_checkpoints=CHECKPOINTS_600))
                jobs.append(topicc_job(row, "Off", alpha, seed, 600, variant="TOPICC-route-only-reward-only", objective_mode="reward_only", extra_flags=("--route-only",), expected_checkpoints=CHECKPOINTS_600))
                jobs.append(topcc_job(row, "TOPCC-matched-reward-only", alpha, seed, 600))
        return {"schema_version": 1, "mode": "real", "stage": stage, "selection": selection, "jobs": dedupe(jobs)}
    if stage == "e4":
        if not support_flags()["--relay-policy"]:
            raise ValueError("blocked: TOP-ICC CLI lacks --relay-policy direct|simultaneous|full")
        selection = json.loads((ROOT / "results/manifests/chao-confirmatory-selection.json").read_text())
        inventory = {row["id"]: row for row in read_inventory()}
        chosen = [inventory[row["id"]] for row in selection["selected"] if int(inventory[row["id"]]["agents"]) >= 3]
        if len(chosen) < 5:
            excluded = {row["id"] for row in chosen}
            extra = [row for row in read_inventory() if int(row["agents"]) >= 3 and row["id"] not in excluded]
            chosen.extend(extra[:min(2, 5 - len(chosen))])
        frozen = load_frozen()
        jobs = []
        for row in chosen:
            for seed in SEEDS:
                for policy in ("direct", "simultaneous", "full"):
                    variant = "TOPICC-full" if policy == "full" else f"TOPICC-E4-{policy}"
                    jobs.append(topicc_job(row, "C2", frozen["alpha"], seed, 600, variant=variant, relay_policy=policy, expected_checkpoints=CHECKPOINTS_600))
        return {"schema_version": 1, "mode": "real", "stage": "e4", "selection": selection, "instance_ids": [row["id"] for row in chosen], "jobs": dedupe(jobs)}
    if stage == "e6":
        if not all(support_flags()[flag] for flag in ("--fixed-velocities", "--disable-free-moves", "--disable-communication-repair", "--disable-pool")):
            raise ValueError("blocked: E6 CLI controls are incomplete")
        selection = json.loads((ROOT / "results/manifests/chao-confirmatory-selection.json").read_text())
        inventory = {row["id"]: row for row in read_inventory()}
        frozen = load_frozen()
        jobs, names_a, names_b = [], ("C0", "C2", "Off"), ("C0", "C2")
        for selected in selection["selected"]:
            row = inventory[selected["id"]]
            for seed in SEEDS:
                for fixed in (False, True):
                    for free in (True, False):
                        flags = [flag for on, flag in ((fixed, "--fixed-velocities"), (not free, "--disable-free-moves")) if on]
                        variant = "TOPICC-full" if not flags else f"TOPICC-E6A-fixed-{int(fixed)}-free-{int(free)}"
                        for regime in names_a:
                            expected = {"free_moves_enabled": free, "optimize_velocities": not fixed}
                            jobs.append(topicc_job(row, regime, frozen["alpha"], seed, 600, variant=variant, extra_flags=flags, expected_checkpoints=CHECKPOINTS_600, expected_overrides=expected if flags else None))
                for repair in (True, False):
                    for pool in (True, False):
                        flags = [flag for on, flag in ((not repair, "--disable-communication-repair"), (not pool, "--disable-pool")) if on]
                        variant = "TOPICC-full" if repair and pool else f"TOPICC-E6B-repair-{int(repair)}-pool-{int(pool)}"
                        for regime in names_b:
                            expected = {"communication_repair_enabled": repair, "pool_enabled": pool, "pool_selection_enabled": pool}
                            jobs.append(topicc_job(row, regime, frozen["alpha"], seed, 600, variant=variant, extra_flags=flags, expected_checkpoints=CHECKPOINTS_600, expected_overrides=expected if flags else None))
        return {"schema_version": 1, "mode": "real", "stage": "e6", "selection": selection, "jobs": dedupe(jobs)}
    if stage == "temporal":
        sample = json.loads(TEMPORAL_SELECTION.read_text())
        frozen = load_frozen()
        jobs = []
        for item in sample["instances"]:
            instance = ROOT / item["path"]
            data = json.loads(instance.read_text())
            positions = [data["start"], data["end"], *[task["position"] for task in data["tasks"]]]
            diameter = max(math.dist(a, b) for a in positions for b in positions)
            tref = sum(item["time_budgets"]) / len(item["time_budgets"])
            radius = frozen["alpha"] * diameter
            for regime, ratio in TC_RATIOS.items():
                tc = "inf" if ratio == "inf" else ratio * tref
                command = [sys.executable, "scripts/run_experiment.py", "--", "--instance", str(instance), "--seed", "42", "--max-seconds", "600", "--max-evaluations", "1000000000", "--max-iterations", "1000000000", "--comm-range", f"{radius:.17g}", "--recurrence-bound", str(tc)]
                jobs.append({"kind": "topicc", "variant": "TOPICC-temporal-full", "instance_id": item["id"], "instance": str(instance), "instance_sha256": sha256(instance), "seed": 42, "revision": git_revision(), "config": {"regime": regime, "alpha": frozen["alpha"], "diameter": diameter, "tref_seconds": tref, "tref_rule": "mean explicit temporal budget in seconds; no Chao conversion"}, "expected_config": {"comm_range": radius, "recurrence_bound": "inf" if tc == "inf" else tc}, "time_limit_seconds": 600, "watchdog_timeout_seconds": 1200, "command": command, "validation_command": validator_icc(), "expected_checkpoints": CHECKPOINTS_600, "regime": regime, "alpha": frozen["alpha"], "radius": radius, "tref": tref, "tc": tc, "temporal": True})
        return {"schema_version": 1, "mode": "real", "stage": "temporal", "sample": sample, "jobs": dedupe(jobs)}
    if stage == "postprocess":
        return {"schema_version": 1, "mode": "real", "stage": "postprocess", "jobs": []}
    raise ValueError(f"unknown stage {stage}")


def save_manifest(mode, label, stage, manifest):
    path = manifest_path(mode, label, stage)
    if path.exists():
        existing = json.loads(path.read_text())
        if existing != manifest:
            old_jobs = [dict(row) for row in existing.get("jobs", [])]
            new_jobs = [dict(row) for row in manifest.get("jobs", [])]
            for job in old_jobs + new_jobs:
                job.pop("revision", None)
            comparable_old = {key: value for key, value in existing.items() if key != "jobs"}
            comparable_new = {key: value for key, value in manifest.items() if key != "jobs"}
            revisions_changed_only = old_jobs == new_jobs and comparable_old == comparable_new and {row.get("revision") for row in existing.get("jobs", [])} != {row.get("revision") for row in manifest.get("jobs", [])}
            if not revisions_changed_only:
                raise ValueError(f"manifest {path} already exists with different contents; refusing to overwrite")
            old_revision = str(next(iter({row.get("revision") for row in existing.get("jobs", [])}), "unknown"))
            archive = path.with_name(f"{path.stem}-revision-{old_revision[:8]}{path.suffix}")
            if not archive.exists():
                atomic_json(archive, existing)
            old_ledger = path.with_name(f"{path.stem}-ledger.json")
            archive_ledger = path.with_name(f"{path.stem}-revision-{old_revision[:8]}-ledger.json")
            if old_ledger.is_file() and not archive_ledger.exists():
                archive_ledger.write_bytes(old_ledger.read_bytes())
            atomic_json(path, manifest)
    else:
        atomic_json(path, manifest)
    return path


def reduced_rows():
    inventory = {row["id"]: row for row in read_inventory()}
    candidates = sorted((row for row in read_inventory() if int(row["agents"]) >= 3), key=lambda row: (int(row["vertices"]), row["id"]))
    return [inventory[row["id"]] for row in candidates[:5]]


def build_reduced_stage(stage, label):
    rows = reduced_rows()
    if stage == "pilot":
        return build_pilot("reduced", label, 2)
    if stage == "wide":
        return build_wide("reduced", label, 2, rows)
    if stage == "baselines":
        return build_baselines("reduced", label, 2, rows)
    if stage == "confirmatory":
        selection_path = mode_paths("reduced", label)[0] / "manifests/chao-confirmatory-selection.json"
        selection = json.loads(selection_path.read_text())
        by_id = {row["id"]: row for row in rows}
        jobs = []
        for chosen in selection["selected"]:
            row = by_id[chosen["id"]]
            for regime in TC_RATIOS:
                jobs.append(topicc_job(row, regime, load_frozen("reduced", label)["alpha"], 19, 2, expected_checkpoints=(1,)))
            jobs.extend((sisr_job(row, 19, 2), topcc_job(row, "TOPCC-native", load_frozen("reduced", label)["alpha"], 19, 2), topcc_job(row, "TOPCC-matched", load_frozen("reduced", label)["alpha"], 19, 2)))
        return {"schema_version": 1, "mode": "reduced", "validation_label": label, "stage": stage, "selection": selection, "jobs": dedupe(jobs)}
    if stage == "extended":
        selection_path = mode_paths("reduced", label)[0] / "manifests/chao-confirmatory-selection.json"
        selection = json.loads(selection_path.read_text())
        by_id = {row["id"]: row for row in rows}
        alpha = load_frozen("reduced", label)["alpha"]
        jobs = []
        for chosen in selection["selected"]:
            row = by_id[chosen["id"]]
            for regime in ("C0", "Off"):
                jobs.append(topicc_job(row, regime, alpha, 42, 10, expected_checkpoints=(1, 10)))
        return {"schema_version": 1, "mode": "reduced", "validation_label": label, "stage": stage, "selection": selection, "time_limit_seconds": 10, "expected_checkpoints": [1, 10], "jobs": dedupe(jobs)}
    if stage == "controlled":
        alpha = load_frozen("reduced", label)["alpha"]
        jobs = []
        for row in rows:
            jobs.extend((
                topicc_job(row, "Off", alpha, 42, 2, variant="TOPICC-reward-only", objective_mode="reward_only", expected_checkpoints=(1,)),
                topicc_job(row, "C0", alpha, 42, 2, variant="TOPICC-route-only-reward-only", objective_mode="reward_only", extra_flags=("--route-only",), expected_checkpoints=(1,)),
                topcc_job(row, "TOPCC-matched-reward-only", alpha, 42, 2),
            ))
        return {"schema_version": 1, "mode": "reduced", "validation_label": label, "stage": stage, "jobs": dedupe(jobs)}
    if stage == "e4":
        alpha = load_frozen("reduced", label)["alpha"]
        jobs = []
        for row in rows:
            for policy in ("direct", "simultaneous", "full"):
                variant = "TOPICC-full" if policy == "full" else f"TOPICC-E4-{policy}"
                jobs.append(topicc_job(row, "C2", alpha, 42, 2, variant=variant, relay_policy=policy, expected_checkpoints=(1,)))
        return {"schema_version": 1, "mode": "reduced", "validation_label": label, "stage": stage, "jobs": dedupe(jobs)}
    if stage == "e6":
        alpha = load_frozen("reduced", label)["alpha"]
        jobs = []
        for row in rows:
            for fixed in (False, True):
                for free in (True, False):
                    flags = tuple(flag for enabled, flag in ((fixed, "--fixed-velocities"), (not free, "--disable-free-moves")) if enabled)
                    variant = f"TOPICC-E6A-fixed-{int(fixed)}-free-{int(free)}"
                    for regime in ("C0", "C2", "Off"):
                        expected = {"free_moves_enabled": free, "optimize_velocities": not fixed}
                        jobs.append(topicc_job(row, regime, alpha, 42, 2, variant="TOPICC-full" if not flags else variant, extra_flags=flags, expected_checkpoints=(1,), expected_overrides=expected if flags else None))
            for repair in (True, False):
                for pool in (True, False):
                    flags = tuple(flag for enabled, flag in ((not repair, "--disable-communication-repair"), (not pool, "--disable-pool")) if enabled)
                    variant = f"TOPICC-E6B-repair-{int(repair)}-pool-{int(pool)}"
                    for regime in ("C0", "C2"):
                        expected = {"communication_repair_enabled": repair, "pool_enabled": pool, "pool_selection_enabled": pool}
                        jobs.append(topicc_job(row, regime, alpha, 42, 2, variant="TOPICC-full" if not flags else variant, extra_flags=flags, expected_checkpoints=(1,), expected_overrides=expected if flags else None))
        return {"schema_version": 1, "mode": "reduced", "validation_label": label, "stage": stage, "jobs": dedupe(jobs)}
    if stage == "temporal":
        sample = json.loads(TEMPORAL_SELECTION.read_text())
        jobs = []
        for item in sample["instances"]:
            instance = ROOT / item["path"]
            data = json.loads(instance.read_text())
            points = [data["start"], data["end"], *[task["position"] for task in data["tasks"]]]
            diameter = max(math.dist(a, b) for a in points for b in points)
            tref = sum(item["time_budgets"]) / len(item["time_budgets"])
            radius = load_frozen("reduced", label)["alpha"] * diameter
            for regime, ratio in TC_RATIOS.items():
                tc = "inf" if ratio == "inf" else ratio * tref
                command = [sys.executable, "scripts/run_experiment.py", "--", "--instance", str(instance), "--seed", "42", "--max-seconds", "2", "--max-evaluations", "1000000000", "--max-iterations", "1000000000", "--comm-range", f"{radius:.17g}", "--recurrence-bound", str(tc)]
                jobs.append({"kind": "topicc", "experiment": "E5", "variant": "TOPICC-temporal-full", "instance_id": item["id"], "instance": str(instance), "instance_sha256": sha256(instance), "seed": 42, "revision": git_revision(), "config": {"regime": regime, "alpha": load_frozen("reduced", label)["alpha"], "diameter": diameter, "tref_seconds": tref}, "expected_config": {"comm_range": radius, "recurrence_bound": "inf" if tc == "inf" else tc}, "time_limit_seconds": 2, "watchdog_timeout_seconds": 602, "command": command, "validation_command": validator_icc(), "expected_checkpoints": [1], "regime": regime, "alpha": load_frozen("reduced", label)["alpha"], "radius": radius, "tref": tref, "tc": tc, "temporal": True})
        return {"schema_version": 1, "mode": "reduced", "validation_label": label, "stage": stage, "sample": sample, "jobs": dedupe(jobs)}
    if stage == "postprocess":
        return {"schema_version": 1, "mode": "reduced", "validation_label": label, "stage": stage, "jobs": []}
    raise ValueError(f"reduced workflow does not include stage {stage}")


def prerequisites(mode, label, stage, state):
    if stage == "pilot":
        return []
    if stage == "postprocess":
        required_stages = ("wide", "baselines", "confirmatory", "controlled", "e4", "e6", "temporal")
        return [f"dependency {name} must be completed" for name in required_stages if state["stages"].get(name, {}).get("status") not in {"completed", "completed_with_failures"}]
    required = {
        "wide": ("frozen", "frozen"), "confirmatory": ("wide", "completed"),
        "baselines": ("wide", "completed"), "controlled": ("confirmatory", "completed"),
        "extended": ("confirmatory", "completed"), "e4": ("confirmatory", "completed"),
        "e6": ("confirmatory", "completed"), "temporal": ("confirmatory", "completed"),
    }.get(stage)
    if not required:
        return []
    name, status = required
    if name == "frozen":
        if state["stages"].get("pilot", {}).get("status") not in {"completed", "completed_with_failures"}:
            return ["dependency pilot must be completed before freeze"]
        try:
            load_frozen(mode, label)
        except Exception as error:
            return [str(error)]
        return []
    elif state["stages"].get(name, {}).get("status") not in ({"completed", "completed_with_failures"} if status == "completed" else {status}):
        return [f"dependency {name} must be {status}"]
    return []


def run_job_manifest(path, workers, attempts):
    command = [sys.executable, str(JOBS), str(path), "--max-workers", str(workers), "--max-attempts", str(attempts)]
    return subprocess.run(command, cwd=ROOT, check=False).returncode


def retry_selection(mode, label, stage):
    import chao_campaign_jobs as job_runner
    manifest = json.loads(manifest_path(mode, label, stage).read_text())
    ledger_root = ROOT / "results/manifests" if mode == "real" else ROOT / "results/validation" / label / "manifests"
    ledger_path = ledger_root / "job-ledger.json"
    ledger = json.loads(ledger_path.read_text()).get("jobs", {}) if ledger_path.is_file() else {}
    retry, terminal = [], []
    for job in manifest.get("jobs", []):
        normalized = {**job, "mode": mode, "validation_label": label if mode != "real" else None}
        job_id = job_runner.stable_job_id(normalized)
        record = ledger.get(job_id, {})
        if record.get("status") == "completed":
            continue
        certificate = scientific_exclusion_certificate(job_id, job, record)
        if certificate:
            terminal.append({"job_id": job_id, "status": "certified_scientific_infeasibility", "reason": "depot lower bound exceeds every agent distance budget", "certificate": certificate})
            continue
        artifact = Path(record.get("artifact_dir", ""))
        result_path = artifact / "result.json"
        result = json.loads(result_path.read_text()) if result_path.is_file() else {}
        scientific_statuses = {"infeasible_direct_depot_path", "unsupported_postfilter_small_instance", "trivial_optimum_reward_zero"}
        if record.get("status") == "failed" and result.get("status") in scientific_statuses:
            terminal.append({"job_id": job_id, "status": result["status"], "reason": result.get("reason")})
            continue
        retry.append(job)
    return manifest, retry, terminal, ledger


def scientific_exclusion_certificate(job_id, job, record):
    if record.get("status") != "failed":
        return None
    certificates = ROOT / "results/validation/chao-campaign-real-certificates"
    for path in certificates.glob("*/certificate.json"):
        try:
            certificate = json.loads(path.read_text())
            if certificate.get("classification") != "certified_scientific_infeasibility" or certificate.get("job_id") != job_id:
                continue
            instance = Path(job["instance"])
            if not instance.is_absolute():
                instance = ROOT / instance
            if certificate.get("instance_sha256") != sha256(instance):
                continue
            data = json.loads(instance.read_text())
            direct_distance = math.dist(data["start"], data["end"])
            budgets = [float(agent["distance_budget"]) for agent in data["agents"]]
            if not all(direct_distance > budget for budget in budgets):
                continue
            attempts = record.get("attempts", [])
            certified_attempts = {row.get("attempt"): row for row in certificate.get("attempts", [])}
            if len(attempts) != len(certified_attempts):
                continue
            valid = True
            for attempt in attempts:
                certified = certified_attempts.get(attempt.get("attempt"))
                if not certified or attempt.get("status") != "failed" or certified.get("result_status") != "no_known_feasible_seed":
                    valid = False
                    break
                result = Path(attempt.get("artifact_dir", "")) / "result.json"
                if not result.is_file() or sha256(result) != certified.get("result_sha256"):
                    valid = False
                    break
                if json.loads(result.read_text()).get("status") != "no_known_feasible_seed":
                    valid = False
                    break
            if valid:
                return str(path.relative_to(ROOT))
        except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
            continue
    return None


def available_workers(requested=None, mode="real", label=""):
    count = requested or (os.cpu_count() or 1)
    if requested is None:
        profile = ROOT / "results/validation" / REDUCED_GATE_LABEL / "resource-profile.json"
        if profile.is_file():
            try:
                count = min(count, int(json.loads(profile.read_text())["recommended_workers"]))
            except (KeyError, ValueError, json.JSONDecodeError):
                pass
    cap = os.environ.get("CHAO_CAMPAIGN_MAX_WORKERS")
    return min(count, int(cap)) if cap else count


def ensure_pilot_readme(mode="real", label=""):
    output = ROOT / "results/pilot" if mode == "real" else ROOT / "results/validation" / label / "pilot"
    output.mkdir(parents=True, exist_ok=True)
    readme = output / "README.md"
    if readme.exists():
        return readme
    template = (ROOT / "docs/templates/README.md").read_text()
    template = template.replace("{MAP_NAME}", "Chao pilot aggregate").replace("{RUN_LABEL}", "registered calibration")
    import re
    template = re.sub(r"\{[A-Z_]+\}", "not applicable to an aggregate pilot report", template)
    command = f".venv/bin/python scripts/chao_campaign.py --mode {mode} --label {label} run-all"
    template += f"\n\nReproduction command: `{command}`. The pilot report is generated asynchronously from pilot artifacts and does not gate the broad campaign.\n"
    readme.write_text(template)
    return readme


def launch_pilot_report(mode="real", label=""):
    report_dir = ROOT / "results/pilot" if mode == "real" else ROOT / "results/validation" / label / "pilot"
    report_dir.mkdir(parents=True, exist_ok=True)
    readme = ensure_pilot_readme(mode, label)
    report = report_dir / "analysis.md"
    status_path = report_dir / "analysis-status.json"
    if report.is_file() and report.stat().st_size:
        return {"status": "already_present", "report": str(report.relative_to(ROOT))}
    if status_path.is_file():
        status = json.loads(status_path.read_text())
        if status.get("pid"):
            process = subprocess.run(["ps", "-o", "command=", "-p", str(status["pid"])], capture_output=True, text=True)
            if process.returncode == 0 and "chao_pilot_report_monitor" in process.stdout:
                return {"status": "running", "pid": status["pid"], "report": str(report.relative_to(ROOT))}
    codex = shutil.which("codex") or str(Path.home() / ".local/bin/codex")
    if not Path(codex).is_file():
        atomic_json(status_path, {"status": "unavailable", "error": "codex CLI not found", "updated_utc": utc_now()})
        return {"status": "unavailable"}
    base, _ = mode_paths(mode, label)
    manifest_folder = base / "manifests" if mode != "real" else base
    frozen = base / "frozen-parameters.json" if mode != "real" else ROOT / "results/manifests/chao-frozen-parameters.json"
    dataset_manifest = ROOT / "results/manifests/chao-pilot.json"
    pilot_manifest = manifest_path(mode, label, "pilot")
    ledger = manifest_folder / "job-ledger.json"
    prompt = (
        "Return only a concise Markdown pilot report as your final response. Do not write files or modify the workspace. "
        f"Read these exact inputs: {dataset_manifest.relative_to(ROOT)}, {pilot_manifest.relative_to(ROOT)}, "
        f"{frozen.relative_to(ROOT)}, and {ledger.relative_to(ROOT)}. For each completed job, follow its artifact_dir "
        "in the ledger and inspect the validated result.json there. Include the SHA-256 of the pilot manifest and frozen config. "
        "Report coverage, failures/missing pairs, first feasible time, reward and observed Amax summaries, the calibration "
        "rule/eligibility denominator and limitations. Preserve failed and missing jobs; never impute them."
    )
    command = [codex, "exec", "-m", "gpt-6.2-astra", "--sandbox", "read-only", "--ephemeral", "--json", prompt]
    log_path = report_dir / "astra-exec.jsonl"
    monitor = (
        "marker='chao_pilot_report_monitor'; import json,subprocess,sys; cmd=json.loads(sys.argv[1]); log=sys.argv[2]; out=sys.argv[3]; status=sys.argv[4]; "
        "p=subprocess.run(cmd,cwd=sys.argv[5],capture_output=True,text=True); open(log,'w').write(p.stdout+'\\n'+p.stderr); "
        "messages=[]; "
        "[(messages.append(x['item'].get('text',''))) for line in p.stdout.splitlines() for x in [json.loads(line)] if x.get('type')=='item.completed' and x.get('item',{}).get('type')=='agent_message']; "
        "report=messages[-1] if messages else ''; open(out,'w').write(report+'\\n' if report else ''); "
        "open(status,'w').write(json.dumps({'status':'completed' if p.returncode==0 and report else 'failed','exit_code':p.returncode,'report_written':bool(report)}))"
    )
    try:
        process = subprocess.Popen([sys.executable, "-c", monitor, json.dumps(command), str(log_path), str(report), str(status_path), str(ROOT)], cwd=ROOT, start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError as error:
        atomic_json(status_path, {"status": "launch_failed", "error": str(error), "updated_utc": utc_now()})
        return {"status": "launch_failed", "error": str(error)}
    value = {"status": "running", "pid": process.pid, "command": command, "report": str(report.relative_to(ROOT)), "log": str(log_path.relative_to(ROOT)), "readme": str(readme.relative_to(ROOT)), "started_utc": utc_now()}
    atomic_json(status_path, value)
    return value


def stage_run(mode, label, stage, action, workers):
    state = load_state(mode, label)
    prior_stage_status = state["stages"].get(stage, {}).get("status")
    blockers = prerequisites(mode, label, stage, state)
    if blockers:
        raise ValueError("stage gate blocked: " + "; ".join(blockers))
    blockers = real_gates(stage) if mode == "real" else []
    if blockers and action == "run":
        raise ValueError("real-run gate blocked: " + "; ".join(blockers))
    if stage == "confirmatory":
        selection_path = mode_paths(mode, label)[0] / "manifests/chao-confirmatory-selection.json" if mode != "real" else ROOT / "results/manifests/chao-confirmatory-selection.json"
        if not selection_path.exists():
            select_confirmatory(mode, label)
    if mode == "real":
        manifest = build_real_stage(stage)
    else:
        manifest = build_reduced_stage(stage, label)
    path = save_manifest(mode, label, stage, manifest)
    entry = state["stages"].setdefault(stage, {})
    entry.update(status="planned", manifest=str(path.relative_to(ROOT)), manifest_sha256=sha256(path), blockers=blockers, planned_utc=utc_now(), workers=workers, synthetic_only=False)
    save_state(mode, label, state)
    if action == "plan":
        return {"stage": stage, "status": "planned", "manifest": str(path.relative_to(ROOT)), "jobs": len(manifest["jobs"]), "blockers": blockers, "workers": workers}
    entry.update(status="running", started_utc=utc_now())
    save_state(mode, label, state)
    if stage == "postprocess":
        command = [sys.executable, str(SCRIPTS / "chao_campaign_analysis.py"), "--mode", mode, "--label", label]
        code = subprocess.run(command, cwd=ROOT, check=False).returncode
        if code == 0:
            analysis_dir = (ROOT / "results" if mode == "real" else ROOT / "results/validation" / label) / "analysis"
            analysis_dir.mkdir(parents=True, exist_ok=True)
            readme = (ROOT / "docs/templates/README.md").read_text().replace("{MAP_NAME}", "Chao campaign analysis").replace("{RUN_LABEL}", "staged campaign export")
            import re
            readme = re.sub(r"\{[A-Z_]+\}", "generated from validated campaign ledgers", readme)
            (analysis_dir / "README.md").write_text(readme + f"\n\nReproduction command: `.venv/bin/python scripts/chao_campaign_analysis.py --mode {mode} --label {label}`.\n")
    else:
        if prior_stage_status == "completed_with_failures":
            import chao_campaign_jobs as job_runner
            original, retry_jobs, terminal, ledger = retry_selection(mode, label, stage)
            if retry_jobs:
                retry_manifest = {**original, "jobs": retry_jobs}
                retry_path = manifest_path(mode, label, stage).with_name(f"chao-{stage}-retry-{int(time.time())}.json")
                atomic_json(retry_path, retry_manifest)
                attempts = max((len(ledger.get(job_runner.stable_job_id({**job, "mode": mode, "validation_label": label if mode != "real" else None}), {}).get("attempts", [])) for job in retry_jobs), default=1) + 1
                code = run_job_manifest(retry_path, workers, max(2, attempts))
                entry["retry_manifest"] = str(retry_path.relative_to(ROOT))
                entry["terminal_scientific_failures"] = terminal
            else:
                code = 0
                entry["terminal_scientific_failures"] = terminal
        else:
            code = run_job_manifest(path, workers, 2)
    if stage == "postprocess":
        remaining = []
    elif action == "run":
        _, pending, terminal, _ = retry_selection(mode, label, stage)
        remaining = pending
        entry["terminal_scientific_failures"] = terminal
    else:
        remaining = []
    status = "completed" if code == 0 and not remaining and not entry.get("terminal_scientific_failures") else "completed_with_failures"
    entry.update(status=status, finished_utc=utc_now(), exit_code=code)
    save_state(mode, label, state)
    report = None
    if stage == "pilot":
        try:
            frozen = freeze_parameters(mode, label)
            if os.environ.get("CHAO_CAMPAIGN_DISABLE_ASTRA") != "1":
                report = launch_pilot_report(mode, label)
                report["frozen_alpha"] = frozen["alpha"]
        except Exception as error:
            report = {"status": "not_launched", "error": str(error)}
    return {"stage": stage, "status": status, "jobs": len(manifest["jobs"]), "exit_code": code, "workers": workers, "pilot_report": report}


def run_all(mode, label, workers):
    results = []
    state = load_state(mode, label)
    sequence = ("pilot", "wide", "baselines", "confirmatory", "extended", "controlled", "e4", "e6", "temporal", "postprocess")
    for stage in sequence:
        current = load_state(mode, label)["stages"].get(stage, {})
        if current.get("status") == "completed":
            results.append({"stage": stage, "status": current["status"], "reused": True})
            if stage == "pilot":
                try:
                    frozen = freeze_parameters(mode, label)
                    results.append({"stage": "freeze", "status": "frozen", "alpha": frozen["alpha"], "alpha_scores": frozen["alpha_scores"]})
                    try:
                        results.append({"stage": "pilot_report", **launch_pilot_report(mode, label)})
                    except Exception as error:
                        results.append({"stage": "pilot_report", "status": "launch_failed", "error": str(error)})
                except Exception as error:
                    results.append({"stage": "freeze", "status": "blocked", "error": str(error)})
                    break
            continue
        if current.get("status") == "completed_with_failures":
            _, retry_jobs, terminal, _ = retry_selection(mode, label, stage)
            if not retry_jobs:
                results.append({"stage": stage, "status": current["status"], "reused": True, "terminal_scientific_failures": terminal})
                if stage == "pilot":
                    try:
                        frozen = freeze_parameters(mode, label)
                        results.append({"stage": "freeze", "status": "frozen", "alpha": frozen["alpha"], "alpha_scores": frozen["alpha_scores"]})
                        try:
                            results.append({"stage": "pilot_report", **launch_pilot_report(mode, label)})
                        except Exception as error:
                            results.append({"stage": "pilot_report", "status": "launch_failed", "error": str(error)})
                    except Exception as error:
                        results.append({"stage": "freeze", "status": "blocked", "error": str(error)})
                        break
                continue
        try:
            if stage == "confirmatory" and not (ROOT / "results/validation" / label / "manifests/chao-confirmatory-selection.json").exists() and mode != "real":
                selection = select_confirmatory(mode, label)
                results.append({"stage": "confirmatory_selection", "status": "completed", "selected": selection["selected"], "missing_pair_count": selection["missing_pair_count"]})
            elif stage == "confirmatory" and mode == "real" and not (ROOT / "results/manifests/chao-confirmatory-selection.json").exists():
                selection = select_confirmatory(mode, label)
                results.append({"stage": "confirmatory_selection", "status": "completed", "selected": selection["selected"], "missing_pair_count": selection["missing_pair_count"]})
            result = stage_run(mode, label, stage, "run", workers)
        except Exception as error:
            state = load_state(mode, label)
            entry = state["stages"].setdefault(stage, {})
            entry.update(status="blocked", error=str(error), updated_utc=utc_now())
            save_state(mode, label, state)
            results.append({"stage": stage, "status": "blocked", "error": str(error)})
            break
        results.append(result)
        if stage == "pilot":
            try:
                frozen = freeze_parameters(mode, label)
                results.append({"stage": "freeze", "status": "frozen", "alpha": frozen["alpha"], "eligible_coverage": frozen["alpha_scores"]})
            except Exception as error:
                results.append({"stage": "freeze", "status": "blocked", "error": str(error)})
                break
    return {"mode": mode, "status": "blocked" if any(row["status"] == "blocked" for row in results) else "reduced_subset_complete" if mode == "reduced" else "stages_complete", "results": results, "workers": workers}


def estimate():
    rows = read_inventory()
    topicc_wide_jobs = len(rows) * len(TC_RATIOS)
    baseline_jobs = len(rows) * 3
    wide_jobs = topicc_wide_jobs + baseline_jobs
    pilot_jobs = 18 * len(ALPHAS) * len(TC_RATIOS) + len(TC_RATIOS)
    pilot_seconds = 18 * len(ALPHAS) * len(TC_RATIOS) * 60 + len(TC_RATIOS) * 600
    wide_seconds = wide_jobs * 600
    confirmatory_jobs = 5 * 4 * (5 + 1 + 2)
    extended_jobs = 5 * 4
    e4_jobs = 5 * 5 * 3
    e6_jobs = 5 * 5 * (4 * 3 + 4 * 2) - 5 * 5 * 2
    controlled_jobs = 5 * 5 * 4
    temporal_jobs = 5 * 5
    stage_jobs = {"pilot": pilot_jobs, "topicc_wide": topicc_wide_jobs, "baselines": baseline_jobs, "confirmatory": confirmatory_jobs, "extended": extended_jobs, "controlled": controlled_jobs, "e4": e4_jobs, "e6": e6_jobs, "temporal": temporal_jobs}
    stage_seconds = {"pilot": pilot_seconds, "topicc_wide": topicc_wide_jobs * 600, "baselines": baseline_jobs * 600, "confirmatory": confirmatory_jobs * 600, "extended": extended_jobs * 3600, "controlled": controlled_jobs * 600, "e4": e4_jobs * 600, "e6": e6_jobs * 600, "temporal": temporal_jobs * 600}
    gross_jobs = sum(stage_jobs.values())
    gross_seconds = sum(stage_seconds.values())
    known_reused_jobs = 5 * 5 + 5 * 5 * 3
    known_reused_seconds = 5 * 5 * 600 + 5 * 5 * 3 * 600
    possible_pilot_reuse_jobs = len(TC_RATIOS)
    possible_pilot_reuse_seconds = possible_pilot_reuse_jobs * 600
    unique_job_range = [gross_jobs - known_reused_jobs - possible_pilot_reuse_jobs, gross_jobs - known_reused_jobs]
    unique_seconds_range = [gross_seconds - known_reused_seconds - possible_pilot_reuse_seconds, gross_seconds - known_reused_seconds]
    profile_path = ROOT / "results/validation" / REDUCED_GATE_LABEL / "resource-profile.json"
    recommended_workers = int(json.loads(profile_path.read_text())["recommended_workers"]) if profile_path.is_file() else 10
    return {
        "dataset_instances": len(rows), "jobs_by_stage_before_cross_stage_reuse": stage_jobs, "wide_plus_baselines_jobs": wide_jobs,
        "jobs_before_cross_stage_reuse": gross_jobs, "known_cross_stage_reuse_jobs": known_reused_jobs,
        "possible_additional_pilot_sample_reuse_jobs": possible_pilot_reuse_jobs,
        "unique_job_range_after_known_reuse": unique_job_range,
        "solver_seconds_by_stage_before_cross_stage_reuse": stage_seconds,
        "cpu_hours_before_cross_stage_reuse": gross_seconds / 3600,
        "known_reuse_solver_seconds": known_reused_seconds,
        "possible_additional_pilot_reuse_solver_seconds": possible_pilot_reuse_seconds,
        "unique_solver_cpu_hours_range": [value / 3600 for value in unique_seconds_range],
        "recommended_workers_from_reduced_profile": recommended_workers,
        "ideal_wall_hours_with_20_percent_margin_range": [value / 3600 / recommended_workers * 1.2 for value in unique_seconds_range],
        "caveat": "Job limits form a conservative CPU-time bound. Cross-stage reuse is deducted only where stable job identity is guaranteed; the five 600-second pilot-validation jobs may be reused only if frozen alpha is 0.25. Reduced profile throughput measures 2-second bundles and is not extrapolated to full-limit export wall time.",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("real", "reduced"), required=True)
    parser.add_argument("--label", default="chao-campaign-reduced")
    parser.add_argument("--workers", type=int, default=None)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("status")
    commands.add_parser("gates")
    commands.add_parser("estimate")
    commands.add_parser("freeze")
    plan = commands.add_parser("plan")
    plan.add_argument("stage", choices=STAGES)
    run = commands.add_parser("run")
    run.add_argument("stage", choices=STAGES)
    commands.add_parser("run-all")
    args = parser.parse_args()
    workers = available_workers(args.workers, args.mode, args.label)
    if workers < 1:
        parser.error("workers must be positive")
    if args.command == "estimate":
        print(json.dumps(estimate(), indent=2))
        return 0
    if args.command == "status":
        print(json.dumps(load_state(args.mode, args.label), indent=2))
        return 0
    if args.command == "gates":
        print(json.dumps({"stage": {stage: real_gates(stage) if args.mode == "real" else [] for stage in STAGES}}, indent=2))
        return 0
    if args.command == "freeze":
        result = freeze_parameters() if args.mode == "real" else reduced_freeze(args.label)
        print(json.dumps(result, indent=2))
        return 0
    if args.command == "run-all":
        result = run_all(args.mode, args.label, workers)
        print(json.dumps(result, indent=2))
        return 0 if result["status"] != "blocked" else 1
    stage = args.stage
    action = "plan" if args.command == "plan" else "run"
    if stage == "confirmatory" and action in {"plan", "run"} and args.mode == "real":
        prerequisites_list = prerequisites(args.mode, args.label, stage, load_state(args.mode, args.label))
        if prerequisites_list:
            raise ValueError("stage gate blocked: " + "; ".join(prerequisites_list))
        select_confirmatory()
    result = stage_run(args.mode, args.label, stage, action, workers)
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
