"""Locations for immutable manuscript inputs and separate reproduction outputs."""

import gzip
import os
import subprocess
import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[3]
SNAPSHOT = Path(os.environ.get(
    "TOPICC_PAPER_SNAPSHOT", PROJECT / "results/analysis/paper-refresh-20261212"
)).resolve()
CAMPAIGN = Path(os.environ.get(
    "TOPICC_PAPER_CHECKOUT", (PROJECT / "results/rerun-20261205").resolve().parent
)).resolve()
REPLAY_REVISION = "d045467694b8b6722024f7eb81a5483d1aab2d35"


def output_directory(relative=""):
    output = os.environ.get("TOPICC_PAPER_ANALYSIS_OUTPUT")
    if not output:
        raise SystemExit("Use src/scripts/analyze_paper.py with an explicit --output directory")
    destination = Path(output).resolve() / relative
    if destination.is_relative_to(SNAPSHOT):
        raise ValueError("Analysis output must be outside the frozen snapshot")
    destination.mkdir(parents=True, exist_ok=True)
    return destination


def _recorded_path(value, anchor):
    path = Path(value)
    if path.is_absolute() and path.exists():
        return path
    if anchor in path.parts:
        return CAMPAIGN.joinpath(*path.parts[path.parts.index(anchor):])
    return CAMPAIGN / path


def artifact_directory(value):
    return _recorded_path(value, "results")


def instance_file(value):
    return _recorded_path(value, "maps")


def read_result_bytes(path):
    if path.is_file():
        return path.read_bytes()
    with gzip.open(path.with_suffix(path.suffix + ".gz"), "rb") as stream:
        return stream.read()


def use_archived_solver():
    revision = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=CAMPAIGN, text=True
    ).strip()
    if revision != REPLAY_REVISION:
        raise ValueError(f"Paper replay requires the archived solver at {REPLAY_REVISION}, got {revision}")
    sys.path.insert(0, str(CAMPAIGN))
