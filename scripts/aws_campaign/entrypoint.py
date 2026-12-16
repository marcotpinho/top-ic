"""Container entry point for one AWS Batch campaign job (contract: spec/cdk.md).

Reads the job's manifest row, runs the solver command, and writes every artifact of the attempt to
raw/<campaign>/<job_id>/attempt-NNN/ with write-once keys. status.json is always written last.

Self-test (no AWS): entrypoint.py --self-test ROW.json --store-dir DIR
"""

from __future__ import annotations

import argparse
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
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(os.environ.get("TOPCC_ROOT", Path(__file__).resolve().parents[2]))
KILL_GRACE_SECONDS = int(os.environ.get("KILL_GRACE_SECONDS", "30"))
CPU_BACKSTOP_SECONDS = 60
IMDS = "http://169.254.169.254/latest"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def canonical(row: dict) -> bytes:
    return json.dumps(row, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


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

    def put(self, key: str, body: bytes) -> None:
        try:
            self.client.put_object(Bucket=self.bucket, Key=key, Body=body, IfNoneMatch="*")
        except self._error as error:
            if error.response["Error"]["Code"] in ("PreconditionFailed", "ConditionalRequestConflict"):
                raise AlreadyExists(key) from error
            raise

    def list_prefixes(self, prefix: str) -> list[str]:
        names: list[str] = []
        token = None
        while True:
            args = {"Bucket": self.bucket, "Prefix": prefix, "Delimiter": "/"}
            if token:
                args["ContinuationToken"] = token
            page = self.client.list_objects_v2(**args)
            names += [item["Prefix"][len(prefix):].strip("/") for item in page.get("CommonPrefixes", [])]
            token = page.get("NextContinuationToken")
            if not token:
                return names


class DirStore:
    """Local stand-in for the bucket, used by --self-test."""

    def __init__(self, root: Path, row_path: Path):
        self.root = root
        self.row_path = row_path

    def get(self, key: str) -> bytes:
        return self.row_path.read_bytes()

    def put(self, key: str, body: bytes) -> None:
        path = self.root / key
        if path.exists():
            raise AlreadyExists(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body)

    def list_prefixes(self, prefix: str) -> list[str]:
        base = self.root / prefix
        return [p.name for p in base.iterdir() if p.is_dir()] if base.is_dir() else []


def imds(path: str, token: str | None) -> str | None:
    request = urllib.request.Request(f"{IMDS}/meta-data/{path}", headers={"X-aws-ec2-metadata-token": token or ""})
    try:
        with urllib.request.urlopen(request, timeout=1) as response:
            return response.read().decode()
    except (urllib.error.URLError, OSError):
        return None


def instance_info() -> dict:
    token = None
    try:
        request = urllib.request.Request(
            f"{IMDS}/api/token", method="PUT", headers={"X-aws-ec2-metadata-token-ttl-seconds": "300"}
        )
        with urllib.request.urlopen(request, timeout=1) as response:
            token = response.read().decode()
    except (urllib.error.URLError, OSError):
        pass
    cpu = None
    try:
        cpu = subprocess.run(["lscpu"], capture_output=True, text=True, timeout=5).stdout
        cpu = next((line.split(":", 1)[1].strip() for line in cpu.splitlines() if line.startswith("Model name")), None)
    except (OSError, subprocess.SubprocessError):
        pass
    return {
        "instance_id": imds("instance-id", token),
        "instance_type": imds("instance-type", token),
        "availability_zone": imds("placement/availability-zone", token),
        "purchase_option": imds("instance-life-cycle", token),
        "cpu_model": cpu or platform.processor() or platform.machine(),
        "machine": platform.machine(),
    }


def spot_interruption_notice() -> bool:
    token = None
    try:
        request = urllib.request.Request(
            f"{IMDS}/api/token", method="PUT", headers={"X-aws-ec2-metadata-token-ttl-seconds": "60"}
        )
        with urllib.request.urlopen(request, timeout=1) as response:
            token = response.read().decode()
    except (urllib.error.URLError, OSError):
        return False
    return imds("spot/instance-action", token) is not None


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


def stop_reason(output_dir: Path) -> str | None:
    """Best effort: the solver's stop kind from a minimal or full record."""
    try:
        record = output_dir / "record.json.gz"
        if record.is_file():
            with gzip.open(record, "rt") as handle:
                return json.load(handle).get("effort", {}).get("stop_reason")
        for name in ("result.json.gz", "result.json"):
            path = output_dir / name
            if path.is_file():
                opener = gzip.open if name.endswith(".gz") else open
                with opener(path, "rt") as handle:
                    checkpoints = json.load(handle).get("time_checkpoints") or []
                return checkpoints[-1].get("kind") if checkpoints else None
    except (OSError, ValueError, AttributeError):
        pass
    return None


def run_command(row: dict, output_dir: Path, log_path: Path, state: dict) -> dict:
    command = [part.replace("{output_dir}", str(output_dir)) for part in row["command"]]
    time_file = log_path.with_suffix(".time")
    timer = ["/usr/bin/time", "-l" if sys.platform == "darwin" else "-v", "-o", str(time_file)]
    if not Path("/usr/bin/time").exists():
        timer = []
    cpu_limit = int(row["cpu_limit"])
    guard = int(row["wall_guard"])

    def limits() -> None:
        os.setsid()
        resource.setrlimit(resource.RLIMIT_CPU, (cpu_limit + CPU_BACKSTOP_SECONDS, cpu_limit + 2 * CPU_BACKSTOP_SECONDS))

    started = time.monotonic()
    with log_path.open("wb") as log:
        process = subprocess.Popen(
            [*timer, *command], cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, preexec_fn=limits
        )
        state["process"] = process
        killed_by_guard = False
        try:
            process.wait(timeout=guard + KILL_GRACE_SECONDS)
        except subprocess.TimeoutExpired:
            killed_by_guard = True
            os.killpg(process.pid, signal.SIGKILL)
            process.wait()
    wall = time.monotonic() - started
    measured = parse_time_output(time_file.read_text()) if time_file.is_file() else {}
    return {
        "exit_code": process.returncode,
        "killed_by_guard": killed_by_guard,
        "wall_seconds": wall,
        "cpu_seconds": measured.get("cpu_seconds"),
        "peak_rss_mb": measured.get("peak_rss_mb"),
        "command": command,
    }


def outcome_for(row: dict, result: dict, terminated: bool) -> str:
    code = result["exit_code"]
    if terminated:
        return "terminated"
    if result["killed_by_guard"]:
        return "wall_kill"
    if code == 0:
        return "ok"
    if code in (137, -9):
        return "oom"
    if code == 2 and row["solver"] == "topicc":
        return "usage_error"
    if code == 1 and row["solver"] == "topicc":
        return "empty_front"
    return "solver_error"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--self-test", metavar="ROW_JSON")
    parser.add_argument("--store-dir")
    args = parser.parse_args()

    if args.self_test:
        row_path = Path(args.self_test)
        store = DirStore(Path(args.store_dir or "self-test-store"), row_path)
        campaign, submission, index = "self-test", "s000", 0
    else:
        campaign = os.environ["CAMPAIGN_ID"]
        submission = os.environ["SUBMISSION"]
        index = int(os.environ.get("AWS_BATCH_JOB_ARRAY_INDEX", "0")) + int(os.environ.get("INDEX_OFFSET", "0"))
        store = S3Store(os.environ["BUCKET"])

    row = json.loads(store.get(f"jobs/{campaign}/{submission}/{index}.json"))
    job_id = row["job_id"]
    base = f"raw/{campaign}/{job_id}"
    attempts = [int(name.split("-")[1]) for name in store.list_prefixes(f"{base}/") if re.fullmatch(r"attempt-\d+", name)]
    attempt = max(attempts, default=0) + 1
    prefix = f"{base}/attempt-{attempt:03d}"

    def upload(name: str, body: bytes) -> str:
        store.put(f"{prefix}/{name}", body)
        return hashlib.sha256(body).hexdigest()

    row_sha = hashlib.sha256(canonical({k: v for k, v in row.items() if k != "row_sha256"})).hexdigest()
    binary = Path(os.environ.get("TOPCC_BIN", ROOT / "cpp" / "build" / "topcc"))
    problems = []
    if row_sha != row.get("row_sha256"):
        problems.append("row_sha256 mismatch")
    instance_file = ROOT / row["instance"]
    if not instance_file.is_file() or sha256_file(instance_file) != row["instance_sha256"]:
        problems.append("instance hash mismatch")
    revision_file = ROOT / "REVISION"
    if row.get("solver_revision") and revision_file.is_file() and revision_file.read_text().strip() != row["solver_revision"]:
        problems.append("solver revision mismatch")
    expected_binary = ROOT / "BINARY_SHA256"
    binary_sha = sha256_file(binary) if binary.is_file() else None
    if expected_binary.is_file() and binary_sha != expected_binary.read_text().strip():
        problems.append("binary hash mismatch")

    started = {
        "job_id": job_id,
        "attempt": attempt,
        "submission": submission,
        "row_sha256": row_sha,
        "image_digest": os.environ.get("IMAGE_DIGEST"),
        "binary_sha256": binary_sha,
        "started_at": utc_now(),
        **instance_info(),
    }
    upload("started.json", json.dumps(started, indent=2).encode())

    status: dict = {"job_id": job_id, "attempt": attempt}
    files: dict[str, str] = {}
    scratch = ROOT / "results" / "aws" / job_id / f"attempt-{attempt:03d}"
    scratch.mkdir(parents=True, exist_ok=True)
    log_path = scratch.parent / f"attempt-{attempt:03d}.log"
    state: dict = {"terminated": False}

    def on_term(signum, frame):
        state["terminated"] = True
        state["spot_notice"] = spot_interruption_notice()
        process = state.get("process")
        if process and process.poll() is None:
            os.killpg(process.pid, signal.SIGTERM)

    signal.signal(signal.SIGTERM, on_term)

    if problems:
        status.update(outcome="integrity_error", problems=problems, exit_code=1)
        log_path.write_text("\n".join(problems) + "\n")
    else:
        result = run_command(row, scratch, log_path, state)
        status.update(
            outcome=outcome_for(row, result, state["terminated"]),
            stop_reason=stop_reason(scratch),
            exit_code=result["exit_code"],
            wall_seconds=result["wall_seconds"],
            cpu_seconds=result["cpu_seconds"],
            peak_rss_mb=result["peak_rss_mb"],
            spot_interruption_notice=state.get("spot_notice"),
        )

    for path in sorted(p for p in scratch.rglob("*") if p.is_file() and not p.name.startswith(".")):
        files[path.relative_to(scratch).as_posix()] = upload(path.relative_to(scratch).as_posix(), path.read_bytes())
    files["run.log"] = upload("run.log", log_path.read_bytes() if log_path.is_file() else b"")
    files["row.json"] = upload("row.json", json.dumps(row, indent=2, sort_keys=True).encode())
    files["job-info.json"] = upload(
        "job-info.json",
        json.dumps({k: row.get(k) for k in ("job_id", "solver", "variant", "seed", "regime", "radius")} | {"attempt": attempt, "submission": submission}, indent=2).encode(),
    )
    status.update(files=files, finished_at=utc_now())
    upload("status.json", json.dumps(status, indent=2).encode())
    code = int(status.get("exit_code") or 0)
    return 128 - code if code < 0 else code


if __name__ == "__main__":
    try:
        sys.exit(main())
    except AlreadyExists as error:
        print(f"attempt key already exists: {error}", file=sys.stderr)
        sys.exit(1)
