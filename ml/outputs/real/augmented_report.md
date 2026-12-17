# Augmented Acoustic Model v2 Evaluation (data d2343da2c17c)

Real recordings: 56 takes / 3304 windows. Full augmented training set: **18226 windows** (3304 real + 13216 augmented real + 1706 degraded/mixed ESC-50).

Zero-leakage CV: all waveform augmentations and noise mixing are generated strictly inside each training fold.

## Ensemble Performance (FastConv1D + MLP + ExtraTrees)

| Split | 5-cls win / 5s evt / take | 4-cls win / 5s evt | 4-cls active (>=1.5x) | 4-cls conf>=0.6 (share) | Threat acc / AUC |
|---|---|---|---|---|---|
| LORO | 0.57 / 0.60 / 0.66 | 0.60 / 0.63 | 0.61 | 0.75 (50%) | 0.86 / 0.87 |
| A->B | 0.44 / 0.43 / 0.46 | 0.54 / 0.54 | 0.58 | 0.63 (54%) | 0.84 / 0.82 |
| B->A | 0.47 / 0.48 / 0.54 | 0.51 / 0.52 | 0.48 | 0.65 (36%) | 0.87 / 0.89 |
| 5Fold-Take | 0.63 / 0.65 / 0.73 | 0.67 / 0.69 | 0.71 | 0.77 (49%) | 0.87 / 0.88 |

Baseline (Phase 5e `acoustic_device.joblib`, 30 MFCC + HGB): LORO 5-cls 0.51 / 0.53, 4-cls 0.55 / 0.57; A->B 4-cls 0.47 / 0.50; B->A 4-cls 0.49 / 0.52.
