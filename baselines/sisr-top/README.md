# SISR-TOP baseline integration

The upstream source is pinned to commit `90e1f7d8a2cb45447a8ad82f33515cc339f523e2` on branch `top`. Its source license is Apache-2.0. The exact data type is `DistanceType = double` upstream.

`campaign.patch` adds seedable execution, monotonic wall-clock stopping, incumbent/checkpoint route snapshots, and narrow guards for upstream undefined behavior. It leaves the native KNN calculation and the SISR operators unchanged for valid random draws. Review `UPSTREAM.json` for the declared limits and Chao compatibility coverage. The Chao source gives Euclidean units but no physical unit; the TOP-ICC schemas map them to metres by an explicit modelling convention.

Prepare the fixed external checkout and build it with:

```sh
.venv/bin/python src/scripts/prepare_sisr_top.py --source-dir /tmp/sisr_top
```

Run one Chao instance with:

```sh
caffeinate -i .venv/bin/python src/scripts/run_sisr_top.py --instance maps/chao/official/p4.2.a.json --output-dir results/2026-11-28/sisr-top-smoke-p4-2a-final-r2 --source-dir /tmp/sisr_top --seed 42 --time-limit-seconds 5
```

The adapter maps TOP-ICC Chao JSON to native Chao TOP text and checks route reward and Euclidean distance independently. SISR output stays geometric; it is never passed through KOP.
