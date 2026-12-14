"""Fetch, pin, patch, and build the upstream SISR-TOP release."""

import argparse
import subprocess
import tempfile
from pathlib import Path


from script_paths import TOPICC_ROOT as ROOT
COMMIT = "90e1f7d8a2cb45447a8ad82f33515cc339f523e2"
REPOSITORY = "https://github.com/hankarudova/open-source-sisr-routing.git"
PATCH = ROOT / "baselines/sisr-top/campaign.patch"


def run(command, cwd=None):
    subprocess.run(command, cwd=cwd, check=True)


def prepare(source_dir: Path):
    if not (source_dir / ".git").is_dir():
        source_dir.parent.mkdir(parents=True, exist_ok=True)
        run(["git", "clone", "--branch", "top", "--single-branch", REPOSITORY, str(source_dir)])
    run(["git", "-C", str(source_dir), "checkout", COMMIT])
    revision = subprocess.check_output(["git", "-C", str(source_dir), "rev-parse", "HEAD"], text=True).strip()
    if revision != COMMIT:
        raise RuntimeError(f"unexpected SISR-TOP revision: {revision}")
    check = subprocess.run(["git", "-C", str(source_dir), "apply", "--check", str(PATCH)], capture_output=True, text=True)
    if check.returncode == 0:
        run(["git", "-C", str(source_dir), "apply", str(PATCH)])
    elif "time-limit-seconds" not in (source_dir / "src/main.cpp").read_text():
        raise RuntimeError(f"campaign patch is not applicable: {check.stderr.strip()}")
    binary = source_dir / "build/solver"
    source_files = [source_dir / f"src/{name}" for name in ("main.cpp", "ProblemInstance.cpp", "Solution.cpp", "Sisrs.cpp", "ProblemInstance.hpp", "Solution.hpp", "Sisrs.hpp")]
    if not binary.exists() or any(path.stat().st_mtime > binary.stat().st_mtime for path in source_files):
        binary.parent.mkdir(parents=True, exist_ok=True)
        run(["clang++", "-O3", "-std=c++20", "src/main.cpp", "src/ProblemInstance.cpp", "src/Solution.cpp", "src/Sisrs.cpp", "-o", str(binary)], cwd=source_dir)
    return binary


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source-dir", type=Path, default=Path(tempfile.gettempdir()) / f"sisr-top-{COMMIT[:12]}")
    args = parser.parse_args()
    binary = prepare(args.source_dir.resolve())
    print(binary)


if __name__ == "__main__":
    main()
