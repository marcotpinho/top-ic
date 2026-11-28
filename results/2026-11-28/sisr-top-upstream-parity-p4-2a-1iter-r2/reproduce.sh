#!/bin/sh
set -eu
cd /Users/marcotuliopin/Projects/top-icc
caffeinate -i .venv/bin/python scripts/run_sisr_top.py --instance maps/chao/official/p4.2.a.json --output-dir results/2026-11-28/sisr-top-upstream-parity-p4-2a-1iter-r2 --source-dir /private/tmp/sisr_top --seed 42 --time-limit-seconds 600.0 --configuration /Users/marcotuliopin/Projects/top-icc/results/2026-11-28/sisr-top-upstream-parity-p4-2a-1iter-r2/config.json
