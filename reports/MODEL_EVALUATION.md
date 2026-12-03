# Model Evaluation

The supervised task is the dataset's documented `hospital_death` outcome. It is not relabelled as deterioration.

- Selected model: **hist_gradient_boosting**
- Rows: 91,713; positive rate: 0.086
- Patient-grouped train, validation and final test. Candidate table shows validation only.
- Leakage controls: APACHE mortality probabilities, encounter/patient IDs, and target-adjacent death fields excluded.

| Model | ROC-AUC | PR-AUC | Precision@0.25 | Recall@0.25 | F1@0.25 | Brier |
|---|---:|---:|---:|---:|---:|---:|
| logistic_regression | 0.831 | 0.373 | 0.139 | 0.931 | 0.242 | 0.164 |
| random_forest | 0.848 | 0.395 | 0.154 | 0.929 | 0.265 | 0.128 |
| extra_trees | 0.841 | 0.391 | 0.134 | 0.953 | 0.235 | 0.149 |
| hist_gradient_boosting | 0.852 | 0.418 | 0.160 | 0.921 | 0.273 | 0.146 |

## Final test

| Cutoff | Precision | Recall | TN / FP / FN / TP |
|---:|---:|---:|---|
| 0.2888 | 0.1756 | 0.9152 | 9790 / 6938 / 137 / 1478 |
| 0.2500 | 0.1616 | 0.9238 | 8989 / 7739 / 123 / 1492 |

Test ROC-AUC 0.8570; PR-AUC 0.4422; Brier 0.1467. Test calibration bins are in the model metadata.

Internal retrospective benchmark using encounter summaries. Some features use first-day data. Prediction at admission and performance at new sites have not been established.