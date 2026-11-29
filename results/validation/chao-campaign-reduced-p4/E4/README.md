# E4 — Chao campaign analysis

## Analysis inputs

Mode: `reduced`; validation label: `chao-campaign-reduced-p4`. Source manifests and raw result hashes are recorded in [provenance.json](provenance.json). The analysis reads only completed jobs whose external validation passed. Missing, failed, and unvalidated jobs remain in [coverage.csv](coverage.csv) and are not imputed.

## Generated artifacts

- [aggregation_disagreement.csv](aggregation_disagreement.csv)
- [offline_relay_revaluation.csv](offline_relay_revaluation.csv)
- [relay_dependence.csv](relay_dependence.csv)
- [relay_reoptimization.csv](relay_reoptimization.csv)
- [relay_statistics.csv](relay_statistics.csv)
- [relay_summary_by_agents.csv](relay_summary_by_agents.csv)
- [reoptimization_gain.csv](reoptimization_gain.csv)
- [temporal_relay_example.pdf](temporal_relay_example.pdf)

## Reproduce

- **Repository revision:** commit `8e3569780f038ed550fb76c6f9873bb22f32ab78`; local changes or patches: `none; raw results are immutable`.
- **Environment:** Python `3.12.15`; dependencies `repository environment`; operating system `macOS-26.6-arm64-arm-64bit`.
- **Reproduction script:** [`scripts/chao_campaign_analysis.py`](../../../../scripts/chao_campaign_analysis.py). Run from the repository root:

  ```sh
  .venv/bin/python scripts/chao_campaign_analysis.py --mode reduced --label chao-campaign-reduced-p4
  ```

- **Plot generation command:**

  ```sh
  .venv/bin/python scripts/chao_campaign_analysis.py --mode reduced --label chao-campaign-reduced-p4
  ```

- **Validation performed:** `raw job ledger and validation.json checked; failed or missing jobs are not used for metrics`.
- **Reproduction note:** `analysis is deterministic for immutable manifests and artifacts; solver randomness and wall-clock variability remain in raw results`.
