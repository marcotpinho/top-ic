# Saved Chao campaign analysis

The [manuscript script guide](../../scripts/README.md) covers the current analysis. The commands below document the historical extraction workflow.

This read-only analysis consumes saved artifacts; it does not start or resume a solver. Run from the repository root in the existing environment. Supply a new output directory and an explicit artifact root. Preserve the cohort's own manifest: never combine the historical 52-instance inputs with the current campaign ledger.

```sh
.venv/bin/python scripts/saved_campaign.py \
  --inputs <frozen-inputs.json> --root <artifact-root> --output <new-output>

.venv/bin/python scripts/saved_campaign.py \
  --inputs <campaign-manifest.json> --ledger <job-ledger.json> \
  --root <artifact-root> --output <new-output>

.venv/bin/python scripts/saved_campaign.py \
  --from-tables <previous-output> --output <new-figure-output>
```

For diagnosis, repeat `--instance <id>` to restrict processing. `--reference-alpha` defaults to 0.5. `--relay` additionally replays eligible saved TOP-ICC fronts; it can take substantial time. The manifest supplies all expected jobs for each instance and seed. Only groups with every listed job completed and validated and all eight reference configurations present enter tables and plots. For example, the historical frozen cohort has 23 jobs per instance and the current wide grid has 29. Incomplete groups remain in `runs.csv`. Extracting an incomplete or restricted cohort is not a final cohort analysis.

Frozen inputs require matching SHA-256 hashes for every listed artifact. Ledger input requires a completed status, passing `validation.json`, and matching `job-info.json` job ID. Instance files are checked against their recorded hashes. Absolute saved paths under `results`, `maps` or `benchmarks` are rebased to `--root`; other absolute paths are rejected. The output provenance records hashes of the exact manifest and ledger bytes read. The ledger snapshot can become stale while the campaign progresses. Where supplied by the manifest, `certified_cells.csv` records excluded certified cells without imputing results; provenance includes the manifest-wide certified cell and instance counts.

Outputs:

- `runs.csv`: all selected jobs, status, source hashes, radius, revision and extracted metrics. `coverage.csv` reports planned/completed jobs and the exclusion reason per instance and seed.
- `E1/instance_results.csv`: complete-cohort TOP-ICC jobs; `regime_summary.csv` and `normalized_reward/alpha_<radius>/e1.pdf` report median and interquartile range; `heatmap/e1.pdf` shows mean normalized reward across radius/regime cells.
- `E2/instance_results.csv` and `E3/instance_results.csv`: final reward pairs, with TOP-ICC and SISR paired only at the reference alpha; TOPCC pairs require matching instance hash, seed, alpha and physical radius. E2/E3 `anytime_checkpoints.csv`, `paired_reward/alpha_<radius>/e2.pdf (or e3.pdf)` and `anytime/alpha_<radius>/e2.pdf (or e3.pdf)` contain checkpoint and comparison views by alpha. Only feasible paired incumbents contribute to reward comparisons. `summary.csv` counts TOP-ICC wins, ties, losses and exclusions by alpha and baseline, with higher reward or hypervolume preferred. E3 also reports `projected_hypervolume.csv`, using (1−q, route-length/budget) against reference (1,1); native and matched archives retain their own objective policies. Hypervolume ties use tolerance 1e-12. TOPCC-native uses `archive_history` (connected feasible archive), never unrestricted `anytime_history`, which can disagree with its final connected reward. SISR history uses recorded elapsed seconds; absent SISR events use the historical validated-final fallback. Zero-reference normalized rewards remain undefined.
- With `--relay`, `E4/replay_entries.csv` and `E4/replay_summary.csv` contain trajectory-level and aggregate replay from complete instances. For a saved result and front index, generate the communication and relay figures separately:

```sh
.venv/bin/python -m src.core.visualization.visualization \
  --indirect-result <result.json> --relay-result <result.json> \
  --solution-index <index> --output <new-figure-output>
```

These views are reusable summaries, not byte-identical reproductions of all manuscript panels. The extraction does not implement E1 reward recovery, all paper tables, or the paper's 46-instance example selection. It does not independently rerun physical validation or certify that a result is optimal. Historical paper artifacts and their original reproduction scripts remain authoritative for the published cohort.

## Retired one-shot timers

The ignored `scripts/analyze_campaign_timer.py` and `scripts/review_pilot_timer.py` were removed after checking their 2026-11-22 receipt files, unloaded launchd labels, and references. Their only located references are the archived timer plists in the completed campaign; the scripts immediately returned when the receipts existed. No scheduler was modified. Recoverable, byte-checked copies are in `/Users/marcotuliopin/top-icc-obsolete-scripts-KQcKcs/` (SHA-256 respectively `e9fb9776f25b035f56b3e4863cb5a1a914017b8a5e456e45941ebdced1368904` and `3229ab8a0f3448b2acea2abd3d4c2719a9c0c02de6559ede811a70307a37ff18`). Other scripts retain active or historical consumers and were preserved.

Regenerate paired article figures and family tables with scripts/plot_paired_results.py using --tables and --output.

Generate the contact-sweep figure with `python -m src.core.visualization.visualization --tc-results <result-files> --output <new-directory>`.
