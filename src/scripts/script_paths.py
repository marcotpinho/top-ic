"""Shared paths for launching experiments from a source checkout."""

import os
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPT_DIR.parents[1]
TOPICC_ROOT = Path(os.environ.get("TOPICC_CHECKOUT", PROJECT_ROOT)).resolve()
TOPCC_ROOT = Path(
    os.environ.get("TOPCC_RERUN_ROOT", TOPICC_ROOT.parent / "top-cc-rerun-20261205")
).resolve()


def run_readme_template(checkout):
    template = Path(checkout) / "docs/templates/README.md"
    return template if template.is_file() else SCRIPT_DIR / "experiment-readme-template.md"
