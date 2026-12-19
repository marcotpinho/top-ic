"""Container entry point for one AWS Batch campaign job.

Reads its row from a JSONL manifest (line AWS_BATCH_JOB_ARRAY_INDEX + INDEX_OFFSET), refuses to run unless the row's
commit equals the image commit, runs the solver, and stores the result under
    results/<campaign>/<commit>/<job_id>/attempts/<attempt>/  every file of one attempt (never mixed with another attempt)
    results/<campaign>/<commit>/<job_id>/_COMPLETE            written last, first writer wins: names the winning attempt and
                                                             the sha256 of its files; readers must follow it
    failed/<campaign>/<commit>/<job_id>/<attempt>/            failure record and log, never overwritten
A job whose `_COMPLETE` marker exists exits 0 without running (resume). An attempt that loses the marker race exits 0 and
leaves its (harmless, ignored) attempt directory. Exit codes: 0 done or already done; 64 commit mismatch, 65 integrity or
manifest error, 66 deterministic solver failure (wall guard, OOM kill); all three are non-retryable in the job definition;
1 any other failure (solver error, spot SIGTERM, no result), retried by Batch.

Environment: CAMPAIGN_ID, MANIFEST_KEY, and BUCKET (S3) or STORE_DIR (a local directory with the same key layout).
"""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import platform
import re
import resource
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from jobspec import build_command, row_sha256, validate_row  # noqa: E402

ROOT = Path(os.environ.get("TOPICC_CHECKOUT", Path(__file__).resolve().parents[2])).resolve()
SCRATCH_ROOT = Path(os.environ.get("SCRATCH_DIR", ROOT / "results" / "aws"))
KILL_GRACE_SECONDS = int(os.environ.get("KILL_GRACE_SECONDS", "30"))
WALL_GUARD_SECONDS = int(os.environ.get("WALL_GUARD_SECONDS", "840"))
CPU_BACKSTOP_SECONDS = 120
IMDS = "http://169.254.169.254/latest"
THREAD_VARS = ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMBA_NUM_THREADS", "VECLIB_MAXIMUM_THREADS", "NUMEXPR_NUM_THREADS")
COMPRESS_SUFFIXES = {".json", ".jsonl", ".log", ".txt", ".csv", ".time"}
EXIT_COMMIT_MISMATCH = 64
EXIT_INTEGRITY = 65
EXIT_DETERMINISTIC = 66
EXIT_RETRYABLE = 1


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


class AlreadyExists(Exception):
    pass


class S3Store:
    def __init__(self, bucket: str):
        import boto3
        from botocore.exceptions import ClientError

        self.client = boto3.client("s3")
        self.bucket = bucket
        self._error = ClientError

    def get(self, key: str) -> bytes:
        return self.client.get_object(Bucket=self.bucket, Key=key)["Body"].read()

    def exists(self, key: str) -> bool:
        try:
            self.client.head_object(Bucket=self.bucket, Key=key)
            return True
        except self._error as error:
            if error.response["Error"]["Code"] in ("404", "NoSuchKey", "NotFound"):
                return False
            raise

    def put(self, key: str, body: bytes, once: bool = True) -> None:
        extra = {"IfNoneMatch": "*"} if once else {}
        try:
            self.client.put_object(Bucket=self.bucket, Key=key, Body=body, **extra)
        except self._error as error:
            if error.response["Error"]["Code"] in ("PreconditionFailed", "ConditionalRequestConflict"):
                raise AlreadyExists(key) from error
            raise


class DirStore:
    """Local directory with the bucket's key layout, for testing without AWS."""

    def __init__(self, root: Path):
        self.root = root

    def get(self, key: str) -> bytes:
        return (self.root / key).read_bytes()

    def exists(self, key: str) -> bool:
        return (self.root / key).is_file()

    def put(self, key: str, body: bytes, once: bool = True) -> None:
        path = self.root / key
        path.parent.mkdir(parents=True, exist_ok=True)
        if once:
            try:
                with path.open("xb") as handle:
                    handle.write(body)
            except FileExistsError as error:
                raise AlreadyExists(key) from error
        else:
            path.write_bytes(body)


def make_store():
    if os.environ.get("STORE_DIR"):
        return DirStore(Path(os.environ["STORE_DIR"]))
    return S3Store(os.environ["BUCKET"])


def imds(path: str, token: str | None) -> str | None:
    request = urllib.request.Request(f"{IMDS}/meta-data/{path}", headers={"X-aws-ec2-metadata-token": token or ""})
    try:
        with urllib.request.urlopen(request, timeout=1) as response:
            return response.read().decode()
    except (urllib.error.URLError, OSError):
        return None


def imds_token(ttl: int = 300) -> str | None:
    request = urllib.request.Request(f"{IMDS}/api/token", method="PUT", headers={"X-aws-ec2-metadata-token-ttl-seconds": str(ttl)})
    try:
        with urllib.request.urlopen(request, timeout=1) as response:
            return response.read().decode()
    except (urllib.error.URLError, OSError):
        return None


def host_info() -> dict:
    token = imds_token()
    cpu = None
    try:
        text = subprocess.run(["lscpu"], capture_output=True, text=True, timeout=5).stdout
        cpu = next((line.split(":", 1)[1].strip() for line in text.splitlines() if line.startswith("Model name")), None)
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        threads = len(os.sched_getaffinity(0))
    except AttributeError:
        threads = os.cpu_count()
    return {
        "instance_id": imds("instance-id", token),
        "instance_type": imds("instance-type", token),
        "availability_zone": imds("placement/availability-zone", token),
        "purchase_option": imds("instance-life-cycle", token),
        "cpu_model": cpu or platform.processor() or platform.machine(),
        "machine": platform.machine(),
        "visible_cpus": threads,
        "thread_env": {name: os.environ.get(name) for name in THREAD_VARS},
        "batch_job_id": os.environ.get("AWS_BATCH_JOB_ID"),
        "batch_attempt": os.environ.get("AWS_BATCH_JOB_ATTEMPT"),
    }


def spot_interruption_notice() -> bool:
    token = imds_token(60)
    return token is not None and imds("spot/instance-action", token) is not None


def parse_time_output(text: str) -> dict:
    """Parse GNU time -v (Linux) or BSD time -l (macOS)."""
    cpu = rss_kb = None
    match = re.search(r"Maximum resident set size \(kbytes\): (\d+)", text)
    if match:
        rss_kb = int(match.group(1))
        user = re.search(r"User time \(seconds\): ([\d.]+)", text)
        system = re.search(r"System time \(seconds\): ([\d.]+)", text)
        if user and system:
            cpu = float(user.group(1)) + float(system.group(1))
    else:
        match = re.search(r"(\d+)\s+maximum resident set size", text)
        if match:
            rss_kb = int(match.group(1)) // 1024
        times = re.search(r"([\d.]+)\s+real\s+([\d.]+)\s+user\s+([\d.]+)\s+sys", text)
        if times:
            cpu = float(times.group(2)) + float(times.group(3))
    return {"cpu_seconds": cpu, "peak_rss_mb": None if rss_kb is None else rss_kb / 1024}


def result_files(directory: Path) -> list[Path]:
    names = ("result.json.gz", "result.json", "record.json.gz")
    return [directory / name for name in names if (directory / name).is_file() and (directory / name).stat().st_size > 0]


def read_binary_hashes() -> dict[str, str]:
    """BINARY_SHA256 lists `<sha256>  <path relative to the image root>` lines written at build time."""
    path = ROOT / "BINARY_SHA256"
    hashes = {}
    if path.is_file():
        for line in path.read_text().splitlines():
            digest, _, name = line.partition("  ")
            if digest and name:
                hashes[name.strip()] = digest.strip()
    return hashes


def image_commit() -> str | None:
    value = os.environ.get("IMAGE_COMMIT")
    revision_file = ROOT / "REVISION"
    if not value and revision_file.is_file():
        value = revision_file.read_text().strip()
    return value or None


SOLVER_BINARIES = {"topicc": "cpp/build/top_icc", "top_cc": "cpp/build/top_cc", "sisr_top": "baselines/sisr-top/source/build/solver"}


def integrity_problems(row: dict, commit: str | None) -> list[str]:
    problems = []
    if not commit or commit == "unknown":
        problems.append("image commit is missing or unknown")
    elif row["commit"] != commit:
        problems.append(f"commit mismatch: row {row['commit']} != image {commit}")
    if row_sha256(row) != row.get("row_sha256"):
        problems.append("row_sha256 mismatch")
    instance = ROOT / row["instance"]
    if not instance.is_file() or sha256_file(instance) != row["instance_sha256"]:
        problems.append("instance hash mismatch")
    binary = ROOT / SOLVER_BINARIES[row["solver"]]
    expected = read_binary_hashes().get(SOLVER_BINARIES[row["solver"]])
    if not binary.is_file():
        problems.append(f"solver binary missing: {SOLVER_BINARIES[row['solver']]}")
    elif expected is None:
        problems.append("BINARY_SHA256 has no entry for the solver binary")
    elif sha256_file(binary) != expected:
        problems.append("solver binary hash mismatch")
    return problems


def run_command(row: dict, output_dir: Path, log_path: Path, state: dict) -> dict:
    command = build_command(row, str(output_dir.relative_to(ROOT)) if row["solver"] == "topicc" else str(output_dir))
    time_file = log_path.with_suffix(".time")
    timer = ["/usr/bin/time", "-l" if sys.platform == "darwin" else "-v", "-o", str(time_file)] if Path("/usr/bin/time").exists() else []
    cpu_limit = int(row["budget_value"]) + CPU_BACKSTOP_SECONDS

    def limits() -> None:
        os.setsid()
        resource.setrlimit(resource.RLIMIT_CPU, (cpu_limit, cpu_limit + CPU_BACKSTOP_SECONDS))

    env = os.environ.copy()
    env.update({name: "1" for name in THREAD_VARS})
    started = time.monotonic()
    killed_by_guard = False
    with log_path.open("wb") as log:
        process = subprocess.Popen([*timer, *command], cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT, preexec_fn=limits)
        state["process"] = process
        try:
            process.wait(timeout=WALL_GUARD_SECONDS)
        except subprocess.TimeoutExpired:
            killed_by_guard = True
            os.killpg(process.pid, signal.SIGTERM)
            try:
                process.wait(timeout=KILL_GRACE_SECONDS)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()
    measured = parse_time_output(time_file.read_text()) if time_file.is_file() else {}
    return {
        "exit_code": process.returncode, "killed_by_guard": killed_by_guard, "wall_seconds": time.monotonic() - started,
        "cpu_seconds": measured.get("cpu_seconds"), "peak_rss_mb": measured.get("peak_rss_mb"), "command": command,
    }


def outcome_for(result: dict, terminated: bool, produced: bool) -> str:
    if terminated:
        return "terminated"
    if result["killed_by_guard"]:
        return "wall_kill"
    code = result["exit_code"]
    if code in (137, -9):
        return "oom_or_killed"
    if code != 0:
        return "solver_error"
    return "ok" if produced else "no_result"


def stage_files(scratch: Path, log_path: Path) -> dict[str, bytes]:
    """Files to store, text ones gzipped; relative name -> bytes."""
    files = {}
    paths = [(p.relative_to(scratch).as_posix(), p) for p in sorted(scratch.rglob("*")) if p.is_file() and not p.name.startswith(".")]
    paths += [(name, path) for name, path in (("run.log", log_path), ("time.txt", log_path.with_suffix(".time"))) if path.is_file()]
    for name, path in paths:
        body = path.read_bytes()
        if path.suffix in COMPRESS_SUFFIXES:
            body, name = gzip.compress(body, 6, mtime=0), name + ".gz"
        files[name] = body
    return files


def main() -> int:
    os.environ.update({name: "1" for name in THREAD_VARS})
    store = make_store()
    campaign = os.environ["CAMPAIGN_ID"]
    index = int(os.environ.get("AWS_BATCH_JOB_ARRAY_INDEX", "0")) + int(os.environ.get("INDEX_OFFSET", "0"))
    try:
        lines = store.get(os.environ["MANIFEST_KEY"]).decode().splitlines()
        row = json.loads(lines[index])
        validate_row(row)
    except (IndexError, ValueError, KeyError, TypeError) as error:
        print(f"manifest row {index} unusable: {error!r}", file=sys.stderr)
        return EXIT_INTEGRITY
    if row["campaign"] != campaign:
        print(f"row campaign {row['campaign']} != CAMPAIGN_ID {campaign}", file=sys.stderr)
        return EXIT_INTEGRITY

    job_id, commit = row["job_id"], row["commit"]
    base = f"{campaign}/{commit}/{job_id}"
    final, marker = f"results/{base}", f"results/{base}/_COMPLETE"
    attempt = (f"{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}-{os.environ.get('AWS_BATCH_JOB_ID', 'local')}"
               f"-a{os.environ.get('AWS_BATCH_JOB_ATTEMPT', '0')}-{uuid.uuid4().hex[:8]}")
    if store.exists(marker):
        print(f"{job_id}: _COMPLETE exists, skipping", file=sys.stderr)
        return 0

    info = {
        "job_id": job_id, "row": row, "row_sha256": row["row_sha256"], "seed": row["seed"], "instance_sha256": row["instance_sha256"],
        "code_commit": row["commit"], "image_commit": image_commit(), "image_digest": os.environ.get("IMAGE_DIGEST"),
        "sisr_revision": (ROOT / "SISR_REVISION").read_text().strip() if (ROOT / "SISR_REVISION").is_file() else None,
        "binary_sha256": read_binary_hashes(), "attempt_id": attempt, "started_at": utc_now(), **host_info(),
    }
    scratch = SCRATCH_ROOT / job_id / attempt
    scratch.mkdir(parents=True, exist_ok=True)
    log_path = scratch.parent / f"{attempt}.log"
    state: dict = {"terminated": False}

    def on_term(signum, frame):
        state["terminated"] = True
        state["spot_notice"] = spot_interruption_notice()
        process = state.get("process")
        if process and process.poll() is None:
            os.killpg(process.pid, signal.SIGTERM)

    signal.signal(signal.SIGTERM, on_term)

    commit_now = image_commit()
    problems = integrity_problems(row, commit_now)
    status: dict = {}
    if problems:
        log_path.write_text("\n".join(problems) + "\n")
        status = {"outcome": "integrity_error", "problems": problems, "exit_code": EXIT_COMMIT_MISMATCH if any("commit" in p for p in problems) else EXIT_INTEGRITY}
    else:
        result = run_command(row, scratch, log_path, state)
        produced = bool(result_files(scratch))
        status = {
            "outcome": outcome_for(result, state["terminated"], produced), "exit_code": result["exit_code"],
            "wall_seconds": result["wall_seconds"], "cpu_seconds": result["cpu_seconds"], "peak_rss_mb": result["peak_rss_mb"],
            "command": result["command"], "spot_interruption_notice": state.get("spot_notice"),
        }
    status["finished_at"] = utc_now()
    info["status"] = status
    files = stage_files(scratch, log_path)

    if status["outcome"] != "ok":
        failure_prefix = f"failed/{base}/{attempt}"
        for name, body in files.items():
            store.put(f"{failure_prefix}/{name}", body)
        store.put(f"{failure_prefix}/failure.json", json.dumps(info, indent=2, sort_keys=True).encode())
        print(f"{job_id}: {status['outcome']}, record in {failure_prefix}", file=sys.stderr)
        if status["outcome"] == "integrity_error":
            return status["exit_code"]
        return EXIT_DETERMINISTIC if status["outcome"] in ("wall_kill", "oom_or_killed") else EXIT_RETRYABLE

    prefix = f"{final}/attempts/{attempt}"
    digests = {}
    for name, body in files.items():
        store.put(f"{prefix}/{name}", body)
        digests[name] = sha256_bytes(body)
    info["files"] = dict(digests)
    job_info = json.dumps(info, indent=2, sort_keys=True).encode()
    store.put(f"{prefix}/job-info.json", job_info)
    digests["job-info.json"] = sha256_bytes(job_info)
    missing = [name for name in digests if not store.exists(f"{prefix}/{name}")]
    if missing:
        print(f"{job_id}: attempt files missing after upload: {missing}", file=sys.stderr)
        return EXIT_RETRYABLE
    try:
        store.put(marker, json.dumps({"job_id": job_id, "attempt_id": attempt, "prefix": prefix, "files": digests, "completed_at": utc_now()}, indent=2).encode())
    except AlreadyExists:
        print(f"{job_id}: completed by another attempt; {prefix} left in place and ignored", file=sys.stderr)
        return 0
    print(f"{job_id}: complete, {prefix}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
