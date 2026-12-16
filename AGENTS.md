# TOP-ICC — Agent instructions

## Scope and sources of truth

- Work only on the requested task. Resolve routine technical decisions autonomously; ask only about scientific ambiguities, irreversible changes, missing access or unauthorized resource use.
- The approved scientific specification and manuscript (`paper/`) define the intended problem; the source code and run artifacts establish what was actually implemented and executed. If they disagree, report the discrepancy; do not silently change the formulation or claim that existing results validate new code.

## Context and token efficiency

- Check the current branch, revision and working-tree status before changing code. Preserve unrelated changes.
- Use Graphify, when available, for targeted symbol, dependency and call-path queries. Check that the index corresponds to the active checkout; fall back to `rg`, targeted file reads and Git when it is unavailable, stale or insufficient.
- Verify behavior in the actual source. Do not load an entire graph, generated report, dataset, log directory or result archive into context. Retrieve the smallest relevant excerpts and expand only as needed.
- Keep the graph code-only by default: prioritize `src/` and relevant `scripts/` and `tst/` files; exclude generated results, maps, benchmark data, figures, environments and third-party sources. Avoid LLM-based indexing unless explicitly authorized.
- Refresh affected graph data after structural changes using the installed tool's supported commands. Do not regenerate it after every minor edit or maintain a second manual symbol index.

## Agent loop

1. **Understand:** establish the goal, constraints, affected revision and acceptance criteria. Locate relevant code and check the scientific contract.
2. **Plan:** for nontrivial changes, identify dependencies, invariants, tasks and validation before implementation.
3. **Execute:** make the smallest coherent changes; parallelize independent work without overlapping file ownership. Prefer deterministic scripts for mechanical tasks.
4. **Verify:** inspect diffs, check relevant invariants and perform only authorized validation. Use an independent review for changes affecting feasibility, objectives, numerical correctness or experimental conclusions.
5. **Conclude:** report changes, evidence, remaining limitations and the exact revision or diff. If work spans sessions, record a short checkpoint in the requested spec or campaign state, not a new architecture narrative.

### Delegation

- When Astra is the orchestrator, reserve it for scientific reasoning, decomposition, architecture, critical review and resolving difficult failures. Delegate implementation, routine investigation, scripts, authorized tests and data processing to Luna subagents.
- Explicitly select Luna where the runtime supports model selection. Do not silently substitute a more expensive executor. If strict delegation is unavailable, report the limitation rather than claiming it was enforced.
- Give each subagent a bounded task, relevant paths/symbols, constraints and acceptance criteria. Request concise findings, diffs and evidence, not duplicated documentation.
- When EGM is available and the task warrants adversarial review, use independent fresh-context reviewers for mathematical correctness, implementation consistency and experimental validity. The orchestrator consolidates evidence and adjudicates disagreements. Do not run full review loops for trivial edits.

## Code and experiment integrity

- Changes to scientific assumptions, objectives, feasible sets or experimental protocols require explicit authorization.
- Keep permanent solver improvements distinct from experimental variants. Respect the active branch and requested integration strategy; do not merge, push, discard local work or interrupt active campaigns without authorization.
- Do not create or run unit tests unless the current task explicitly authorizes them. Use the requested validation protocol; report tests not run. Avoid unnecessary comments; use a short comment only for obscure logic.
- Run new TOP-ICC experiments through `scripts/run_experiment.py` or the campaign runner that invokes it. Preserve the requested reproduction script, run log, run info, result JSON, neighborhood log, plots, animation and README under `results/`.
- Keep seeds, parameters, instance hashes, code revisions, hardware, validation records and job identities. Resume from validated completed jobs; never overwrite or silently omit failed runs. Do not mix incompatible revisions or hardware in paired time-limited comparisons.
- On macOS, use `caffeinate -i` for long-lived experiment processes when possible. Do not start long campaigns, incur cloud costs or consume unapproved resources unless the task authorizes them.
- Keep specs in `spec/`. Update the architecture map only after durable changes to module boundaries or contracts. Do not rewrite documentation merely to describe routine edits.

## Route visualization

- Save all standalone figures and previews in the project workspace under `figures/`.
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




## graphify

This project has a knowledge graph at graphify-out/ with god nodes, community structure, and cross-file relationships.

When the user types `/graphify`, use the installed graphify skill or instructions before doing anything else.

Rules:
- When graphify-out/graph.json exists, run `graphify query "<question>"` before your first grep, search or source-file read for a codebase question, and put this rule in every subagent prompt that explores code. Read raw files only for lines the graph or an earlier read already located. Use `graphify path "<A>" "<B>"` for relationships and `graphify explain "<concept>"` for focused concepts. When the answer is under a Markdown heading, `graphify section "<heading>"` prints that section's text, so the .md need not be opened. These return a scoped subgraph, usually much smaller than GRAPH_REPORT.md or raw grep output.
- Dirty graphify-out/ files are expected after hooks or incremental updates; dirty graph files are not a reason to skip graphify. Only skip graphify if the task is about stale or incorrect graph output, or the user explicitly says not to use it.
- If graphify-out/wiki/index.md exists, use it for broad navigation instead of raw source browsing.
- Read graphify-out/GRAPH_REPORT.md only for broad architecture review or when query/path/explain do not surface enough context.
- After modifying code, run `graphify update .` to keep the graph current (AST-only, no API cost).
- A committed graphify-out/graph.json is rewritten whole on every build, so a large diff to it in a pull request is expected. Do not flag it as churn or suggest skipping the graph rebuild or its hooks.
