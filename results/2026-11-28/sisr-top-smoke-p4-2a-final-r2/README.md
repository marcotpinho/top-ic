# `chao-p4.2.a` — `SISR-TOP upstream baseline`

## Map parameters and constraints

- **Instance:** [`maps/chao/official/p4.2.a.json`](../../../maps/chao/official/p4.2.a.json); SHA-256: `76426810536339c12ebedc2912b810cb9a960873698cdfd16bbbdd64ead03569`.
- **Map scale and frame:** `Chao coordinates and geometric distance; Euclidean double precision, no rounding`, `see input JSON`.
- **Agents:** `2`; starts: `[18.19, 6.32]`; destinations: `[2.38, 18.26]`; initial velocities: `not modeled by geometric TOP`.
- **Motion limits:** per-axis velocity `not modeled`; per-axis acceleration `not modeled`.
- **Flight-time budgets:** `not applicable; geometric per-route Tmax=25.0`.
- **Tasks and rewards:** `98` tasks; total available reward `1306.0`; reward collection rule `unique visited Chao task rewards`.
- **Communication constraints:** range R = `not modeled` `source units`; handshake delta = `not modeled` s; recurrence bound Tc = `not modeled` s.
- **Other model constraints and assumptions:** `not modeled`, `geometric Euclidean routes`, `original SISR-TOP objective and geometric budget; no KOP or trajectory reconstruction`.
- **Search:** algorithm `upstream Slack Induction by String Removals for TOP`; seed `42`; time cap `5.0` s; evaluation cap `upstream fixed iteration count`; outer-iteration cap `upstream configuration`.
- **Other search limits:** `not applicable`, velocity segment lengths `not applicable`, FREE visits per route `not applicable`, `not applicable`, `not applicable`.

## Results and observations

- **Status and elapsed time:** `completed`; `3.886676` s of `5.0` s.
- **Search work:** `not emitted upstream` evaluations, `1650000` outer iterations, and `not applicable` neighborhood passes.
- **Final archive:** `not applicable` solutions; `not applicable` satisfy Tc.
- **Best SISR solution:** reward `206` of `1306.0`.
- **Observed result:** `reward 206; status completed; independent geometric route validation passed.`.
- **Limitations:** `Upstream progress reports only reward improvements; the campaign patch adds timestamped incumbent/checkpoint route snapshots. Native iteration evaluations are not exposed; a run ending by iteration limit retains natural termination.`.
- **Artifacts:** upstream result JSON [`result.json`](result.json), status and command output [`run.log`](run.log), and preflight/solver event record [`events.jsonl`](events.jsonl). Static geometric routes [`paths.png`](paths.png) and route-order animation [`paths-animation.gif`](paths-animation.gif); animation frame timing has no physical time semantics.
- **Neighborhood execution log:** not applicable; upstream SISR-TOP does not emit TOP-ICC neighborhood-call events. See [`neighborhood.log`](neighborhood.log).

## Reproduce

- **Repository revision:** commit `6073af1465c7636e0c258171435d04a9ddf9601c`; local changes or patches: `baselines/sisr-top/campaign.patch; upstream commit 90e1f7d8a2cb45447a8ad82f33515cc339f523e2; only runtime instrumentation and defensive undefined-behavior fixes`.
- **Environment:** Python `3.12.15`; dependencies `C++20 clang++ and upstream bundled headers`; operating system `darwin`.
- **Reproduction script:** [`reproduce.sh`](reproduce.sh). Run from the repository root:

  ```sh
  caffeinate -i .venv/bin/python scripts/run_sisr_top.py --instance maps/chao/official/p4.2.a.json --output-dir results/2026-11-28/sisr-top-smoke-p4-2a-final-r2 --source-dir /private/tmp/sisr_top --seed 42 --time-limit-seconds 5.0
  ```

- **Plot generation command:**

  ```sh
  caffeinate -i .venv/bin/python scripts/run_sisr_top.py --instance maps/chao/official/p4.2.a.json --output-dir results/2026-11-28/sisr-top-smoke-p4-2a-final-r2 --source-dir /private/tmp/sisr_top --seed 42 --time-limit-seconds 5.0
  ```

- **Validation performed:** `Independent route score and Euclidean distance recomputation; passed`.
- **Reproduction note:** `Seed is fixed; wall-clock cutoff and OS scheduling can vary the last completed SISR iteration. The native cooling schedule is not extended when stopped.`.


SISR-specific artifacts: [`run-info.json`](run-info.json), [`events.jsonl`](events.jsonl), [`input.txt`](input.txt), and [`run.log`](run.log). The neighborhood log states why TOP-ICC neighborhood data are not applicable.
