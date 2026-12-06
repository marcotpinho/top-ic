# TOP-ICC manuscript

`root.tex` is the entry point and includes `experiments.tex` as the sole experimental section. The manuscript reports the completion-selected 52-instance Chao cohort documented in [`results/analysis/chao-52/README.md`](../results/analysis/chao-52/README.md), with frozen inputs and historical run provenance. Results and replay counts describe the historical decoder; the manuscript includes the post-repair heading audit and limits on what the saved checks establish.

The compiled manuscript is [root.pdf](root.pdf). Build from this directory with:

```sh
tectonic -X compile root.tex
```

The repository-root command below reproduces the archived-front heading audit. The read-only script uses the frozen [input manifest](../results/analysis/chao-52/inputs.json) and joins temporal-relay cases from [E4 replay entries](../results/analysis/chao-52/E4/radius_replay_entries.csv).

```sh
python3 spec/paper-review/check_headings.py
```

The [audit script](../spec/paper-review/check_headings.py) and [cohort README](../results/analysis/chao-52/README.md) document the corresponding records.
