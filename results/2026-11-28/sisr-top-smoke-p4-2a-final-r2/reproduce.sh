#!/bin/sh
set -eu
cd /Users/marcotuliopin/Projects/top-icc
caffeinate -i .venv/bin/python scripts/run_sisr_top.py --instance maps/chao/official/p4.2.a.json --output-dir results/2026-11-28/sisr-top-smoke-p4-2a-final-r2 --source-dir /private/tmp/sisr_top --seed 42 --time-limit-seconds 5.0
