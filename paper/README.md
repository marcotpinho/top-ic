# TOP-ICC manuscript

`root.tex` is the entry point and includes `experiments.tex` as the sole experimental section. The current experimental snapshot contains 7,286 validated runs across 252 Chao instances, including partial configurations where the required comparison was available. The [analysis directory](../results/analysis/paper-refresh-20261212/README.md) records the cutoff, original job identities, sample sizes by comparison and figure selection.

The compiled manuscript is [root.pdf](root.pdf). Build from this directory with:

```sh
tectonic -X compile root.tex
```

The repository-root command below reproduces the separate historical 52-instance heading audit. The read-only script uses the frozen [input manifest](../results/analysis/chao-52/inputs.json) and joins temporal-relay cases from [E4 replay entries](../results/analysis/chao-52/E4/radius_replay_entries.csv).

```sh
python3 spec/paper-review/check_headings.py
```

The [audit script](../spec/paper-review/check_headings.py) and [cohort README](../results/analysis/chao-52/README.md) document the corresponding records.
