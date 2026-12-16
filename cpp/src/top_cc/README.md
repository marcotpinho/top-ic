# top_cc: C++ baseline binary (TOP-CC native, TOP-CC matched, matched reward-only)

Port of the Python TOP-CC solver (reference: `/Users/marcotuliopin/Projects/top-cc-rerun-20261205/topcc`,
revision `63d97df` plus its uncommitted `comparison_runner.py`; harness reference:
`git show 2abfbc5:scripts/top_cc_baseline/comparison_runner.py` and `matched_adapter.py`).
Binary: `cpp/build/top_cc` (`make -C cpp build/top_cc`). Shares the TOP-ICC C++ library objects
(problem, evaluator, routing, physical model) but has its own `main`.

## Scope

In: `unique_vis` algorithm, native, `--matched`, `--matched --reward-only`, `--connected-convoy-seed`.
Out: `multi_vis` (accept the flag and fail with a clear error), random speeds/budgets, plots.

## CLI

```
top_cc --instance PATH --output-dir DIR --comm-range R [--speed 3.0] [--seed 42]
       [--max-seconds 600] [--max-cpu-seconds S] [--max-evaluations N] [--max-iterations N]
       [--archive-size 40] [--algorithm unique_vis] [--connected-convoy-seed]
       [--deadline-lead 0] [--matched] [--reward-only] [--compact-artifacts]
```

- `--reward-only` requires `--matched`.
- `--max-seconds` is wall clock (as the Python version); `--max-cpu-seconds` is process CPU time
  (user+sys, all threads). `--max-evaluations`/`--max-iterations` are deterministic caps used for testing.
  First limit reached stops the search; `status` records which (`time_limit`, `cpu_time_limit`,
  `evaluation_limit`, `iteration_limit`, `ok`).
- Single-threaded. No `-ffast-math`, no `-march=native`.
- RNG: portable MT19937 from `pyrandom.hpp` plus own bounded-int and 53-bit double helpers; never
  `std::*_distribution` (differs between libc++ and libstdc++). Same seed => identical output on macOS and Linux.

## Output (in `--output-dir`)

- `result.json` or, with `--compact-artifacts`, `result.json.gz`: same schema as the dict `result`
  built by the Python `run_top_cc.py` (`algorithm` is `TOPCC-native`, `TOPCC-matched`,
  `TOPCC-matched-reward-only`; keys `kinematic_solutions`, `anytime_history`, `archive_history`,
  `statistics`, `best_connected`, `solutions`, ...). `repository_revision` is the string given by the env var
  `TOP_CC_REVISION` (default `unknown`). Add `"implementation": "cpp"` and `"cpu_seconds"`.
- `result_neighborhoods.json`: same schema as the Python `runner.neighborhood_log`.
- Stdout: the same short JSON summary the Python script prints.
- Exit status 0 on `ok` or any limit stop; non-zero on error.
- `run-info.json`, plots, README and reproduce script are written by the Python wrapper, not the binary.
