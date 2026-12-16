"""Build the linux/arm64 campaign image, locally or for ECR.

Local (no AWS, no network beyond base-image pulls):  build_image.py --load
Push to ECR (after the storage stack exists):         build_image.py --push --repository <ECR repo> --account <ID>

The push mode needs the AWS CLI for the ECR login and the digest lookup; --dry-run prints every command
and runs none of them. The image is tagged with the code commit (ECR tags are immutable).
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MAIN_CHECKOUT_HINT = "the checkout that holds the gitignored maps/ and baselines/"


def run(command: list[str], dry: bool, **kwargs) -> subprocess.CompletedProcess | None:
    print("+", " ".join(command), file=sys.stderr)
    return None if dry else subprocess.run(command, check=True, text=True, **kwargs)


def output(command: list[str], cwd: Path = ROOT) -> str:
    return subprocess.run(command, check=True, text=True, capture_output=True, cwd=cwd).stdout.strip()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--load", action="store_true", help="build into the local docker image store, no push, no AWS")
    mode.add_argument("--push", action="store_true", help="build and push to ECR")
    parser.add_argument("--campaign-id", default="local")
    parser.add_argument("--maps-dir", type=Path, default=ROOT / "maps/chao/official", help=f"directory with the Chao instance JSONs, i.e. maps/chao/official ({MAIN_CHECKOUT_HINT})")
    parser.add_argument("--sisr-dir", type=Path, default=ROOT / "baselines/sisr-top", help=f"pinned SISR-TOP checkout ({MAIN_CHECKOUT_HINT})")
    parser.add_argument("--repository", help="ECR repository name (stack output)")
    parser.add_argument("--account", help="AWS account id for the registry (--push)")
    parser.add_argument("--region", default="us-east-2")
    parser.add_argument("--tag", help="image tag (default: the full commit)")
    parser.add_argument("--allow-dirty", action="store_true", help="build a dirty tree; recorded in build-info.json")
    parser.add_argument("--dry-run", action="store_true", help="print the commands only")
    args = parser.parse_args()

    for path, what in ((args.maps_dir, "--maps-dir"), (args.sisr_dir / "source/.git", "--sisr-dir (source/.git)"), (args.sisr_dir / "campaign.patch", "--sisr-dir (campaign.patch)")):
        if not path.exists():
            raise SystemExit(f"{what} not found: {path}")
    if args.push and not (args.repository and args.account):
        parser.error("--push needs --repository and --account")

    revision = output(["git", "rev-parse", "HEAD"])
    dirty = bool(output(["git", "status", "--porcelain", "--untracked-files=no"]))
    if dirty and not args.allow_dirty:
        raise SystemExit("working tree has tracked changes; commit them or pass --allow-dirty (the image is built from the working tree, labelled with HEAD)")
    tag = args.tag or revision
    registry = f"{args.account}.dkr.ecr.{args.region}.amazonaws.com" if args.push else None
    image = f"{registry}/{args.repository}:{tag}" if args.push else f"top-icc-campaign:{tag}"

    build = [
        "docker", "buildx", "build", "--platform", "linux/arm64", "--provenance=false",
        "--build-arg", f"GIT_REVISION={revision}",
        "--build-context", f"chao={args.maps_dir}", "--build-context", f"sisr={args.sisr_dir}",
        "-t", image, "--push" if args.push else "--load", str(ROOT),
    ]
    if args.push:
        password = "<ecr-password>" if args.dry_run else output(["aws", "ecr", "get-login-password", "--region", args.region])
        print(f"+ aws ecr get-login-password | docker login --username AWS {registry}", file=sys.stderr)
        if not args.dry_run:
            run(["docker", "login", "--username", "AWS", "--password-stdin", registry], False, input=password)
    run(build, args.dry_run)
    if args.dry_run:
        return 0

    info = {"campaign_id": args.campaign_id, "image": image, "tag": tag, "revision": revision, "dirty": dirty,
            "builtAt": datetime.now(timezone.utc).isoformat()}
    if args.push:
        info["imageDigest"] = output([
            "aws", "ecr", "describe-images", "--region", args.region, "--repository-name", args.repository,
            "--image-ids", f"imageTag={tag}", "--query", "imageDetails[0].imageDigest", "--output", "text",
        ])
    info["binarySha256"] = output(["docker", "run", "--rm", "--platform", "linux/arm64", "--entrypoint", "cat", image, "/opt/topicc/BINARY_SHA256"]).splitlines()
    directory = ROOT / "results" / "manifests" / args.campaign_id
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "build-info.json").write_text(json.dumps(info, indent=2) + "\n")
    print(json.dumps(info, indent=2))
    if args.push:
        print(f"\ncdk deploy with: -c imageDigest={info['imageDigest']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
