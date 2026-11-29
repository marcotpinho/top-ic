# E6 — Chao campaign analysis

## Analysis inputs

Mode: `reduced`; validation label: `chao-campaign-reduced-p4`. Source manifests and raw result hashes are recorded in [provenance.json](provenance.json). The analysis reads only completed jobs whose external validation passed. Missing, failed, and unvalidated jobs remain in [coverage.csv](coverage.csv) and are not imputed.

## Generated artifacts

- [anytime_ablation.pdf](anytime_ablation.pdf)
- [anytime_evaluations.csv](anytime_evaluations.csv)
- [anytime_evaluations.pdf](anytime_evaluations.pdf)
- [anytime_points.csv](anytime_points.csv)
- [factor_contrasts.csv](factor_contrasts.csv)
- [factorial_effects.csv](factorial_effects.csv)
- [hypervolume_differences.csv](hypervolume_differences.csv)
- [hypervolume_differences.pdf](hypervolume_differences.pdf)
- [hypervolume_reference.json](hypervolume_reference.json)
- [paired_reward_differences.csv](paired_reward_differences.csv)
- [paired_reward_differences.pdf](paired_reward_differences.pdf)
- [repair_statistics.csv](repair_statistics.csv)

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
