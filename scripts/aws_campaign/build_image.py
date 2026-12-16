"""Build the linux/arm64 campaign image, push it to ECR and record its digest.

Works from macOS (Apple Silicon builds natively, Intel uses QEMU) and from Linux. Requires docker with buildx
and the AWS CLI. Writes results/manifests/<campaign>/build-info.json and updates aws-config.json when present.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def run(command: list[str], **kwargs) -> subprocess.CompletedProcess:
    print("+", " ".join(command), file=sys.stderr)
    return subprocess.run(command, check=True, text=True, **kwargs)


def output(command: list[str], cwd: Path = ROOT) -> str:
    return subprocess.run(command, check=True, text=True, capture_output=True, cwd=cwd).stdout.strip()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--campaign-id", required=True)
    parser.add_argument("--repository", required=True, help="ECR repository name, as in the storage stack output")
    parser.add_argument("--region", default="us-east-2")
    parser.add_argument("--tag", help="image tag (default: short commit)")
    parser.add_argument("--top-cc-root", type=Path, help="pinned TOP-CC checkout (with .git), needed by TOP-CC rows")
    parser.add_argument("--allow-dirty", action="store_true", help="build from a dirty tree and record dirty=true")
    parser.add_argument("--dry-run", action="store_true", help="print the commands without running them")
    args = parser.parse_args()

    revision = output(["git", "rev-parse", "HEAD"])
    dirty = bool(output(["git", "status", "--porcelain", "--untracked-files=no"]))
    if dirty and not args.allow_dirty:
        raise SystemExit("working tree has tracked changes; commit them or pass --allow-dirty (recorded in build-info)")
    tag = args.tag or revision[:12]

    account = "000000000000" if args.dry_run else output(
        ["aws", "sts", "get-caller-identity", "--query", "Account", "--output", "text", "--region", args.region]
    )
    registry = f"{account}.dkr.ecr.{args.region}.amazonaws.com"
    image = f"{registry}/{args.repository}:{tag}"

    build = [
        "docker", "buildx", "build",
        "--platform", "linux/arm64",
        "--provenance=false",
        "--build-arg", f"GIT_REVISION={revision}",
        "-t", image,
        "--push",
    ]
    top_cc_revision = None
    if args.top_cc_root:
        build += ["--build-context", f"topcc={args.top_cc_root}"]
        top_cc_revision = output(["git", "rev-parse", "HEAD"], cwd=args.top_cc_root)
    build.append(str(ROOT))

    if args.dry_run:
        print("+ aws ecr get-login-password | docker login", registry)
        print("+", " ".join(build))
        return 0

    password = output(["aws", "ecr", "get-login-password", "--region", args.region])
    run(["docker", "login", "--username", "AWS", "--password-stdin", registry], input=password)
    run(build)

    digest = output([
        "aws", "ecr", "describe-images", "--region", args.region, "--repository-name", args.repository,
        "--image-ids", f"imageTag={tag}", "--query", "imageDetails[0].imageDigest", "--output", "text",
    ])
    binary_sha = None
    try:
        binary_sha = output([
            "docker", "run", "--rm", "--platform", "linux/arm64", "--entrypoint", "cat",
            f"{registry}/{args.repository}@{digest}", "/opt/topicc/BINARY_SHA256",
        ])
    except subprocess.CalledProcessError:
        print("could not read BINARY_SHA256 from the image; the entry point still records it per attempt", file=sys.stderr)

    info = {
        "campaign_id": args.campaign_id,
        "image": f"{registry}/{args.repository}",
        "tag": tag,
        "imageDigest": digest,
        "revision": revision,
        "dirty": dirty,
        "binarySha256": binary_sha,
        "topCcRevision": top_cc_revision,
        "builtAt": datetime.now(timezone.utc).isoformat(),
    }
    directory = ROOT / "results" / "manifests" / args.campaign_id
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "build-info.json").write_text(json.dumps(info, indent=2) + "\n")
    config = directory / "aws-config.json"
    if config.is_file():
        data = json.loads(config.read_text())
        data.update({k: info[k] for k in ("imageDigest", "revision", "binarySha256")})
        config.write_text(json.dumps(data, indent=2) + "\n")
    print(json.dumps(info, indent=2))
    print(f"\ncdk deploy with: -c imageDigest={digest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
