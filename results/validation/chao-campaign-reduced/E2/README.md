# E2 — Chao campaign analysis

## Analysis inputs

Mode: `reduced`; validation label: `chao-campaign-reduced`. Source manifests and raw result hashes are recorded in [provenance.json](provenance.json). The analysis reads only completed jobs whose external validation passed. Missing, failed, and unvalidated jobs remain in [coverage.csv](coverage.csv) and are not imputed.

## Generated artifacts

- [anytime_points.csv](anytime_points.csv)
- [anytime_reward.pdf](anytime_reward.pdf)
- [instance_results.csv](instance_results.csv)
- [summary.csv](summary.csv)

## Reproduce

- **Repository revision:** commit `1637a3c3c26301a63c2ad363c9d8163aafec5d0f`; local changes or patches: `none; raw results are immutable`.
- **Environment:** Python `3.12.15`; dependencies `repository environment`; operating system `macOS-26.6-arm64-arm-64bit`.
- **Reproduction script:** [`scripts/chao_campaign_analysis.py`](../../../../scripts/chao_campaign_analysis.py). Run from the repository root:

  ```sh
  .venv/bin/python scripts/chao_campaign_analysis.py --mode reduced --label chao-campaign-reduced
  ```

- **Plot generation command:**

  ```sh
  .venv/bin/python scripts/chao_campaign_analysis.py --mode reduced --label chao-campaign-reduced
  ```

- **Validation performed:** `raw job ledger and validation.json checked; failed or missing jobs are not used for metrics`.
- **Reproduction note:** `analysis is deterministic for immutable manifests and artifacts; solver randomness and wall-clock variability remain in raw results`.
