# E3 — Chao campaign analysis

## Analysis inputs

Mode: `reduced`; validation label: `chao-campaign-reduced-p4`. Source manifests and raw result hashes are recorded in [provenance.json](provenance.json). The analysis reads only completed jobs whose external validation passed. Missing, failed, and unvalidated jobs remain in [coverage.csv](coverage.csv) and are not imputed.

## Generated artifacts

- [anytime_points.csv](anytime_points.csv)
- [anytime_reward.pdf](anytime_reward.pdf)
- [controlled_reward_only_pairs.csv](controlled_reward_only_pairs.csv)
- [paired_results.csv](paired_results.csv)
- [paired_reward.pdf](paired_reward.pdf)
- [projected_hypervolume.csv](projected_hypervolume.csv)
- [summary.csv](summary.csv)

## Reproduce

- **Repository revision:** commit `e06bac8ba9cfde4de7cb6e5add62e27426f59571`; local changes or patches: `none; raw results are immutable`.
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
