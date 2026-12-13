"""Execute, validate, and resume manifest-driven TOP-ICC campaign jobs."""

import argparse
import concurrent.futures
import copy
import fcntl
import hashlib
import json
import os
import platform
import signal
import subprocess
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

from topcc.core.application.result_io import read_result, result_path

from script_paths import TOPICC_ROOT as ROOT
RESULTS = ROOT / "results"
REAL_OUTPUT_NAMESPACE = "pre-rerun-20261205"
WIDE29_CAMPAIGN_ID = "pre-rerun-20261205-wide29-v1"
_ledger = {}
_ledger_path = None
_manifest_ledger_path = None
_ledger_lock = threading.RLock()


def utc_now():
    return datetime.now(UTC).isoformat()


def atomic_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    temporary.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")
    temporary.replace(path)


def canonical_command(command):
    values = []
    skip = False
    for value in command:
        if skip:
            skip = False
            continue
        if value in {"--output-dir", "--output"}:
            skip = True
            continue
        values.append(value)
    return values


def instance_digest(job):
    if not job.get("instance"):
        return None
    path = Path(job["instance"])
    if not path.is_absolute():
        path = ROOT / path
    if not path.is_file():
        raise ValueError(f"instance does not exist: {path}")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def stable_job_id(job):
    instance = Path(job["instance"]).resolve() if job.get("instance") else None
    cwd = Path(job.get("cwd", ROOT))
    if not cwd.is_absolute():
        cwd = ROOT / cwd
    identity = {
        "mode": job.get("mode", "real"),
        "validation_label": job.get("validation_label"),
        "kind": job.get("kind", "topicc"),
        "variant": job.get("variant"),
        "instance": str(instance) if instance else None,
        "instance_sha256": instance_digest(job),
        "seed": job.get("seed"),
        "revision": job.get("revision"),
        "config": job.get("config", {}),
        "expected_config": job.get("expected_config", {}),
        "time_limit_seconds": job.get("time_limit_seconds"),
        "output_namespace": job.get(
            "output_namespace",
            REAL_OUTPUT_NAMESPACE if job.get("mode", "real") == "real" else None,
        ),
        "cwd": str(cwd.resolve()),
        "command": canonical_command(job["command"]),
        "validation_command": canonical_command(job.get("validation_command", [])),
    }
    encoded = json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()[:20]


def output_path(job):
    value = job.get("output_dir")
    if job.get("mode", "real") == "real":
        namespace = job.get("output_namespace", REAL_OUTPUT_NAMESPACE)
        if not namespace or Path(namespace).name != namespace or namespace in {".", ".."}:
            raise ValueError(f"invalid real output namespace: {namespace!r}")
        canonical = (RESULTS / "raw" / namespace / stable_job_id(job)).resolve()
    else:
        label = job.get("validation_label") or job["mode"]
        canonical = (RESULTS / "validation" / label / "raw" / stable_job_id(job)).resolve()
    path = (ROOT / value).resolve() if value else canonical
    if path != canonical:
        raise ValueError(f"output_dir must equal the stable job path: {canonical}")
    if not path.is_relative_to(RESULTS) or path == RESULTS:
        raise ValueError(f"job output must be below results/: {path}")
    return path


def compact_artifacts(job):
    return job.get("config", {}).get("campaign_id") == WIDE29_CAMPAIGN_ID


def plots_required(job):
    return not compact_artifacts(job)


def prepare_command(job, output):
    command = [str(value).replace("{output_dir}", str(output)) for value in job["command"]]
    if any("run_experiment.py" in value for value in command):
        if "--output-dir" not in command:
            index = next(i for i, value in enumerate(command) if "run_experiment.py" in value)
            command[index + 1:index + 1] = ["--output-dir", str(output.relative_to(ROOT))]
        else:
            index = command.index("--output-dir")
            command[index + 1] = str(output.relative_to(ROOT))
        if "--" in command:
            delimiter = command.index("--")
            search_args = command[delimiter + 1:]
            if "--evaluation-workers" not in search_args:
                command[delimiter + 1:delimiter + 1] = ["--evaluation-workers", "1"]
    elif "{output_dir}" not in job["command"] and "--output-dir" not in command:
        if job.get("output_mode") != "none":
            delimiter = command.index("--") if "--" in command else len(command)
            command[delimiter:delimiter] = ["--output-dir", str(output)]
    if not plots_required(job):
        delimiter = command.index("--") if "--" in command else len(command)
        command[delimiter:delimiter] = ["--no-plots", "--compact-artifacts"]
    return command


def prepare_validation_command(job, output):
    command = [str(value).replace("{output_dir}", str(output)) for value in job["validation_command"]]
    if compact_artifacts(job) and "-c" in command:
        index = command.index("-c") + 1
        read_plain = "json.loads((p/'result.json').read_text())"
        if read_plain in command[index]:
            command[index] = command[index].replace(
                "p=Path(sys.argv[1]); ",
                "p=Path(sys.argv[1]); from topcc.core.application.result_io import read_result; ",
            ).replace(read_plain, "read_result(p/'result.json')")
    return command


def required_artifacts(job, output):
    names = job.get("required_artifacts", [])
    if job.get("kind", "topicc") == "topicc":
        names = [
            "result.json", "result_neighborhoods.json", "metrics.json",
            "run-info.json", "run.log", "reproduce.sh", "README.md",
        ]
        if plots_required(job):
            names.append("paths-animation.gif")
    if compact_artifacts(job):
        names = [name for name in names if name not in {"reproduce.sh", "README.md"}]
    return [
        output / "job-info.json",
        *(result_path(output / name) if name == "result.json" else output / name for name in names),
        output / "validation.json",
    ]


def check_subset(actual, expected):
    return isinstance(actual, dict) and all(actual.get(key) == value for key, value in expected.items())


def validate_complete(job, output):
    if not job.get("validation_command"):
        return False, "manifest has no external validation_command"
    missing = [path.name for path in required_artifacts(job, output) if not path.is_file() or path.stat().st_size == 0]
    if missing:
        return False, f"missing or empty artifacts: {', '.join(missing)}"
    try:
        validation = json.loads((output / "validation.json").read_text())
        job_info = json.loads((output / "job-info.json").read_text())
        if validation.get("status") != "passed" or validation.get("exit_code") != 0:
            return False, "external validation did not pass"
        if job_info.get("job_id") != stable_job_id(job):
            return False, "job-info identity does not match manifest"
        expected_cwd = Path(job.get("cwd", ROOT))
        if not expected_cwd.is_absolute():
            expected_cwd = ROOT / expected_cwd
        if job_info.get("identity", {}).get("cwd") != str(expected_cwd.resolve()):
            return False, "job-info working directory does not match manifest"
        if job.get("kind", "topicc") != "topicc":
            return True, None
        info = json.loads((output / "run-info.json").read_text())
        result = read_result(output / "result.json")
    except (OSError, json.JSONDecodeError) as error:
        return False, f"invalid JSON artifact: {error}"
    if result.get("status") != "ok" or info.get("exit_status") != 0:
        return False, "run-info/result status is not complete"
    if job.get("revision") and info.get("repository_revision") != job["revision"]:
        return False, "run-info repository revision does not match manifest"
    expected_hash = instance_digest(job)
    actual_instance = info.get("instance") or {}
    if expected_hash:
        if actual_instance.get("sha256") != expected_hash:
            return False, "run-info instance hash does not match manifest"
        actual_path = Path(actual_instance.get("path", ""))
        if not actual_path.is_absolute():
            actual_path = ROOT / actual_path
        expected_path = Path(job["instance"])
        if not expected_path.is_absolute():
            expected_path = ROOT / expected_path
        if actual_path.resolve() != expected_path.resolve():
            return False, "run-info instance path does not match manifest"
    expected = {"seed": job.get("seed"), "max_seconds": job.get("time_limit_seconds"), **job.get("expected_config", {})}
    expected = {key: value for key, value in expected.items() if value is not None}
    if not check_subset(result.get("config"), expected):
        return False, "result configuration does not match manifest"
    if job.get("kind", "topicc") == "topicc":
        independent_path = output / "independent-validation.json"
        try:
            independent = json.loads(independent_path.read_text())
        except (OSError, json.JSONDecodeError) as error:
            return False, f"independent validation report is missing or invalid: {error}"
        if not independent.get("hypervolume_metadata_valid", False):
            return False, "hypervolume reference/normalization metadata is invalid"
        heading_alignment = independent.get("heading_alignment", {})
        if heading_alignment.get("required") and not heading_alignment.get("valid", False):
            return False, "final route headings fail geometric alignment validation"
    checkpoint_targets = job.get("expected_checkpoints", [])
    if checkpoint_targets:
        recorded = {row.get("target_elapsed_seconds") for row in result.get("statistics", {}).get("time_checkpoints", [])}
        missing_checkpoints = [target for target in checkpoint_targets if target not in recorded]
        if missing_checkpoints:
            return False, f"missing metric checkpoints: {missing_checkpoints}"
    if plots_required(job):
        for name in info.get("plot_files", []):
            path = output / name
            if not path.is_file() or path.stat().st_size == 0:
                return False, f"listed plot missing or empty: {name}"
    return True, None


def validate_job_identity(job):
    if not job.get("validation_command"):
        raise ValueError(f"job {job.get('variant')} requires validation_command")
    if job.get("kind", "topicc") == "topicc":
        for key in ("instance", "instance_sha256", "revision", "variant", "seed", "time_limit_seconds"):
            if not job.get(key):
                raise ValueError(f"TOP-ICC job missing required identity field: {key}")
        if instance_digest(job) != job["instance_sha256"]:
            raise ValueError(f"instance checksum changed for {job['instance']}")
    else:
        if not job.get("required_artifacts"):
            raise ValueError("generic jobs must declare required_artifacts")
        if "{output_dir}" not in job["command"] and "--output-dir" not in job["command"] and job.get("output_mode") == "none":
            raise ValueError("generic job must receive generated output_dir")


def load_manifest(path):
    data = json.loads(path.read_text())
    if not isinstance(data.get("jobs"), list):
        raise ValueError("manifest must contain a jobs array")
    mode = data.get("mode", "real")
    if mode not in {"real", "reduced", "validation"}:
        raise ValueError("manifest mode must be real, reduced, or validation")
    label = data.get("validation_label")
    if mode != "real" and not label:
        raise ValueError("non-real manifest requires validation_label")
    by_id = {}
    for job in data["jobs"]:
        job["mode"] = mode
        job["validation_label"] = label
        cwd = Path(job.get("cwd", ROOT))
        if not cwd.is_absolute():
            cwd = ROOT / cwd
        job["cwd"] = str(cwd.resolve())
        if not Path(job["cwd"]).is_dir():
            raise ValueError(f"job working directory does not exist: {job['cwd']}")
        if mode == "real":
            job.setdefault("output_namespace", REAL_OUTPUT_NAMESPACE)
            if job["output_namespace"] != REAL_OUTPUT_NAMESPACE:
                raise ValueError(f"real jobs must use output namespace {REAL_OUTPUT_NAMESPACE}")
        if not isinstance(job.get("command"), list) or not job["command"]:
            raise ValueError("each job requires a nonempty command array")
        validate_job_identity(job)
        job["instance_sha256"] = instance_digest(job)
        job["job_id"] = stable_job_id(job)
        command_fingerprint = canonical_command(job["command"])
        prior = by_id.get(job["job_id"])
        if prior and (canonical_command(prior["command"]) != command_fingerprint or prior.get("expected_config", {}) != job.get("expected_config", {})):
            raise ValueError(f"conflicting commands/configuration for reusable job {job['job_id']}")
        by_id[job["job_id"]] = job
        job["output_dir"] = str(output_path(job))
    data["jobs"] = list(by_id.values())
    return data


def alive(pid):
    if not pid:
        return False
    try:
        os.kill(int(pid), 0)
    except (OSError, ValueError):
        return False
    return True


def save_ledger():
    with _ledger_lock:
        lock_path = _ledger_path.with_suffix(".lock")
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        with lock_path.open("a") as lock_file:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
            previous = json.loads(_ledger_path.read_text()).get("jobs", {}) if _ledger_path.exists() else {}
            for key, row in copy.deepcopy(_ledger).items():
                prior = previous.get(key, {})
                if prior.get("status") == "running" and alive(prior.get("pid")) and row.get("status") != "completed":
                    continue
                previous[key] = row
            payload = {"schema_version": 1, "updated_utc": utc_now(), "jobs": previous}
            atomic_json(_ledger_path, payload)
            selected = {key: previous[key] for key in _ledger}
            atomic_json(_manifest_ledger_path, {"schema_version": 1, "updated_utc": utc_now(), "jobs": selected})
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def reconcile(job, record):
    output = Path(record.get("artifact_dir", job["output_dir"]))
    valid, error = validate_complete(job, output)
    if valid:
        record.update(status="completed", artifact_dir=str(output), reconciled_utc=utc_now(), error=None)
        return record, "complete"
    if record.get("status") == "running" and alive(record.get("pid")):
        return record, "active"
    if record.get("status") in {None, "running", "completed"}:
        if record.get("status") == "running" and record.get("attempts"):
            record["attempts"][-1].update(status="interrupted", finished_utc=utc_now(), error=error)
        record.update(status="interrupted" if record.get("status") != "completed" else "failed", error=error, reconciled_utc=utc_now())
    return record, "incomplete"


def run_validation(job, output):
    command = prepare_validation_command(job, output)
    timeout = float(job.get("validation_timeout_seconds", 300))
    log_path = output / "validation.log"
    try:
        completed = subprocess.run(command, cwd=job.get("cwd", ROOT), capture_output=True, text=True, timeout=timeout, check=False)
        log_path.write_text(completed.stdout + completed.stderr)
        exit_code = completed.returncode
        message = None if exit_code == 0 else f"validator exited {exit_code}"
    except (OSError, subprocess.TimeoutExpired) as error:
        log_path.write_text(str(error))
        exit_code = -1
        message = str(error)
    atomic_json(output / "validation.json", {"status": "passed" if exit_code == 0 else "failed", "exit_code": exit_code, "command": command, "log": log_path.name, "finished_utc": utc_now(), "error": message})
    return exit_code == 0


def run_job(job, record, max_attempts, watchdog_grace):
    root = Path(job["output_dir"])
    root.mkdir(parents=True, exist_ok=True)
    lock_path = _ledger_path.parent / ".job-locks" / f"{job['job_id']}.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    lock_file = lock_path.open("a")
    try:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        lock_file.close()
        raise RuntimeError(f"same stable job {job['job_id']} is active in another controller")
    attempts = record.setdefault("attempts", [])
    while len(attempts) < max_attempts:
        attempt_no = len(attempts) + 1
        output = root if attempt_no == 1 else root / f"attempt-{attempt_no:03d}"
        output.mkdir(parents=True, exist_ok=True)
        command = prepare_command(job, output)
        timeout = float(job.get("watchdog_timeout_seconds", job.get("time_limit_seconds", 600) + watchdog_grace))
        row = {"attempt": attempt_no, "status": "running", "started_utc": utc_now(), "command": command, "artifact_dir": str(output)}
        with _ledger_lock:
            attempts.append(row)
            record.update(status="running", pid=None, artifact_dir=str(output), started_utc=row["started_utc"], error=None)
            atomic_json(output / "job-info.json", {"job_id": job["job_id"], "identity": {key: job.get(key) for key in ("variant", "instance", "instance_sha256", "seed", "revision", "config", "time_limit_seconds", "output_namespace", "cwd")}, "command": command, "expected_config": job.get("expected_config", {}), "attempt": attempt_no})
        save_ledger()
        env = os.environ.copy()
        for name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "VECLIB_MAXIMUM_THREADS", "NUMEXPR_NUM_THREADS"):
            env[name] = "1"
        if platform.system() == "Darwin" and job.get("caffeinate", True):
            command = ["caffeinate", "-i", *command]
        started = time.monotonic()
        log_path = output / "run.log"
        try:
            with log_path.open("ab") as log:
                process = subprocess.Popen(command, cwd=job.get("cwd", ROOT), env=env, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
                with _ledger_lock:
                    record["pid"] = process.pid
                    row["pid"] = process.pid
                save_ledger()
                try:
                    code = process.wait(timeout=timeout)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGTERM)
                    try:
                        process.wait(timeout=15)
                    except subprocess.TimeoutExpired:
                        os.killpg(process.pid, signal.SIGKILL)
                        process.wait()
                    code = -signal.SIGTERM
                    with _ledger_lock:
                        row["error"] = f"watchdog timeout after {timeout:g}s"
            with _ledger_lock:
                row["exit_code"] = code
            if code == 0 and run_validation(job, output):
                valid, error = validate_complete(job, output)
            else:
                valid, error = False, row.get("error") or f"solver or validator failed (exit code {code})"
        except Exception as error:
            code = -1
            valid = False
            row["error"] = f"launcher failure: {type(error).__name__}: {error}"
        with _ledger_lock:
            row["elapsed_seconds"] = time.monotonic() - started
            row["finished_utc"] = utc_now()
            row["status"] = "completed" if valid else "failed"
            row["error"] = None if valid else (row.get("error") or error)
            record.update(status=row["status"], pid=None, artifact_dir=str(output), finished_utc=row["finished_utc"], error=row["error"])
        save_ledger()
        if valid:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
            lock_file.close()
            return record
    fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
    lock_file.close()
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--max-workers", type=int, default=1)
    parser.add_argument("--max-attempts", type=int, default=2)
    parser.add_argument("--watchdog-grace-seconds", type=float, default=180)
    parser.add_argument("--reconcile-only", action="store_true")
    args = parser.parse_args()
    if args.max_workers < 1 or args.max_attempts < 1:
        parser.error("worker and attempt limits must be positive")
    manifest_path = args.manifest.resolve()
    manifest = load_manifest(manifest_path)
    global _ledger_path, _manifest_ledger_path
    ledger_root = manifest_path.parent if manifest.get("mode", "real") == "real" else RESULTS / "validation" / manifest["validation_label"] / "manifests"
    _ledger_path = ledger_root / "job-ledger.json"
    _manifest_ledger_path = manifest_path.with_name(f"{manifest_path.stem}-ledger.json")
    existing = json.loads(_ledger_path.read_text()).get("jobs", {}) if _ledger_path.exists() else {}
    for job in manifest["jobs"]:
        key = job["job_id"]
        prior = existing.get(key, {"job_id": key, "attempts": []})
        record, state = reconcile(job, prior)
        _ledger[key] = record
        if state == "active":
            raise RuntimeError(f"job {key} still has live PID {record.get('pid')}; refusing duplicate execution")
    save_ledger()
    if args.reconcile_only:
        return 0
    pending = [job for job in manifest["jobs"] if _ledger[job["job_id"]].get("status") != "completed"]
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.max_workers) as pool:
        futures = {pool.submit(run_job, job, _ledger[job["job_id"]], args.max_attempts, args.watchdog_grace_seconds): job for job in pending}
        for future in concurrent.futures.as_completed(futures):
            future.result()
            save_ledger()
    return 0 if all(row.get("status") == "completed" for row in _ledger.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
