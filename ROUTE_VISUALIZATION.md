# Route visualization

- Use `plot_route_and_rssi_comparison` in `scripts/top_icc/core/visualization/visualization.py` as the basis for manuscript route plots.
- To regenerate the paper figures from the frozen artifacts, choose a new output directory. Use `--figures` with figure numbers to render a subset, or add `--animate` to export the corresponding route MP4s.

  ```sh
  PYTHONPATH=scripts .venv/bin/python -m top_icc.core.visualization.visualization --output figures/paper-rendered
  ```

  Rendering Figure 4 also exports `figure_deadline_thresholds.csv` in the destination directory.

- To plot one saved result, run from the project root, replacing the input and choosing an output directory that does not already exist:

  ```sh
  PYTHONPATH=scripts .venv/bin/python -m top_icc.core.visualization.visualization --tc-results path/to/result.json --regime-labels C0 --output figures/case-c0
  ```

- To compare several configurations, pass the result files in column order and one label per file:

  ```sh
  PYTHONPATH=scripts .venv/bin/python -m top_icc.core.visualization.visualization --tc-results path/to/c0/result.json path/to/c1/result.json path/to/c2/result.json path/to/off/result.json --regime-labels C0 C1 C2 Off --output figures/case-comparison
  ```

- Results in a comparison must use the same physical instance and communication radius. The plot selects the highest-reward saved front solution, breaking ties by mean completion time. Each column shows all agents' trajectories above pairwise RSSI. The output directory contains `tc-contact-sweep.pdf` and `tc-contact-sweep.png`.
- To show a temporal relay over two frames, pass one result with `--relay-frames FIRST_TIME SECOND_TIME --relay-agents SOURCE RELAY RECEIVER --solution-index INDEX`. Agent numbers are one-based, the solution index is zero-based, and the two times must correspond to validated events carrying the same update.

