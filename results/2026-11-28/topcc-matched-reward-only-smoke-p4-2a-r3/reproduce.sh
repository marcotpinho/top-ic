#!/bin/sh
set -eu
TOPICC_ROOT="$(cd "$(dirname "$0")/../../../../.." && pwd)"
TOPCC_ROOT="$(dirname "$TOPICC_ROOT")/top-cc-comparison-20261116"
cd "$TOPCC_ROOT"
caffeinate -i .venv/bin/python comparison_runner.py --matched --reward-only --instance "$TOPICC_ROOT/maps/chao/official/p4.2.a.json" --output-dir "$TOPICC_ROOT/results/2026-11-28/topcc-matched-reward-only-smoke-p4-2a-r3" --topicc-root "$TOPICC_ROOT" --max-seconds 2 --seed 42 --speed 3 --comm-range 25 --algorithm unique_vis --archive-size 40 > "$TOPICC_ROOT/results/2026-11-28/topcc-matched-reward-only-smoke-p4-2a-r3/run.log" 2>&1
