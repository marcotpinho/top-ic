# `chao-p4.2.a` — `TOP-CC matched reward-only baseline`

## Map parameters and constraints

- **Instance:** [`maps/chao/official/p4.2.a.json`](../../../maps/chao/official/p4.2.a.json); SHA-256: `c1ce428d57d3e69d5c685068a582c8140b5a97b681f5cfff64b86d4ff549c6f9`.
- **Map scale and frame:** `meters and seconds`, `x=[0.2,29.08], y=[0.3,29.93]`.
- **Agents:** `2`; starts: `[18.19, 6.32]`; destinations: `[2.38, 18.26]`; initial velocities: `not modeled by TOP-CC`.
- **Motion limits:** per-axis velocity `constant scalar speed 3 m/s`; per-axis acceleration `not modeled by TOP-CC`.
- **Visit velocities:** `piecewise-linear segment directions` headings; directional speed fractions `not applicable`; nonzero visit velocities, including departure and arrival; intermediate connector velocities may pass through zero.
- **Flight-time budgets:** `[25.0, 25.0]`.
- **Tasks and rewards:** `98` tasks; total available reward `1306.0`; reward collection rule `unique visited task indices`.
- **Communication constraints:** range R = `25.0` `m`; handshake delta = `0` s; recurrence bound Tc = `0` s.
- **Other model constraints and assumptions:** `collisions not modeled`, `piecewise-linear constant-speed TOP-CC paths; temporal budgets converted to distance using the stated speed`, `final archive post-filtered by exact continuous graph connectivity and distance budgets`.
- **Search:** algorithm `TOP-CC MOVNS unique_vis; maximize reward only`; seed `42`; time cap `2.0` s; evaluation cap `none`; outer-iteration cap `1000000000`.
- **Neighborhood repetition:** normalized hypervolume threshold tau = `not applicable`; maximum passes p_max = `not applicable`.
- **Communication violation:** `CV` is the sum of ordered-pair staleness excesses over Tc; it is a constraint and pool diagnostic, not an objective.
- **Segment FREE moves:** insertion or relocation around an actual route connector, with lateral offsets within ±`not applicable` m; feasibility checked after each edit.
- **Archive:** epsilon widths `not applicable`; normalized hypervolume reference point `not applicable`; normalization scales `not applicable`.
- **Other search limits:** `not applicable`, velocity segment lengths `not applicable`, FREE visits per route `not applicable`, `exhaustive operator neighborhoods`, `none`.

## Results and observations

- **Status and elapsed time:** `time_limit`; `2.006` s of `2.0` s.
- **Search work:** `1720` evaluations, `0` outer iterations, and `not exposed by TOP-CC` neighborhood passes.
- **Final archive:** `40` solutions; `30` satisfy Tc.
- **Best Tc-feasible solution:** reward `40.0` of `1306.0`; mean completion time `8.992648522849947` s; peak staleness Delta = `0` s.
- **Archive hypervolume:** `not computed` using reference `not applicable` and scales `not applicable`.
- **Pool and repair:** pool bases `not applicable` of selections; `not applicable` pool-to-F conversions, `not applicable` from repair; repair called `not applicable` times, reduced CV `not applicable` times, reached CV=0 `not applicable` times, and inserted `not applicable` candidates into F.
- **Convoy diagnostic:** mean pairwise task-set Jaccard across F is `not computed`.
- **Observed result:** `the table reports the maximum reward among budget-valid, continuously connected saved solutions; reward is the sole search objective`.
- **Limitations:** `TOP-CC uses linear constant-speed motion; connectivity and budgets are enforced as constraints, while reward alone guides the matched archive`.
- **Artifacts:** [result.json](result.json); [run-info.json](run-info.json); [run.log](run.log); [archive.png](archive.png); [reproduce.sh](reproduce.sh). Best connected path: [paths.png](paths.png).
- **Neighborhood execution log:** not exposed by TOP-CC.

## Reproduce

- **Repository revision:** commit `63d97dfdf5177c4b4f611a9deee81ad0e453f085`; local changes or patches: `comparison_runner.py added in the isolated clone`.
- **Environment:** Python `3.12.15`; dependencies `TOP-CC pyproject.toml dependencies installed with uv`; operating system `macOS-26.6-arm64-arm-64bit`.
- **Reproduction script:** [`reproduce.sh`](reproduce.sh). Run from the repository root:

  ```sh
  ./reproduce.sh
  ```

- **Plot generation command:**

  ```sh
  ./reproduce.sh
  ```

- **Validation performed:** `continuous connectivity and distance-budget post-filters completed; unit tests not run`.
- **Reproduction note:** `seeded search; wall-clock stopping and machine load can change the final archive`.
