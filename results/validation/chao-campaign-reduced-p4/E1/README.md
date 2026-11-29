# E1 — Chao campaign analysis

## Analysis inputs

Mode: `reduced`; validation label: `chao-campaign-reduced-p4`. Source manifests and raw result hashes are recorded in [provenance.json](provenance.json). The analysis reads only completed jobs whose external validation passed. Missing, failed, and unvalidated jobs remain in [coverage.csv](coverage.csv) and are not imputed.

## Generated artifacts

- [extended_checkpoints.csv](extended_checkpoints.csv)
- [instance_results.csv](instance_results.csv)
- [normalized_reward_vs_tc.pdf](normalized_reward_vs_tc.pdf)
- [recovery_coverage.json](recovery_coverage.json)
- [regime_summary.csv](regime_summary.csv)
- [reward_recovery.csv](reward_recovery.csv)
- [reward_recovery_vs_tc.pdf](reward_recovery_vs_tc.pdf)
- [stratified_reward.csv](stratified_reward.csv)
- [stratified_reward.pdf](stratified_reward.pdf)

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
